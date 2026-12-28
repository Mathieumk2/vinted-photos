"""Page Paramètres de la version Windows."""
import os
import shutil
import threading
from pathlib import Path

from flask import Blueprint, flash, jsonify, redirect, render_template, request

import app as vinted
import i18n
import system
from i18n import tr

bp = Blueprint("desktop", __name__, template_folder="desktop_templates")
on_language = None  # appelé après un changement de langue
pick_folder = None  # défini par le lanceur : fonction(dossier de départ) -> chemin choisi ou None
move = {"busy": False, "text": ""}


@bp.app_context_processor
def inject():
    return {"desktop": True}


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def use_folder(folder):
    vinted.PHOTOS = folder
    vinted._items_cache.clear()
    system.save_settings(photos=str(folder))
    vinted.log(tr("Photos enregistrées dans {folder}", folder=folder))


def move_photos(new: Path):
    """Déplace les dossiers des profils. En cas d'échec, les photos restent à leur ancienne place."""
    old = vinted.PHOTOS
    names = [p.get("folder") or key for key, p in vinted.all_sources()]
    names = [n for n in names if (old / n).is_dir()]
    clash = [n for n in names if (new / n).exists()]
    if clash:
        raise RuntimeError(tr("Le nouveau dossier contient déjà : {names}", names=", ".join(clash[:5])))
    if any(os.path.normcase(new).startswith(os.path.normcase(str(old / n)) + os.sep) or same(new, old / n) for n in names):
        raise RuntimeError(tr("Le nouveau dossier est à l'intérieur du dossier d'un profil"))
    done = []
    if os.stat(old).st_dev == os.stat(new).st_dev:
        try:
            for n in names:
                os.rename(old / n, new / n)
                done.append(n)
            use_folder(new)
        except Exception:
            for n in done:
                os.rename(new / n, old / n)
            vinted.PHOTOS = old
            raise
        return
    size = sum(f.stat().st_size for n in names for f in (old / n).rglob("*") if f.is_file())
    if size * 1.02 > shutil.disk_usage(new).free:
        raise RuntimeError(tr("Pas assez de place : il faut {gb} Go", gb=f"{size / 1e9:.1f}"))
    try:
        for i, n in enumerate(names, 1):
            move["text"] = tr("Copie de {name} ({i}/{total})…", name=n, i=i, total=len(names))
            done.append(n)
            shutil.copytree(old / n, new / n)
        use_folder(new)
    except Exception:
        for n in done:
            shutil.rmtree(new / n, ignore_errors=True)
        vinted.PHOTOS = old
        raise
    for n in names:  # tout est copié : on peut effacer les originaux
        shutil.rmtree(old / n, ignore_errors=True)


def move_job(new):
    try:
        with vinted.sync_lock:
            move["text"] = tr("Déplacement des photos…")
            move_photos(new)
        move["text"] = tr("Photos déplacées.")
    except Exception as e:
        move["text"] = tr("Déplacement annulé, les photos n'ont pas bougé. {e}", e=e)
        vinted.log(move["text"])
    finally:
        move["busy"] = False


@bp.route("/parametres")
def page():
    return render_template("parametres.html", s=system.load_settings(), photos=vinted.PHOTOS, move=move,
                           autostart=system.autostart_enabled(), installed=system.is_installed_copy(),
                           minutes=vinted.load_config()["interval"] // 60, data=system.DATA, version=system.VERSION,
                           langs=i18n.LANGS)


@bp.post("/parametres")
def save():
    f = request.form
    system.save_settings(close_to_tray="close_to_tray" in f, notify="notify" in f)
    if f.get("lang") in i18n.LANGS and f["lang"] != i18n.lang:
        i18n.set_lang(f["lang"])
        system.save_settings(lang=i18n.lang)
        if not move["busy"]:
            move["text"] = ""  # message écrit dans l'ancienne langue
        if on_language:
            on_language()
    if system.is_installed_copy():
        system.set_autostart("autostart" in f)
    try:
        minutes = max(1, min(1440, int(f.get("minutes", 5))))
        with vinted.lock:
            cfg = vinted.load_config()
            cfg["interval"] = minutes * 60
            vinted.save_config(cfg)
    except ValueError:
        flash(tr("Nombre de minutes invalide."), "err")
        return redirect("/parametres")
    if not move["busy"] and f.get("photos") and not same(f["photos"].strip().strip('"'), vinted.PHOTOS):
        try:
            new = system.check_folder(f["photos"])
        except ValueError as e:
            flash(str(e), "err")
            return redirect("/parametres")
        if "move" in f and vinted.PHOTOS.is_dir():
            move.update(busy=True, text=tr("En attente de la fin de la vérification en cours…"))
            threading.Thread(target=move_job, args=(new,), daemon=True).start()
        else:
            use_folder(new)
    flash(tr("Paramètres enregistrés."), "ok")
    return redirect("/parametres")


@bp.post("/parametres/parcourir")
def browse():
    return jsonify(path=pick_folder(str(vinted.PHOTOS)) if pick_folder else None)


@bp.post("/parametres/ouvrir-dossier")
def open_folder():
    if vinted.PHOTOS.is_dir():
        os.startfile(vinted.PHOTOS)
    return "", 204


@bp.route("/parametres/deplacement")
def move_state():
    return jsonify(move)
