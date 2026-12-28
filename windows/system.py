"""Intégration à Windows : chemins, paramètres, démarrage auto, installation et désinstallation."""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

import win32event
from win32com.client import Dispatch
from win32com.shell import shell, shellcon

import i18n
from i18n import tr

VERSION = "1.2"
SUFFIX = os.environ.get("VP_SUFFIX", "")  # installation parallèle, pour les tests
APP = "VintedPhotos" + SUFFIX
TITLE = "Vinted photos" + SUFFIX
LOCAL = Path(os.environ["LOCALAPPDATA"])
DATA = LOCAL / APP
SETTINGS = DATA / "parametres.json"
INSTALL_DIR = LOCAL / "Programs" / APP
TARGET = INSTALL_DIR / "VintedPhotos.exe"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}"
FROZEN = getattr(sys, "frozen", False)


def known_folder(csidl):
    return Path(shell.SHGetFolderPath(0, csidl, None, 0))


def shortcuts():
    return {"menu": known_folder(shellcon.CSIDL_PROGRAMS) / f"{TITLE}.lnk",
            "desktop": known_folder(shellcon.CSIDL_DESKTOPDIRECTORY) / f"{TITLE}.lnk"}


# ---------- paramètres ----------
def windows_lang():
    """Langue de Windows si l'app la connaît, sinon anglais."""
    primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    return {0x0C: "fr", 0x09: "en", 0x0A: "es", 0x07: "de", 0x10: "it"}.get(primary, "en")


def load_settings():
    s = {"photos": str(known_folder(shellcon.CSIDL_MYPICTURES) / "Vinted"), "close_to_tray": True, "notify": True,
         "lang": windows_lang()}
    try:
        s.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save_settings(**changes):
    s = {**load_settings(), **changes}
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS)
    return s


def check_folder(text):
    """Vérifie qu'on peut écrire dans le dossier (créé au besoin). ValueError sinon."""
    text = (text or "").strip().strip('"')
    path = Path(text)
    if not text or not path.is_absolute():
        raise ValueError(tr("Choisis un dossier complet, par exemple D:\\Photos\\Vinted"))
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError as e:
        raise ValueError(tr("Impossible d'écrire dans ce dossier : {e}", e=e.strerror or e))
    return path


# ---------- démarrage avec Windows ----------
def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP)
        return True
    except OSError:
        return False


def set_autostart(on):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, f'"{TARGET}" --tray')
        else:
            try:
                winreg.DeleteValue(k, APP)
            except FileNotFoundError:
                pass


# ---------- communication avec l'instance déjà ouverte ----------
def event(name):
    return win32event.CreateEvent(None, False, False, f"{APP}-{name}")


def signal(name):
    win32event.SetEvent(event(name))


def running():
    try:
        win32event.OpenMutex(0x00100000, False, f"{APP}-instance")  # SYNCHRONIZE
        return True
    except Exception:
        return False


def stop_running():
    if not running():
        return
    signal("quit")
    for _ in range(40):
        time.sleep(0.25)
        if not running():
            return
    raise RuntimeError(tr("Vinted photos est encore ouvert. Quitte-le (icône près de l'horloge), puis réessaie."))


def retry(action, seconds=15):
    """Le .exe reste verrouillé un court instant après la fermeture du programme."""
    end = time.time() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.time() > end:
                raise
            time.sleep(0.5)


# ---------- installation ----------
def is_installed_copy():
    return os.path.normcase(os.path.realpath(sys.executable)) == os.path.normcase(os.path.realpath(TARGET))


def make_shortcut(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    link = Dispatch("WScript.Shell").CreateShortcut(str(path))
    link.TargetPath = str(TARGET)
    link.WorkingDirectory = str(INSTALL_DIR)
    link.Description = tr("Sauvegarde automatique des photos de profils Vinted.")
    link.Save()


def install(photos, autostart, desktop):
    folder = check_folder(photos)
    stop_running()
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    new = TARGET.with_suffix(".new")
    shutil.copyfile(sys.executable, new)
    retry(lambda: os.replace(new, TARGET))
    save_settings(photos=str(folder), lang=i18n.lang)
    links = shortcuts()
    make_shortcut(links["menu"])
    if desktop:
        make_shortcut(links["desktop"])
    else:
        links["desktop"].unlink(missing_ok=True)
    set_autostart(autostart)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in {"DisplayName": TITLE, "DisplayVersion": VERSION, "DisplayIcon": str(TARGET),
                            "InstallLocation": str(INSTALL_DIR), "UninstallString": f'"{TARGET}" --uninstall'}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name, value in {"NoModify": 1, "NoRepair": 1, "EstimatedSize": TARGET.stat().st_size // 1024}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)


def launch():
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(TARGET)], cwd=INSTALL_DIR, close_fds=True,
                     env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def uninstall(remove_data):
    """Ne touche jamais aux photos."""
    stop_running()
    set_autostart(False)
    for link in shortcuts().values():
        link.unlink(missing_ok=True)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except FileNotFoundError:
        pass
    if remove_data:  # fichiers nommés un par un : les photos pourraient être rangées dans DATA
        for name in ("config.json", "parametres.json", "journal.txt"):
            retry(lambda: (DATA / name).unlink(missing_ok=True))
        for name in (".miniatures", "webview"):
            for _ in range(20):  # Edge garde son cache verrouillé quelques secondes après la fermeture
                shutil.rmtree(DATA / name, ignore_errors=True)
                if not (DATA / name).exists():
                    break
                time.sleep(0.5)
        try:
            DATA.rmdir()
        except OSError:
            pass


def delete_program_after_exit():
    """Un .exe ne peut pas s'effacer lui-même : cmd s'en charge une fois la fenêtre fermée."""
    script = (f'for /l %i in (1,1,20) do @(del /q "{TARGET}" 2>nul & if not exist "{TARGET}" '
              f'(rmdir "{INSTALL_DIR}" & exit) else ping -n 2 127.0.0.1 >nul)')
    subprocess.Popen(f'cmd /d /c "{script}"', cwd=tempfile.gettempdir(), creationflags=0x08000000, close_fds=True)
