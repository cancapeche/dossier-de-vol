# Dossier de vol

Génère en un clic un **dossier de vol PDF complet** pour un trajet VFR en France,
à partir des services officiels :

- **NOTAM trajet** (SOFIA-Briefing, DGAC), filtrés VFR / IFR
- **Météo trajet** et **OPMET** (METAR / TAF)
- **Cartes TEMSI et WINTEM** (Météo-France), zones FRANCE et EUROC
- **Cartes VAC** du départ, de l'arrivée et des dégagements (SIA, AIRAC en vigueur)

Tout est fusionné dans un seul PDF, ouvert automatiquement et copié dans le
dossier Téléchargements.

## Installation

1. Ouvrir l'onglet **[Releases](../../releases/latest)**
2. Télécharger `DossierDeVol.exe` et le lancer. Python n'est pas nécessaire.

Windows SmartScreen peut afficher un avertissement la première fois, parce que
l'exe n'est pas signé : *Informations complémentaires* → *Exécuter quand même*.

## Utilisation

Tapez les codes OACI séparés par des espaces :

| Saisie | Signification |
|---|---|
| `LFQO LFQQ` | départ LFQO, arrivée LFQQ |
| `LFQO LFAK LFQQ` | départ LFQO, arrivée LFQQ, **LFAK en dégagement** |

Les codes du milieu sont des **aérodromes de dégagement**, pas des points
tournants. Vous pouvez aussi choisir l'heure de départ (UTC), les règles de vol
et les sections à inclure.

### Mises à jour

Le bouton en haut à droite vérifie la dernière version publiée sur GitHub. Il
devient vert quand une nouvelle version existe : un clic la télécharge, remplace
l'exe et relance l'application.

## Pour les développeurs

```
pip install -r requirements.txt
python app.py                         # interface graphique
python sofia_briefing.py LFQO LFQQ    # ligne de commande (--help pour les options)
```

Sous Windows, `Dossier de vol.bat` installe les modules manquants puis lance
l'interface.

| Fichier | Rôle |
|---|---|
| `sofia_briefing.py` | moteur : requêtes SOFIA / Météo-France / SIA, fusion PDF |
| `app.py` | interface graphique (customtkinter) |
| `updater.py` | vérification et installation des mises à jour (GitHub Releases) |
| `version.py` | numéro de version et dépôt GitHub utilisé pour les mises à jour |
| `DossierDeVol.spec` | recette PyInstaller (exe) |
| `build_exe.bat` | compile l'exe en local |
| `tools/make_icon.py` | régénère `assets/icon.ico` |

### Publier une nouvelle version

```
git tag v2.1.0
git push origin v2.1.0
```

GitHub Actions compile `DossierDeVol.exe` sous Windows, puis crée la Release avec
l'exe en pièce jointe. Le numéro de version de l'appli est repris du tag.
Les applications déjà installées proposent la mise à jour au prochain lancement.

## Avertissement

Outil personnel, non affilié à la DGAC, au SIA ni à Météo-France. Il s'appuie sur
les interfaces web publiques de ces services, qui peuvent changer sans préavis.
**Le pilote reste seul responsable de sa préparation** : vérifiez toujours les
informations sur les sources officielles avant le vol.
