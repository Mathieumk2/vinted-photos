"""Interface web : suivi de profils Vinted, sauvegarde automatique des photos."""
import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path

from flask import (Flask, Response, abort, after_this_request, flash, jsonify,
                   redirect, render_template, request, send_file,
                   send_from_directory, url_for)
from PIL import Image, ImageOps

import scraper
from i18n import nb, tr
import i18n

DATA = Path(os.environ.get("VP_DATA", "/srv/vinted-photos"))
CONFIG = DATA / "config.json"
THUMBS = DATA / ".miniatures"
# Dossier des photos (ex. partage NAS monté) ; par défaut, à côté de la config.
PHOTOS = Path(os.environ.get("VP_PHOTOS", str(DATA)))
# Si défini : point de montage qui doit être actif avant d'écrire (évite de remplir le disque local).
REQUIRE_MOUNT = os.environ.get("VP_REQUIRE_MOUNT", "")
PASSWORD = os.environ.get("VP_PASSWORD", "")

app = Flask(__name__)
app.secret_key = os.environ.get("VP_SECRET", os.urandom(24).hex())

lock = threading.RLock()
wake = threading.Event()
logs = deque(maxlen=400)
state = {"running": None, "next_run": None}
sync_lock = threading.Lock()  # tenu pendant la vérification d'un profil (ou le déplacement des photos)
on_new = None  # fonction(nom, nombre) appelée quand il y a des nouveautés (version Windows)


def log(msg):
    line = f"{datetime.now():%d/%m %H:%M:%S}  {msg}"
    logs.appendleft(line)
    print(line, flush=True)


# ---------- configuration ----------
def load_config():
    with lock:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
        cfg.setdefault("interval", 300)
        cfg.setdefault("profiles", {})
        return cfg


def save_config(cfg):
    with lock:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG)


def get_source(key):
    return load_config()["profiles"].get(key)


def update_source(key, **fields):
    with lock:
        cfg = load_config()
        sec = cfg["profiles"]
        if key in sec:
            sec[key].update(fields)
            save_config(cfg)


def label(key, p):
    return p.get("login") or tr("Profil {key}", key=key)


# ---------- tâche de fond ----------
def run_sync(key, p):
    state["running"] = key
    name = label(key, p)
    log(tr("Vérification de {name}", name=name))
    now = datetime.now().isoformat(timespec="seconds")
    try:
        if REQUIRE_MOUNT and not os.path.ismount(REQUIRE_MOUNT):
            raise RuntimeError(tr("Partage NAS non monté ({mount}), rien n'est enregistré", mount=REQUIRE_MOUNT))
        res = scraper.sync_profile(p["base"], key, lambda login: assign_folder(key, p, login), log)
        update_source(key, login=res["login"] or p.get("login"), online_ids=res["online_ids"],
                      last_check=now, last_new=res["new"], last_error=None)
        log(tr("{name} : {online} annonce(s) en ligne, {new} nouvelle(s)",
               name=res["login"] or name, online=len(res["online_ids"]), new=res["new"]))
        if res["new"] and on_new:
            on_new(res["login"] or name, res["new"])
    except Exception as e:
        update_source(key, last_check=now, last_error=str(e))
        log(tr("Erreur sur {name} : {e}", name=name, e=e))
    finally:
        try:
            refresh_items(key)  # la tâche de fond relit le NAS, pas les pages web
        except Exception as e:
            log(tr("Relecture de {name} impossible : {e}", name=name, e=e))
        state["running"] = None


def worker():
    while True:
        wake.clear()
        cfg = load_config()
        for key in list(cfg["profiles"]):
            with sync_lock:
                current = get_source(key)
                if current and not current.get("paused"):
                    run_sync(key, current)
        interval = max(60, int(load_config().get("interval", 300)))
        state["next_run"] = time.time() + interval
        wake.wait(interval)
        state["next_run"] = None


# ---------- authentification optionnelle ----------
@app.before_request
def auth():
    if not PASSWORD:
        return
    a = request.authorization
    if not a or a.password != PASSWORD:
        return Response("Mot de passe requis", 401, {"WWW-Authenticate": 'Basic realm="Vinted photos"'})


# ---------- lecture des annonces ----------
def source_dir(key):
    """Dossier des photos d'une source (pseudo, ou id tant que le pseudo est inconnu)."""
    if not re.fullmatch(r"\d+", key):
        abort(404)
    p = get_source(key) or {}
    return PHOTOS / (p.get("folder") or key)


def assign_folder(key, p, login=None):
    """Choisit (une fois) le dossier d'une source et y déplace un ancien dossier éventuel."""
    current = get_source(key) or p
    if current.get("folder"):
        return PHOTOS / current["folder"]
    if login:
        name = scraper.safe_name(login)
    else:
        return PHOTOS / key  # pseudo inconnu (profil vide) : dossier provisoire par id
    used = {s.get("folder") for k, s in all_sources() if k != key}
    if name in used:
        name = f"{name}_{key}"
    dest = PHOTOS / name
    for old in (PHOTOS / key, DATA / key):  # anciens emplacements (id du profil, disque local)
        if old != dest and old.is_dir() and not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            log(tr("Déplacement de {old} vers {dest}", old=old, dest=dest))
            move_tree(old, dest)
    update_source(key, folder=name)
    return dest


def move_tree(src: Path, dest: Path):
    """Déplace un dossier, y compris vers un partage Samba (copie simple, sans droits ni dates)."""
    try:
        src.rename(dest)
        return
    except OSError:
        pass
    tmp = dest.with_name(dest.name + ".copie-en-cours")
    shutil.rmtree(tmp, ignore_errors=True)
    for f in src.rglob("*"):
        target = tmp / f.relative_to(src)
        if f.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
    tmp.mkdir(parents=True, exist_ok=True)
    tmp.rename(dest)
    shutil.rmtree(src)


def all_sources():
    return list(load_config()["profiles"].items())


_items_cache = {}  # clé -> liste des annonces lue sur le disque (le NAS est lent à parcourir)


def read_items(key, online_ids=None):
    """Annonces d'une source, depuis le cache."""
    raw = _items_cache.get(key)
    if raw is None:
        raw = refresh_items(key)
    online = set(online_ids or [])
    return [dict(i, online=str(i["id"]) in online) for i in raw]


def refresh_items(key):
    _items_cache[key] = scan_items(key)
    return _items_cache[key]


def scan_items(key):
    root = source_dir(key)
    items = []
    if not root.exists():
        return items
    for folder in root.iterdir():
        f = folder / "infos.json"
        if folder.name.startswith(".") or not f.exists():
            continue
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        files = sorted(x.name for x in folder.iterdir()
                       if x.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and x.is_file())
        info.update(folder=folder.name, files=files, complete=(folder / ".complet").exists())
        items.append(info)
    items.sort(key=lambda i: int(i["id"]), reverse=True)
    return items


def summary(key, p):
    items = read_items(key, p.get("online_ids"))
    return {
        "key": key, **p, "label": label(key, p),
        "count": len(items),
        "photos": sum(len(i["files"]) for i in items),
        "online": sum(1 for i in items if i["online"]),
        "cover": next(((i["folder"], i["files"][0]) for i in items if i["files"]), None),
    }


@app.context_processor
def inject_state():
    return {"state": state, "_": tr, "nb": nb, "lang": i18n.lang}


@app.template_filter("dt")
def fmt_dt(s):
    if not s:
        return tr("jamais")
    try:
        return datetime.fromisoformat(s).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return s


# ---------- pages ----------
@app.route("/")
def index():
    cfg = load_config()
    profiles = [summary(k, p) for k, p in cfg["profiles"].items()]
    return render_template("index.html", profiles=profiles, cfg=cfg, logs=list(logs)[:60])


@app.post("/profils")
def add_profile():
    try:
        base, uid = scraper.parse_profile(request.form.get("url", ""))
    except ValueError as e:
        flash(str(e), "err")
        return redirect(url_for("index"))
    with lock:
        cfg = load_config()
        if uid in cfg["profiles"]:
            flash(tr("Ce profil est déjà suivi."), "err")
        else:
            cfg["profiles"][uid] = {"base": base, "url": request.form["url"].strip(),
                                    "added": datetime.now().isoformat(timespec="seconds")}
            save_config(cfg)
            flash(tr("Profil ajouté, la récupération démarre."), "ok")
            log(tr("Profil {uid} ajouté", uid=uid))
    wake.set()
    return redirect(url_for("index"))


@app.post("/s/<key>/supprimer")
def delete_source(key):
    folder = source_dir(key)
    with lock:
        cfg = load_config()
        p = cfg["profiles"].pop(key, None)
        save_config(cfg)
    _items_cache.pop(key, None)
    if p and request.form.get("photos") == "1":
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(THUMBS / key, ignore_errors=True)
        flash(tr("Supprimé, photos comprises."), "ok")
    elif p:
        flash(tr("Retiré du suivi (photos conservées sur le disque)."), "ok")
    return redirect(url_for("index"))


@app.post("/s/<key>/pause")
def toggle_pause(key):
    p = get_source(key)
    if p:
        update_source(key, paused=not p.get("paused"))
    return redirect(url_for("index"))


@app.post("/verifier")
def check_now():
    wake.set()
    flash(tr("Vérification lancée."), "ok")
    return redirect(request.referrer or url_for("index"))


@app.post("/reglages")
def settings():
    try:
        minutes = max(1, min(1440, int(request.form.get("minutes", 5))))
    except ValueError:
        minutes = 5
    with lock:
        cfg = load_config()
        cfg["interval"] = minutes * 60
        save_config(cfg)
    flash(tr("Vérification toutes les {minutes} min.", minutes=minutes), "ok")
    wake.set()
    return redirect(url_for("index"))


@app.route("/p/<key>")
def profile(key):
    p = get_source(key)
    if p is None and not source_dir(key).exists():
        abort(404)
    p = p or {"login": key}
    items = read_items(key, p.get("online_ids"))
    filt = request.args.get("f", "tout")
    if filt == "en-ligne":
        items = [i for i in items if i["online"]]
    elif filt == "retirees":
        items = [i for i in items if not i["online"]]
    q = request.args.get("q", "").strip().lower()
    if q:
        items = [i for i in items if q in (i.get("titre") or "").lower() or q in (i.get("marque") or "").lower()]
    return render_template("profile.html", key=key, p=p, name=label(key, p),
                           items=items, filt=filt, q=q)


@app.route("/p/<key>/a/<folder>")
def item(key, folder):
    if folder.startswith(".") or not (source_dir(key) / folder / "infos.json").exists():
        abort(404)
    p = get_source(key) or {}
    info = next((i for i in read_items(key, p.get("online_ids")) if i["folder"] == folder), None)
    return render_template("item.html", key=key, p=p, name=label(key, p), it=info)


@app.route("/media/<key>/<folder>/<name>")
def media(key, folder, name):
    if folder.startswith(".") or name.startswith("."):
        abort(404)
    return send_from_directory(source_dir(key) / folder, name, max_age=86400)


@app.route("/mini/<key>/<folder>/<name>")
def thumb(key, folder, name):
    if folder.startswith(".") or name.startswith(".") or "/" in folder or "/" in name:
        abort(404)
    source_dir(key)  # valide la clé (pas d'accès disque)
    dst = THUMBS / key / folder / (Path(name).stem + ".jpg")
    if dst.exists():  # miniature en cache local : pas d'accès au NAS
        return send_file(dst, max_age=86400)
    src = source_dir(key) / folder / name
    if not src.is_file():
        abort(404)
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((480, 480))
            im.save(dst, "JPEG", quality=82)
    return send_file(dst, max_age=86400)


@app.route("/p/<key>/zip")
def download_zip(key):
    root = source_dir(key)
    if not root.exists():
        abort(404)
    p = get_source(key) or {}
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False, dir=DATA)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_STORED) as z:
        for f in root.rglob("*"):
            if f.is_file() and not any(part.startswith(".") for part in f.relative_to(root).parts):
                z.write(f, f.relative_to(root))

    @after_this_request
    def cleanup(resp):
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        return resp

    name = scraper.safe_name(label(key, p))
    return send_file(tmp.name, as_attachment=True, download_name=f"vinted_{name}.zip")


@app.route("/api/etat")
def api_state():
    running = state["running"]
    return jsonify(running=label(running, get_source(running) or {}) if running else None,
                   next_in=int(state["next_run"] - time.time()) if state["next_run"] else None,
                   logs=list(logs)[:60])


def start():
    DATA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    log(tr("Service démarré"))


if __name__ == "__main__":
    from waitress import serve
    start()
    serve(app, host="0.0.0.0", port=int(os.environ.get("VP_PORT", 80)), threads=8)
