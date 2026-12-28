"""
Télécharge automatiquement toutes les photos des annonces d'un profil Vinted,
puis re-vérifie toutes les N secondes (300 par défaut) pour récupérer les nouvelles annonces.

Usage :
    python vinted_photos.py https://www.vinted.fr/member/12345678-pseudo
    python vinted_photos.py https://www.vinted.fr/member/12345678 --out D:\\Vinted --interval 300
    python vinted_photos.py https://www.vinted.fr/member/12345678 --once

Dépendance : pip install curl_cffi
"""
import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from curl_cffi import requests

PER_PAGE = 96


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def safe_name(text, maxlen=60):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "").strip().rstrip(".")
    return re.sub(r"\s+", " ", text)[:maxlen] or "sans_titre"


def parse_profile(url_or_id):
    """Retourne (base_url, user_id) depuis une URL de profil ou un ID."""
    if url_or_id.isdigit():
        return "https://www.vinted.fr", url_or_id
    u = urlparse(url_or_id if "://" in url_or_id else "https://" + url_or_id)
    m = re.search(r"/member/(?:general/)?(\d+)", u.path)
    if not m:
        sys.exit(f"URL de profil non reconnue : {url_or_id}")
    return f"{u.scheme}://{u.netloc}", m.group(1)


class Vinted:
    def __init__(self, base):
        self.base = base
        self.s = None
        self.new_session()

    def new_session(self):
        self.s = requests.Session(impersonate="chrome")
        r = self.s.get(self.base + "/", timeout=30)
        if r.status_code != 200:
            log(f"Attention : page d'accueil HTTP {r.status_code}")

    def get_json(self, path, params=None):
        for attempt in range(4):
            try:
                r = self.s.get(self.base + path, params=params, timeout=30,
                               headers={"Accept": "application/json"})
            except Exception as e:
                log(f"Erreur réseau ({e}), nouvel essai...")
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403):
                log(f"HTTP {r.status_code} -> renouvellement de la session")
                time.sleep(3)
                self.new_session()
            elif r.status_code == 429:
                log("Trop de requêtes (429), pause 60 s")
                time.sleep(60)
            elif r.status_code == 404:
                return None
            else:
                log(f"HTTP {r.status_code} sur {path}")
                time.sleep(5)
        raise RuntimeError(f"Échec après plusieurs essais : {path}")

    def user_items(self, user_id):
        items, page = [], 1
        while True:
            data = self.get_json(f"/api/v2/wardrobe/{user_id}/items",
                                 {"page": page, "per_page": PER_PAGE, "order": "newest_first"})
            if not data:
                break
            batch = data.get("items") or []
            items.extend(batch)
            total_pages = (data.get("pagination") or {}).get("total_pages", page)
            if not batch or page >= total_pages:
                break
            page += 1
            time.sleep(1)
        return items

    def item_photos(self, item):
        # la liste "wardrobe" contient déjà toutes les photos de chaque annonce
        photos = item.get("photos") or ([item["photo"]] if item.get("photo") else [])
        urls = []
        for p in photos:
            u = p.get("full_size_url") or p.get("url")
            if u and u not in urls:
                urls.append(u)
        return urls

    def download(self, url, dest):
        for attempt in range(3):
            try:
                r = self.s.get(url, timeout=60)
                if r.status_code == 200 and r.content:
                    dest.write_bytes(r.content)
                    return True
            except Exception:
                pass
            time.sleep(2 * (attempt + 1))
        return False


def sync(v, user_id, out_root):
    items = v.user_items(user_id)
    log(f"{len(items)} annonce(s) sur le profil")
    new = 0
    for it in items:
        folder = out_root / f"{it['id']}_{safe_name(it.get('title'))}"
        done = folder / ".complet"
        if done.exists():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        urls = v.item_photos(it)
        ok = 0
        for i, url in enumerate(urls, 1):
            ext = Path(urlparse(url).path).suffix or ".jpg"
            dest = folder / f"{i:02d}{ext}"
            if dest.exists() or v.download(url, dest):
                ok += 1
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
            "url": it.get("url") or f"{v.base}/items/{it['id']}",
            "photos": urls,
            "telecharge_le": datetime.now().isoformat(timespec="seconds"),
        }
        (folder / "infos.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        if urls and ok == len(urls):
            done.touch()
            new += 1
            log(f"+ {folder.name} ({ok} photo(s))")
        else:
            log(f"! {folder.name} : {ok}/{len(urls)} photo(s), nouvel essai au prochain passage")
    log(f"Terminé : {new} nouvelle(s) annonce(s) enregistrée(s)")


def main():
    ap = argparse.ArgumentParser(description="Sauvegarde les photos d'un profil Vinted")
    ap.add_argument("profil", help="URL du profil Vinted (…/member/12345678-pseudo) ou ID")
    ap.add_argument("--out", default="vinted_photos", help="dossier de destination")
    ap.add_argument("--interval", type=int, default=300, help="secondes entre deux vérifications (défaut 300)")
    ap.add_argument("--once", action="store_true", help="un seul passage, sans boucle")
    a = ap.parse_args()

    base, user_id = parse_profile(a.profil)
    out_root = Path(a.out) / user_id
    out_root.mkdir(parents=True, exist_ok=True)
    log(f"Profil {user_id} sur {base} -> {out_root.resolve()}")

    v = Vinted(base)
    try:
        while True:
            try:
                sync(v, user_id, out_root)
            except Exception as e:
                log(f"Erreur pendant la synchro : {e}")
                v.new_session()
            if a.once:
                break
            log(f"Prochaine vérification dans {a.interval} s (Ctrl+C pour arrêter)")
            time.sleep(a.interval)
    except KeyboardInterrupt:
        log("Arrêt demandé.")


if __name__ == "__main__":
    main()
