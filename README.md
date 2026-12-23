# deTakeOut — Tri d'un export Google Takeout

Outil **local** (100 % sur votre machine, aucune donnée envoyée) qui classe
les photos et vidéos d'un export Google Takeout dans une arborescence
`AAAA/Mois/` (mois en toutes lettres : `2015/Septembre/`).

Conçu pour de **gros volumes** et les **imports incrémentaux** : une
seconde exécution ne retraite que les nouveautés.

## Fonctionnalités

- Parcours récursif de la source, toutes structures de dossiers confondues ;
- lecture des métadonnées Takeout : `<fichier>.supplemental-metadata.json`,
  `<fichier>.json`, puis tout `*.json` du dossier matché par `title` ;
- date de rangement : `photoTakenTime` > `creationTime` > date de modification ;
- déduplication par **SHA-256** (streaming) : politiques `skip`, `quarantine`, `keep` ;
- collisions de noms gérées (`_1`, `_2`, …) et noms trop longs tronqués ;
- réinjection EXIF optionnelle via **exiftool** (dates + GPS) sans jamais
  écraser un `DateTimeOriginal` existant ;
- alignement optionnel du `mtime` sur la date de prise de vue ;
- rapport CSV détaillé + manifeste JSON de reprise ;
- IHM `tkinter` non bloquante (thread de fond, progression, annulation).

## Prérequis

- **Python 3.13+** (bibliothèque standard uniquement pour l'outil) ;
- `pip install tzdata` — requis sous Windows pour les fuseaux horaires
  (`Europe/Paris` par défaut) ;
- `pip install pytest` — pour les tests (dev uniquement) ;
- **ExifTool** (optionnel, pour `--write-exif`) :
  `winget install OliverBetz.ExifTool`

## Installation

```powershell
cd <dossier-du-projet>
pip install tzdata pytest
```

## Utilisation — ligne de commande

```powershell
# Tri simple (copie, dédup skip)
python takeout_cli.py --input IN --output PhotosTriees

# Simulation complète avec rapport
python takeout_cli.py -i IN -o PhotosTriees --dry-run --report rapport.csv

# Déplacer au lieu de copier + quarantaine des doublons + reprise
python takeout_cli.py -i IN -o PhotosTriees --move `
    --duplicates quarantine --duplicates-dir _doublons `
    --resume-manifest manifeste.json

# Avec réinjection EXIF et alignement mtime
python takeout_cli.py -i IN -o PhotosTriees --write-exif --align-mtime
```

### Options

| Option | Défaut | Rôle |
|---|---|---|
| `--input` / `-i` | requis | dossier source (export Takeout) |
| `--output` / `-o` | requis | dossier de destination `AAAA/Mois/` |
| `--extensions` | liste Takeout | extensions autorisées, séparées par `,` |
| `--timezone` | `Europe/Paris` | fuseau IANA pour le calcul AAAA/MM |
| `--duplicates` | `skip` | `skip` / `quarantine` / `keep` |
| `--duplicates-dir` | — | requis si `quarantine` ; doit être hors de `--output` |
| `--dry-run` | off | simule sans rien écrire (rapport CSV quand même) |
| `--move` | off | déplace les médias (les `.json` restent sur place) |
| `--report` | — | chemin du rapport CSV |
| `--resume-manifest` | — | manifeste JSON de reprise incrémentale |
| `--write-exif` | off | réinjecte dates/GPS via exiftool (copies uniquement) |
| `--align-mtime` | off | aligne le mtime des copies sur la date de prise de vue |
| `--quiet` | off | pas de progression temps réel |

Codes de sortie : `0` OK · `1` erreurs fichiers · `2` erreur d'usage · `130` annulé.

## Utilisation — IHM

```powershell
python takeout_gui.py
```

Sélection des dossiers, options (dont EXIF/mtime, cases grisée si exiftool
absent), `Lancer` / `Annuler`, `Vider la sortie…` (nettoyage avec
confirmation), barre de progression, log, résumé final et ouverture du
rapport CSV.

## Formats produits

- **Arborescence** : `<sortie>/<AAAA>/<Mois en français>/<fichier>` ;
- **Collisions** : `photo.jpg`, `photo_1.jpg`, `photo_2.jpg`… ;
- **Rapport CSV** (`exif_status` / `exif_detail` inclus si EXIF actif) :
  `source, destination, action, sha256, taken_at, reason, size_bytes, exif_status, exif_detail` ;
- **Manifeste** : JSON `{sha256: {source, destination, action, processed_at}}`.

## Tests

```powershell
python -m pytest tests/ -q
```

## Garanties & limites

- Jamais d'écrasement silencieux, jamais de suppression des `.json` ;
- les originaux de `--input` ne sont jamais modifiés (sauf `--move` et
  `quarantine`, qui déplacent le média — les `.json` restent) ;
- sans JSON exploitable, repli sur la date de modification du fichier ;
- un échec exiftool sur un fichier n'interrompt jamais le lot ;
- la sortie peut être placée **dans** la source : elle est exclue du parcours.
