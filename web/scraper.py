"""Récupération des annonces et photos d'un profil Vinted."""
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from curl_cffi import requests

from i18n import tr

PER_PAGE = 96


def safe_name(text, maxlen=60):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "").strip().rstrip(".")
    return re.sub(r"\s+", " ", text)[:maxlen] or "sans_titre"


def parse_profile(url_or_id):
    """Retourne (base_url, user_id) depuis une URL de profil ou un ID. ValueError si invalide."""
    s = (url_or_id or "").strip()
    if s.isdigit():
        return "https://www.vinted.fr", s
    u = urlparse(s if "://" in s else "https://" + s)
    host = (u.hostname or "").lower()
    if not re.fullmatch(r"(www\.)?vinted\.[a-z.]{2,8}", host):
        raise ValueError(tr("Ce n'est pas une adresse Vinted"))
    m = re.search(r"/member/(?:general/)?(\d+)", u.path)
    if not m:
        raise ValueError(tr("Adresse de profil non reconnue (attendu …/member/12345678-pseudo)"))
    return f"https://{host}", m.group(1)


class Vinted:
    def __init__(self, base, log):
        self.base = base
        self.log = log
        self.s = None
        self.new_session()

    def new_session(self):
        self.s = requests.Session(impersonate="chrome")
        try:
            self.s.get(self.base + "/", timeout=30)
        except Exception as e:
            self.log(tr("Accueil Vinted injoignable : {e}", e=e))

    def get_json(self, path, params=None):
        for attempt in range(4):
            try:
                r = self.s.get(self.base + path, params=params, timeout=30,
                               headers={"Accept": "application/json"})
            except Exception as e:
                self.log(tr("Erreur réseau ({e}), nouvel essai", e=e))
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403):
                self.log(tr("HTTP {code}, renouvellement de la session", code=r.status_code))
                time.sleep(3)
                self.new_session()
            elif r.status_code == 429:
                self.log(tr("Trop de requêtes (429), pause 60 s"))
                time.sleep(60)
            elif r.status_code == 404:
                return None
            else:
                self.log(tr("HTTP {code} sur {path}", code=r.status_code, path=path))
                time.sleep(5)
        raise RuntimeError(tr("Échec après plusieurs essais : {path}", path=path))

    def user_items(self, user_id):
        items, page = [], 1
        while True:
            data = self.get_json(f"/api/v2/wardrobe/{user_id}/items",
                                 {"page": page, "per_page": PER_PAGE, "order": "newest_first"})
            if data is None:
                if page == 1:
                    raise RuntimeError(tr("Profil introuvable sur Vinted"))
                break
            batch = data.get("items") or []
            items.extend(batch)
            total_pages = (data.get("pagination") or {}).get("total_pages", page)
            if not batch or page >= total_pages:
                break
            page += 1
            time.sleep(1)
        return items

    def download(self, url, dest):
        for attempt in range(3):
            try:
                r = self.s.get(url, timeout=60)
                if r.status_code == 200 and r.content:
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    tmp.write_bytes(r.content)
                    tmp.replace(dest)
                    return True
            except Exception:
                pass
            time.sleep(2 * (attempt + 1))
        return False


def photo_urls(item):
    photos = item.get("photos") or ([item["photo"]] if item.get("photo") else [])
    urls = []
    for p in photos:
        u = p.get("full_size_url") or p.get("url")
        if u and u not in urls:
            urls.append(u)
    return urls


def sync_profile(base, user_id, root, log):
    """Synchronise un profil. root : Path, ou fonction(login) -> Path. Retourne un résumé."""
    v = Vinted(base, log)
    items = v.user_items(user_id)
    login = next(((it.get("user") or {}).get("login") for it in items if (it.get("user") or {}).get("login")), None)
    if callable(root):
        root = root(login)
    root.mkdir(parents=True, exist_ok=True)
    new = 0
    existing = {p.name.split("_", 1)[0]: p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")}
    for it in items:
        iid = str(it["id"])
        folder = existing.get(iid) or root / f"{iid}_{safe_name(it.get('title'))}"
        done = folder / ".complet"
        if done.exists():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        urls = photo_urls(it)
        files, ok = [], 0
        for i, url in enumerate(urls, 1):
            ext = Path(urlparse(url).path).suffix or ".jpg"
            dest = folder / f"{i:02d}{ext}"
            if dest.exists() or v.download(url, dest):
                ok += 1
                files.append(dest.name)
            time.sleep(0.3)
        price = it.get("price")
        if isinstance(price, dict):
            price = f"{price.get('amount')} {price.get('currency_code', '')}".strip()
        info = {
            "id": it["id"],
            "titre": it.get("title"),
            "prix": price,
            "marque": it.get("brand_title"),
            "taille": it.get("size_title"),
            "url": it.get("url") or f"{base}/items/{iid}",
            "photos_url": urls,
            "fichiers": files,
            "telecharge_le": datetime.now().isoformat(timespec="seconds"),
        }
        (folder / "infos.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        if urls and ok == len(urls):
            done.touch()
            new += 1
            log(f"+ {info['titre']} ({ok} photo(s))")
        else:
            log(tr("! {titre} : {ok}/{total} photo(s), nouvel essai au prochain passage",
                   titre=info["titre"], ok=ok, total=len(urls)))
    return {"login": login, "online_ids": [str(it["id"]) for it in items], "new": new}
