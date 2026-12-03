@echo off
rem Compile dist\DossierDeVol.exe sur ce PC (meme recette que GitHub Actions).
rem Pour publier une version, preferez un tag GitHub : voir README.md.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)

%PY% -m pip install --upgrade -r requirements.txt pyinstaller
if errorlevel 1 goto :err
%PY% -c "import requests, pypdf, PIL, customtkinter"
if errorlevel 1 goto :err

%PY% -m PyInstaller DossierDeVol.spec --noconfirm --clean
if errorlevel 1 goto :err

echo.
echo Termine : dist\DossierDeVol.exe
pause
exit /b 0

:err
echo.
echo ERREUR pendant la compilation, voir les messages ci-dessus.
pause
exit /b 1
