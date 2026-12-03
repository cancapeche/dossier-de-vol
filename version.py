"""Version de l'application et dépôt GitHub utilisé pour les mises à jour.

Le workflow GitHub (.github/workflows/release.yml) réécrit __version__ à
partir du tag publié (v2.1.0 -> "2.1.0") avant de compiler l'exe.
"""

__version__ = "2.0.0"

# Dépôt GitHub "propriétaire/nom" dont les Releases fournissent l'exe.
GITHUB_REPO = "cancapeche/dossier-de-vol"

APP_NAME = "Dossier de vol"
EXE_NAME = "DossierDeVol.exe"
