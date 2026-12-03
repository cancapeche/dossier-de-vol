@echo off
rem Lance l'application depuis le code source (Python requis).
rem Sans Python, utilisez plutot DossierDeVol.exe (onglet Releases sur GitHub).
cd /d "%~dp0"
title Dossier de vol

set "PY="
set "PYW="
where py >nul 2>nul && (set "PY=py" & set "PYW=pyw")
if not defined PY where python >nul 2>nul && (set "PY=python" & set "PYW=pythonw")
if not defined PY goto :nopython

rem Installe les modules manquants pour CE Python (utile apres une mise a jour).
%PY% -c "import requests, pypdf, PIL, customtkinter" >nul 2>nul
if errorlevel 1 (
    echo Installation des modules necessaires...
    %PY% -m pip install --upgrade -r requirements.txt
    if errorlevel 1 (
        echo.
        echo L'installation a echoue. Verifiez votre connexion internet.
        pause
        exit /b 1
    )
)

start "" %PYW% app.py
exit /b 0

:nopython
echo.
echo Python est introuvable. Installez-le depuis https://www.python.org/
echo ou utilisez DossierDeVol.exe, qui ne demande rien a installer.
echo.
pause
