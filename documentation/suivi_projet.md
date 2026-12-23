# Suivi du projet TripPhoto

## État d'avancement

| Lot | Contenu | Statut |
|---|---|---|
| 1 | Cœur métier + tests unitaires | ✅ Validé |
| 2 | CLI & reprise incrémentale | ✅ Validé |
| 3 | Réinjection EXIF (exiftool) & alignement mtime | ✅ Validé |
| 4 | IHM tkinter non bloquante + nettoyage | ✅ Validé (test manuel) |
| 5 | Documentation & cas limites | 🔄 En cours |

## Décisions actées

- **Source** : n'importe quelle arborescence (le Takeout réel est en dossiers
  thématiques plats, pas en `YYYY/MM`) ; la sortie seule est en
  `AAAA/<Mois en français>/`.
- **Dates** : `photoTakenTime.timestamp` > `creationTime.timestamp` >
  `mtime` fichier ; timestamps JSON acceptés en int/float/chaîne.
- **Fuseau** : `Europe/Paris` par défaut (IANA via `zoneinfo` + paquet
  `tzdata`, indispensable sous Windows).
- **Doublons** : SHA-256 streaming ; `skip` par défaut, `quarantine`
  déplace le média hors de la source, `keep` copie avec suffixe.
- **Manifeste** : JSON `{sha256 → destination}` ; un fichier n'est sauté
  que si sa destination existe encore sur disque.
- **EXIF** : exiftool externe (optionnel) ; `DateTimeOriginal` existant
  toujours conservé ; GPS écrit seulement si `geoData` non nul et ≠ (0,0).
- **Dépendances** : stdlib uniquement + `tzdata` (runtime, Windows) +
  `pytest` (dev) + exiftool (optionnel).

## Validation terrain (2026-12-23)

- Run complet sur `Takeout/` (502 médias) : 165 s avec `--write-exif`.
- EXIF : 420 `written` (403 avec GPS), 77 `kept_existing_exif`,
  5 `error` (fichiers `ReactNativeBlobUtilTmp_*.png` au contenu JPEG —
  exiftool refuse, copies intactes).
- IHM testée manuellement : tri d'un `.mp4` sans JSON (repli mtime),
  annulation, nettoyage de sortie.

## Points connus / limites

- `exiftool` requis pour `--write-exif` ; absent → erreur claire (CLI) ou
  case grisée (IHM) ; en dry-run → statut `skipped_no_exiftool`.
- Les `.json` ne sont jamais déplacés ni supprimés.
- En `--move`, seuls les médias sont déplacés ; les `.json` restent dans
  la source (comportement voulu).
- Les noms de fichiers sont tronqués à ~240 caractères de chemin
  (`MAX_PATH_CHARS`) pour rester sous la limite Windows.
- Le rapport CSV dans la sortie est supprimé par « Vider la sortie »
  (comportement cohérent du nettoyage complet).

## Commandes utiles

```powershell
python -m pytest tests/ -q                                    # tests
python takeout_cli.py -i IN -o PhotosTriees --dry-run         # simulation
python takeout_cli.py -i IN -o PhotosTriees --write-exif      # tri + EXIF
python takeout_gui.py                                         # IHM
```
