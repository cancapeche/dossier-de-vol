# -*- mode: python ; coding: utf-8 -*-
# Recette PyInstaller unique, utilisée par build_exe.bat ET par GitHub Actions.
#   pyinstaller DossierDeVol.spec --noconfirm --clean   ->   dist/DossierDeVol.exe
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [("assets", "assets")]
binaries = []
hiddenimports = collect_submodules("pypdf")

# customtkinter : thèmes JSON + polices à embarquer ; pypdf/PIL par sécurité
for pkg in ("customtkinter", "pypdf", "PIL"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["matplotlib", "numpy", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="DossierDeVol",
    icon="assets/icon.ico",
    console=False,          # appli fenêtrée, pas de console noire
    upx=False,              # UPX déclenche souvent les antivirus
    strip=False,
    debug=False,
)
