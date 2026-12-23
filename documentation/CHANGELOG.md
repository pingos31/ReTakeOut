# Changelog

Tous les changements notables de ce projet sont documentés ici.
Format basé sur [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/).

## [0.4.0] - 2026-12-23

### Ajouté
- IHM `tkinter` non bloquante (`takeout_gui.py`) : thread de fond +
  `queue.Queue`, progression temps réel, annulation propre, résumé final,
  ouverture du rapport CSV.
- Bouton « Vider la sortie… » avec confirmation et garde-fous (refuse de
  vider la source ou un de ses parents).
- Comptage préalable dans l'IHM : fichiers sources vs médias détectés.
- Rapport CSV par défaut à la racine du dossier de sortie.
- Cases EXIF / mtime dans l'IHM (EXIF grisée si exiftool absent du PATH).

## [0.3.0] - 2026-12-23

### Ajouté
- Réinjection EXIF optionnelle via exiftool (`--write-exif`) :
  `DateTimeOriginal`/`CreateDate`/`ModifyDate` depuis `photoTakenTime`
  (repli `creationTime`), GPS `geoData`/`geoDataExif` uniquement si
  coordonnées non nulles et non (0,0) ; jamais d'écrasement d'un
  `DateTimeOriginal` existant ; `-overwrite_original` ; échec non bloquant.
- Alignement `mtime` optionnel (`--align-mtime`) sur la date de prise de vue.
- Colonnes CSV `exif_status` et `exif_detail` ; statuts `written`,
  `kept_existing_exif`, `would_write`, `skipped_no_exiftool`, `skipped`, `error`.
- Détection `geoData`/`geoDataExif` dans les métadonnées Takeout.

## [0.2.0] - 2026-12-23

### Ajouté
- CLI `takeout_cli.py` : `--input`, `--output`, `--extensions`,
  `--timezone`, `--duplicates`, `--duplicates-dir`, `--dry-run`, `--move`,
  `--report`, `--resume-manifest`, `--quiet`.
- Manifeste JSON de reprise incrémentale (`skipped_manifest` si la
  destination existe toujours).
- Pré-scan SHA-256 de la sortie pour la déduplication incrémentale.
- Exclusion de la sortie et de la quarantaine du parcours source
  (sortie possible dans la source).
- Garde-fou : `--duplicates-dir` interdit dans `--output`.

## [0.1.0] - 2026-12-23

### Ajouté
- Cœur métier `takeout_core.py` : filtrage d'extensions, matching JSON
  Takeout (`.supplemental-metadata.json`, `.json`, recherche par `title`),
  SHA-256 streaming, tri `AAAA/MM`, collisions `_1`/`_2`, rapport CSV,
  politiques de doublons `skip`/`quarantine`/`keep`.
- Tests unitaires pytest (matching JSON, hash, dates, collisions,
  doublons, incrémental, dry-run, move, CSV, annulation).
