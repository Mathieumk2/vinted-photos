"""Version Windows. Lancé hors de son dossier d'installation, le .exe s'ouvre en installateur."""
import ctypes
import os
import socket
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

import webview
import win32event

import i18n
import system
from i18n import tr

PORT = int(os.environ.setdefault("VP_PORT", "8212"))
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def error(msg):
    ctypes.windll.user32.MessageBoxW(None, msg, "Vinted photos", 0x10)


def folder_dialog(window, start):
    start = start if os.path.isdir(start) else ""
    res = window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
    return os.path.normpath(res[0]) if res else None


# ---------- installateur / désinstallateur ----------
class SetupApi:
    def __init__(self, mode):
        self._mode = mode
        self._window = None
        self._removed = False

    def info(self):
        update = system.TARGET.exists()
        texts = {code: {fr: t[code] for fr, t in i18n.TEXTS.items()} for code in i18n.LANGS if code != "fr"}
        return {"langs": i18n.LANGS, "lang": i18n.lang, "texts": texts, "mode": self._mode, "update": update, "photos": system.load_settings()["photos"],
                "dir": str(system.INSTALL_DIR), "autostart": system.autostart_enabled() if update else True,
                "desktop": system.shortcuts()["desktop"].exists() if update else True}

    def language(self, code):
        i18n.set_lang(code)
        self._window.set_title(setup_title(self._mode))

    def browse(self, start):
        return folder_dialog(self._window, start)

    def install(self, photos, autostart, desktop):
        try:
            system.install(photos, autostart, desktop)
        except Exception as e:
            return str(e)

    def uninstall(self, wipe):
        try:
            system.uninstall(wipe)
            self._removed = True
        except Exception as e:
            return str(e)

    def finish(self):
        if self._mode == "install":
            system.launch()
        self.close()

    def close(self):
        self._window.destroy()


def setup_title(mode):
    return tr("Installation de Vinted photos") if mode == "install" else tr("Désinstallation de Vinted photos")


def setup(mode):
    css = (HERE / "static" / "style.css")
    css = css if css.exists() else HERE.parent / "web" / "static" / "style.css"
    html = (HERE / "desktop_templates" / "installer.html").read_text(encoding="utf-8")
    html = html.replace("/*CSS*/", css.read_text(encoding="utf-8"))
    api = SetupApi(mode)
    api._window = webview.create_window(
        setup_title(mode),
        html=html, js_api=api, width=620, height=590 if mode == "install" else 360, resizable=False)
    webview.start()
    if api._removed and system.is_installed_copy():
        system.delete_program_after_exit()


# ---------- application ----------
def run(hidden):
    if system.running():
        system.signal("show")
        return
    mutex = win32event.CreateMutex(None, False, f"{system.APP}-instance")  # noqa: F841 (gardé jusqu'à la fin)
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            error(tr("Le port {port} est déjà utilisé par un autre programme.", port=PORT))
            return

    settings = system.load_settings()
    system.DATA.mkdir(parents=True, exist_ok=True)
    os.environ["VP_DATA"] = str(system.DATA)
    os.environ["VP_PHOTOS"] = settings["photos"]
    sys.stdout = sys.stderr = open(system.DATA / "journal.txt", "w", encoding="utf-8", buffering=1)

    # Importés après la définition des variables VP_* (lues à l'import de app).
    import pystray
    from flask import abort, request
    from waitress import create_server

    import app as vinted
    import desktop
    import icon as icons

    @vinted.app.before_request
    def local_only():
        """Empêche un site web ouvert dans le navigateur de piloter l'application."""
        allowed = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = request.headers.get("Origin")
        if request.host not in allowed or (origin and urlparse(origin).netloc not in allowed):
            abort(403)

    vinted.app.register_blueprint(desktop.bp)
    server = create_server(vinted.app, host="127.0.0.1", port=PORT, threads=8)
    threading.Thread(target=server.run, daemon=True).start()

    webview.settings["ALLOW_DOWNLOADS"] = True  # bouton ZIP
    window = webview.create_window(system.TITLE, f"http://127.0.0.1:{PORT}/", width=1180, height=820,
                                   min_size=(480, 400), hidden=hidden)

    def show(*_):
        window.show()
        window.restore()

    def leave(*_):
        if desktop.move["busy"]:
            tray.notify(tr("Déplacement des photos en cours, attends la fin avant de quitter."), "Vinted photos")
            return
        tray.visible = False
        os._exit(0)  # coupe la tâche de fond sans attendre la fin d'une vérification

    def closing():
        # Hors du fil de l'interface, sinon la fenêtre se bloque.
        keep = system.load_settings()["close_to_tray"]
        threading.Thread(target=window.hide if keep else leave, daemon=True).start()
        return False

    def listen():
        quit_event, show_event = system.event("quit"), system.event("show")
        while True:
            hit = win32event.WaitForMultipleObjects([quit_event, show_event], False, win32event.INFINITE)
            leave() if hit == win32event.WAIT_OBJECT_0 else show()

    def notify(name, n):
        if system.load_settings()["notify"]:
            tray.notify(i18n.nb(n, "nouvelle annonce enregistrée", "nouvelles annonces enregistrées"), name)

    tray = pystray.Icon(system.APP, icons.draw(64), system.TITLE, pystray.Menu(
        pystray.MenuItem(lambda _: tr("Ouvrir"), show, default=True),
        pystray.MenuItem(lambda _: tr("Dossier des photos"), lambda *_: vinted.PHOTOS.is_dir() and os.startfile(vinted.PHOTOS)),
        pystray.MenuItem(lambda _: tr("Quitter"), leave),
    ))
    window.events.closing += closing
    desktop.pick_folder = lambda start: folder_dialog(window, start)
    vinted.on_new = notify
    desktop.on_language = lambda: tray.update_menu()

    def ready():
        tray.run_detached()
        threading.Thread(target=listen, daemon=True).start()
        try:
            vinted.PHOTOS.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            vinted.log(tr("Dossier des photos inaccessible : {e}", e=e))
        vinted.start()

    webview.start(ready, private_mode=False, storage_path=str(system.DATA / "webview"))
    os._exit(0)


def main():
    i18n.set_lang(system.load_settings()["lang"])
    if "--uninstall" in sys.argv:
        setup("uninstall")
    elif system.FROZEN and not system.is_installed_copy() or "--install" in sys.argv:
        setup("install")
    else:
        run("--tray" in sys.argv)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        error(tr("Démarrage impossible : {e}", e=e))
        raise
