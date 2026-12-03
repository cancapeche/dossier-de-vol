"""Mise à jour automatique depuis les Releases GitHub.

- check_latest()  : interroge l'API GitHub et dit si une version plus récente
                    que celle en cours est publiée.
- download()      : télécharge l'exe de la release (avec progression).
- apply_and_restart() : remplace l'exe en cours par le nouveau puis le relance.
                    Windows verrouille un .exe en cours d'exécution : on confie
                    le remplacement à un petit script .bat qui attend que
                    l'application soit fermée.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from version import EXE_NAME, GITHUB_REPO, __version__

API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"


@dataclass
class Release:
    version: str
    notes: str
    page_url: str
    asset_url: str | None
    asset_size: int


def _parse(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v)
    return tuple(int(n) for n in nums[:3]) or (0,)


def is_newer(remote: str, local: str = __version__) -> bool:
    return _parse(remote) > _parse(local)


def is_frozen() -> bool:
    """True quand on tourne depuis l'exe PyInstaller (et pas depuis le .py)."""
    return bool(getattr(sys, "frozen", False))


def check_latest(timeout: float = 10) -> Release | None:
    """Renvoie la release si elle est plus récente que la version en cours,
    sinon None. Lève requests.RequestException en cas de souci réseau."""
    r = requests.get(
        API_LATEST,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "DossierDeVol-updater"},
        timeout=timeout,
    )
    if r.status_code == 404:  # dépôt sans release publiée
        return None
    r.raise_for_status()
    data = r.json()
    tag = data.get("tag_name") or ""
    if not is_newer(tag):
        return None
    asset = next(
        (a for a in data.get("assets", []) if a.get("name", "").lower().endswith(".exe")),
        None,
    )
    return Release(
        version=tag.lstrip("vV"),
        notes=(data.get("body") or "").strip(),
        page_url=data.get("html_url") or RELEASES_PAGE,
        asset_url=asset.get("browser_download_url") if asset else None,
        asset_size=int(asset.get("size", 0)) if asset else 0,
    )


def download(release: Release, progress: Callable[[float], None] | None = None) -> Path:
    """Télécharge l'exe de la release dans un dossier temporaire."""
    if not release.asset_url:
        raise RuntimeError("Cette release ne contient pas d'exe à télécharger.")
    dest = Path(tempfile.mkdtemp(prefix="ddv_update_")) / EXE_NAME
    with requests.get(release.asset_url, stream=True, timeout=60,
                      headers={"User-Agent": "DossierDeVol-updater"}) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or release.asset_size or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=256 * 1024):
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(min(done / total, 1.0))
    if dest.stat().st_size < 1_000_000:  # un exe PyInstaller fait des dizaines de Mo
        raise RuntimeError("Fichier téléchargé trop petit, mise à jour annulée.")
    return dest


def apply_and_restart(new_exe: Path) -> None:
    """Lance le script de remplacement puis rend la main : l'appelant doit
    quitter l'application juste après."""
    if not is_frozen() or sys.platform != "win32":
        raise RuntimeError("Remplacement automatique possible uniquement depuis l'exe Windows.")
    current = Path(sys.executable).resolve()
    bat = Path(tempfile.gettempdir()) / "ddv_update.bat"
    # Le .bat réessaie le remplacement tant que l'ancien exe est verrouillé
    # (60 essais = 60 s max), relance l'appli, puis s'efface.
    bat.write_text(
        "@echo off\r\n"
        "set /a n=0\r\n"
        ":retry\r\n"
        f'move /Y "{new_exe}" "{current}" >nul 2>nul && goto ok\r\n'
        "set /a n+=1\r\n"
        "if %n% GEQ 60 goto fail\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        "goto retry\r\n"
        ":ok\r\n"
        f'start "" "{current}"\r\n'
        'del "%~f0"\r\n'
        "exit /b 0\r\n"
        ":fail\r\n"
        # Echec (exe toujours verrouillé) : on montre le nouveau fichier.
        f'explorer /select,"{new_exe}"\r\n',

        encoding="ascii",
        errors="replace",
    )
    env = dict(os.environ)
    # Indique à PyInstaller que le nouvel exe est une instance indépendante
    # (sinon il pourrait réutiliser le dossier temporaire de l'ancienne).
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(["cmd", "/c", str(bat)], env=env, creationflags=flags, close_fds=True)
