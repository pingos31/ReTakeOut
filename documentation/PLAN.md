Tu es un développeur Python senior. Construis un outil local de classement **Google Takeout** (arborescence `YYYY/MM/`) avec une petite IHM locale (`tkinter`, bibliothèque standard uniquement) pensée pour de gros volumes et des imports incrémentaux.

### Règle absolue : développement alloti avec validation humaine
**Ne code pas tous les lots d'un coup.** Commence uniquement par le **Lot 1**, affiche un résumé clair des fichiers créés/modifiés et la commande de test, puis **attends ma validation explicite** avant de passer au Lot 2.

### Format JSON de référence
- `title` : nom d'origine (ex. `"2025-05-17T21_15_23+02_00.JPEG"`).
- `photoTakenTime.timestamp` : timestamp Unix en secondes (prioritaire).
- `creationTime.timestamp` : repli si `photoTakenTime` absent.
- `geoData` : coordonnées (non réécrites dans cette version sans dépendances).

### Architecture cible (légère et modulaire)
- `takeout_core.py` : filtrage d'extensions (`.jpg`, `.jpeg`, `.png`, `.webp`, `.heic`, `.heif`, `.gif`, `.mp4`, `.mov`, `.avi`, `.mkv`, `.3gp` par défaut), matching JSON Takeout (`<fichier>.json`, `<fichier>.supplemental-metadata.json`, puis recherche par `title` dans le dossier), hash SHA-256 en streaming, déduplication (`skip`, `quarantine`, `keep`), gestion des collisions (`_1`, `_2`), pré-scan SHA-256 de `--output` pour l'incrémental, écriture CSV.
- `takeout_cli.py` : point d'entrée CLI (`--input`, `--output`, `--extensions`, `--timezone`, `--duplicates`, `--duplicates-dir`, `--dry-run`, `--move`, `--report`, `--resume-manifest`).
- `takeout_gui.py` : petite IHM `tkinter` (sélection dossiers, extensions, fuseau, politique doublons, case `Dry-run`, case `Déplacer`, bouton `Lancer` / `Annuler`, barre de progression, compteur temps réel, log compact, ouverture du rapport CSV).
- `tests/` : tests unitaires sur le matching JSON, les doublons SHA-256, les collisions et le mode incrémental.

### Découpage en lots (à respecter strictement)
1. **Lot 1 — Cœur métier + tests unitaires** : `takeout_core.py` (sans IHM), parsing JSON, SHA-256 streaming, `YYYY/MM/`, collisions, rapport CSV. *Critère de validation : pytest / tests verts sur un jeu d'exemple.*
2. **Lot 2 — CLI & reprise incrémentale** : `takeout_cli.py`, pré-scan SHA-256 de la cible, journal de reprise/manifeste (pour éviter de retraiter un lot déjà validé), `--dry-run`, `--duplicates quarantine`. *Critère de validation : 2 passages successifs avec ajout d'une nouvelle photo et d'un doublon.*

### Objectif : Lot 3 — Réinjection des métadonnées EXIF (`exiftool`) & alignement `mtime`

Ne réécris pas le cœur existant ni les lots déjà validés : ajoute proprement la réinjection optionnelle des métadonnées dans les fichiers **copiés/classés** dans `--output`, sans jamais modifier les originaux dans `--input`.

#### 1. Modifications attendues dans `takeout_core.py`
- Ajoute une fonction de détection de `exiftool` (`shutil.which("exiftool")`) avec un message d'erreur clair s'il est absent et que l'option est activée.
- Ajoute une option `write_exif: bool = False` et `align_mtime: bool = False` au flux de traitement.
- **Comportement `write_exif`** (uniquement sur le fichier **de destination**, jamais en `--dry-run`) :
  - Lire d'abord la date EXIF existante (`DateTimeOriginal`) du fichier si disponible via `exiftool`.
  - **Priorité de date** : conserver l'EXIF existant s'il est valide et cohérent ; sinon écrire la date issue du JSON (`photoTakenTime.timestamp`, puis `creationTime.timestamp` en repli) dans `DateTimeOriginal`, `CreateDate` et `ModifyDate`.
  - **GPS** : écrire `GPSLatitude` / `GPSLongitude` (et références N/S, E/W) **uniquement** si `geoData` (ou `geoDataExif`) contient des coordonnées non nulles (`latitude != 0.0` ou `longitude != 0.0`).
  - Utiliser `-overwrite_original` sur la copie de destination **ou** nettoyer proprement le `_original` créé par `exiftool`. En cas d'échec `exiftool`, ne jamais bloquer le lot : journaliser l'erreur dans le rapport CSV et laisser la copie intacte.
- **Comportement `align_mtime`** :
  - Appliquer `os.utime()` sur le fichier de destination pour aligner sa date d'accès/modification sur la date de prise de vue retenue.
- En mode `--dry-run` : ne rien exécuter sur les fichiers, mais indiquer dans le rapport CSV ce qui serait réécrit (`exif_status`: `would_write`, `kept_existing_exif`, `skipped_no_exiftool`, `skipped`).

#### 2. Modifications attendues dans `takeout_cli.py`
- Ajoute les drapeaux :
  - `--write-exif` (désactivé par défaut)
  - `--align-mtime` (désactivé par défaut)
- Mets à jour les colonnes du rapport CSV avec `exif_status` et `exif_detail`.

#### 3. Modifications attendues dans `takeout_gui.py` (si déjà présent)
- Ajoute deux cases à cocher dans l'IHM :
  - « Réinjecter les métadonnées EXIF manquantes (`exiftool`) » (grisée ou avec avertissement discret si `exiftool` n'est pas détecté dans le `PATH`).
  - « Aligner la date du fichier (`mtime`) sur la date de prise de vue ».

#### 4. Tests & validation
- Ajoute des tests unitaires (avec mock de `subprocess.run` pour ne pas dépendre d'ExifTool en CI) couvrant :
  1. GPS à `0.0` ignoré.
  2. Conservation d'un `DateTimeOriginal` déjà présent.
  3. Écriture de `photoTakenTime` quand l'EXIF est absent.
  4. Mode `--dry-run` sans modification réelle.
- **Critère de validation** : montre-moi le diff / résumé des fichiers modifiés et la commande exacte pour tester en `--dry-run --write-exif` sur un sous-dossier d'essai, puis attends ma validation avant la suite.

3. **Lot 4 — Petite IHM `tkinter` non bloquante** : `takeout_gui.py` exécutant le traitement dans un thread de fond (`queue.Queue`), progression, annulation propre, résumé final. *Critère de validation : test manuel sur un sous-dossier Takeout + annulation en cours de route.*
4. **Lot 5 — Finitions & documentation** : `README.md`, `CHANGELOG.md` (Keep a Changelog), `suivi_projet.md`, vérification des cas limites (noms longs, accents, fichiers verrouillés). *Critère de validation : revue finale et test sur un vrai lot de photos.*

### Garde-fous
- Jamais d'écrasement silencieux ni de suppression automatique des `.json`.
- Pas de données fictives ni de dépendances tierces obligatoires.
- Démarre maintenant par le **Lot 1**.