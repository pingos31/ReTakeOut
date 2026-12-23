"""Noyau métier : tri d'un export Google Takeout en arborescence AAAA/MM.

Bibliothèque standard uniquement. Ne dépend d'aucune IHM : ce module est
utilisé par la CLI (takeout_cli.py) et l'IHM (takeout_gui.py).

Règles métier :
- les fichiers médias sont détectés par extension (insensible à la casse) ;
- les métadonnées sont lues depuis un JSON Takeout :
  ``<fichier>.supplemental-metadata.json``, puis ``<fichier>.json``, puis
  n'importe quel ``*.json`` du même dossier dont le champ ``title``
  correspond au nom du fichier ;
- la date de rangement vient de ``photoTakenTime.timestamp`` (secondes
  Unix), sinon ``creationTime.timestamp``, sinon la date de modification
  du fichier ;
- les doublons sont détectés par SHA-256 (streaming) : politique
  ``skip`` (ignorer), ``quarantine`` (déplacer vers duplicates_dir) ou
  ``keep`` (copier quand même) ;
- les collisions de nom reçoivent un suffixe ``_1``, ``_2``, ... ;
- jamais d'écrasement silencieux, jamais de suppression des ``.json``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

log = logging.getLogger("takeout_core")

DEFAULT_EXTENSIONS = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".heic",
        ".heif",
        ".gif",
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".3gp",
    }
)

DUPLICATE_POLICIES = ("skip", "quarantine", "keep")

# Noms de mois français pour l'arborescence de sortie : AAAA/Mois/
FRENCH_MONTHS = (
    "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
    "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre",
)

_CHUNK = 1024 * 1024  # 1 Mio

# Caractères interdits dans les noms de fichiers Windows.
_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# ---------------------------------------------------------------------------
# Petites utilitaires
# ---------------------------------------------------------------------------


def load_timezone(tz_name: str):
    """Retourne un tzinfo pour ``tz_name`` (ex. 'Europe/Paris').

    Sous Windows, la base IANA n'est pas fournie par l'OS : le paquet
    ``tzdata`` est nécessaire. Repli sur UTC avec avertissement sinon.
    """
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz_name)
    except Exception as exc:  # ZoneInfoNotFoundError ou absence de tzdata
        log.warning(
            "Fuseau %r indisponible (%s) ; repli sur UTC. "
            "Installez le paquet 'tzdata' pour les fuseaux IANA.",
            tz_name,
            exc,
        )
        return timezone.utc


def sha256_file(path: Path, chunk_size: int = _CHUNK) -> str:
    """SHA-256 d'un fichier, calculé par blocs (streaming)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk_size), b""):
            h.update(block)
    return h.hexdigest()


def sanitize_filename(name: str) -> str:
    """Remplace les caractères interdits par '_' et rogne les '.'/' ' finaux."""
    cleaned = _INVALID_NAME_CHARS.sub("_", name).rstrip(" .")
    return cleaned or "_"


def iter_media_files(
    root: Path,
    extensions: Optional[Iterable[str]] = None,
    exclude: Iterable[Path] = (),
) -> Iterator[Path]:
    """Parcourt ``root`` et produit les fichiers médias.

    ``exclude`` : dossiers (ex. la sortie) élagués du parcours, ce qui
    évite de re-détecter les fichiers déjà triés si la sortie est
    située dans la source.
    """
    exts = {e.lower() for e in (extensions or DEFAULT_EXTENSIONS)}
    excluded = {Path(e).resolve() for e in exclude}
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames if (dp / d).resolve() not in excluded
        )
        for filename in sorted(filenames):
            path = dp / filename
            if path.suffix.lower() in exts:
                yield path


def _parse_timestamp(value) -> Optional[int]:
    """Accepte int, float ou chaîne de chiffres ; sinon None."""
    if value is None:
        return None
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _parse_float(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_coordinates(data: dict) -> tuple[Optional[float], Optional[float]]:
    """Extrait (latitude, longitude) de geoData ou geoDataExif."""
    for key in ("geoData", "geoDataExif"):
        node = data.get(key)
        if isinstance(node, dict):
            lat = _parse_float(node.get("latitude"))
            lon = _parse_float(node.get("longitude"))
            if lat is not None or lon is not None:
                return lat, lon
    return None, None


@dataclass
class TakeoutMetadata:
    """Métadonnées extraites d'un JSON Takeout."""

    title: Optional[str] = None
    timestamp: Optional[int] = None  # secondes Unix
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    source: Optional[Path] = None  # JSON d'origine


def parse_metadata_json(path: Path) -> Optional[TakeoutMetadata]:
    """Parse un JSON Takeout ; retourne None si illisible ou sans contenu utile."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        log.debug("JSON illisible ignoré : %s", path)
        return None
    if not isinstance(data, dict):
        return None

    ts = None
    for key in ("photoTakenTime", "creationTime"):
        node = data.get(key)
        if isinstance(node, dict):
            ts = _parse_timestamp(node.get("timestamp"))
            if ts is not None:
                break

    title = data.get("title")
    if ts is None and not title:
        return None
    lat, lon = _parse_coordinates(data)
    return TakeoutMetadata(
        title=title if isinstance(title, str) else None,
        timestamp=ts,
        latitude=lat,
        longitude=lon,
        source=path,
    )


class _DirMetaIndex:
    """Index paresseux des JSON d'un dossier : name+'.supplemental-metadata.json',
    name+'.json', puis tout *.json du dossier matché par 'title'."""

    def __init__(self, directory: Path):
        self.directory = directory
        self._by_title: dict[str, TakeoutMetadata] = {}
        self._scanned = False

    def _scan(self) -> None:
        if self._scanned:
            return
        self._scanned = True
        try:
            json_files = [p for p in self.directory.iterdir() if p.suffix.lower() == ".json"]
        except OSError:
            return
        for jf in sorted(json_files):
            meta = parse_metadata_json(jf)
            if meta and meta.title:
                # première occurrence gagnante (tri stable)
                self._by_title.setdefault(meta.title.casefold(), meta)

    def find(self, media_path: Path) -> Optional[TakeoutMetadata]:
        name = media_path.name
        # 1) convention Takeout directe
        for suffix in (".supplemental-metadata.json", ".json"):
            candidate = media_path.with_name(name + suffix)
            if candidate.is_file():
                meta = parse_metadata_json(candidate)
                if meta:
                    meta.title = meta.title or name
                    return meta
        # 2) recherche par 'title' dans le dossier
        self._scan()
        meta = self._by_title.get(name.casefold())
        if meta is not None:
            return meta
        return None


# ---------------------------------------------------------------------------
# Destination et collisions
# ---------------------------------------------------------------------------


def taken_datetime(media_path: Path, metadata: Optional[TakeoutMetadata], tz) -> datetime:
    """Date de rangement : photoTakenTime > creationTime > mtime fichier."""
    if metadata and metadata.timestamp is not None:
        return datetime.fromtimestamp(metadata.timestamp, tz)
    try:
        return datetime.fromtimestamp(media_path.stat().st_mtime, tz)
    except OSError:
        return datetime.now(tz)


def destination_for(output_dir: Path, filename: str, dt: datetime) -> Path:
    """``output_dir/AAAA/Mois/<filename>`` (mois en toutes lettres)."""
    month_name = FRENCH_MONTHS[dt.month - 1]
    return output_dir / f"{dt.year:04d}" / month_name / sanitize_filename(filename)


MAX_PATH_CHARS = 240  # marge sous la limite MAX_PATH de Windows (260)


def _shorten_path(path: Path) -> Path:
    """Tronque le stem si le chemin dépasse MAX_PATH_CHARS caractères."""
    if len(str(path)) <= MAX_PATH_CHARS:
        return path
    overflow = len(str(path)) - MAX_PATH_CHARS
    stem = path.stem
    keep = max(1, len(stem) - overflow)
    new_stem = stem[:keep].rstrip(" .") or "_"
    return path.with_name(new_stem + path.suffix)


def unique_destination(base: Path, taken: set[Path]) -> Path:
    """Renvoie ``base`` ou ``base`` suffixé ``_1``, ``_2``... si occupé.

    ``taken`` contient les chemins déjà attribués dans cette exécution ;
    l'existence sur disque est aussi vérifiée. Les noms trop longs pour
    le système de fichiers sont tronqués de façon déterministe.
    """
    stem, suffix = base.stem, base.suffix
    counter = 0
    while True:
        raw = base if counter == 0 else base.with_name(f"{stem}_{counter}{suffix}")
        candidate = _shorten_path(raw)
        if not candidate.exists() and candidate not in taken:
            taken.add(candidate)
            return candidate
        counter += 1


# ---------------------------------------------------------------------------
# Doublons SHA-256 et pré-scan incrémental
# ---------------------------------------------------------------------------


def scan_existing_hashes(root: Path, extensions: Optional[Iterable[str]] = None) -> dict[str, list[Path]]:
    """SHA-256 de tous les médias déjà présents sous ``root`` (incrémental)."""
    hashes: dict[str, list[Path]] = {}
    if not root.is_dir():
        return hashes
    for path in iter_media_files(root, extensions):
        try:
            digest = sha256_file(path)
        except OSError:
            log.warning("Hash impossible, fichier ignoré : %s", path)
            continue
        hashes.setdefault(digest, []).append(path)
    return hashes


# ---------------------------------------------------------------------------
# Rapport CSV
# ---------------------------------------------------------------------------

REPORT_FIELDS = (
    "source",
    "destination",
    "action",
    "sha256",
    "taken_at",
    "reason",
    "size_bytes",
    "exif_status",
    "exif_detail",
)


@dataclass
class FileResult:
    source: Path
    destination: Optional[Path] = None
    action: str = ""  # copied | moved | skipped_duplicate | quarantined | dry_run | error
    sha256: str = ""
    taken_at: Optional[datetime] = None
    reason: str = ""
    size_bytes: int = 0
    exif_status: str = ""
    exif_detail: str = ""


def write_report_csv(path: Path, results: Iterable[FileResult]) -> None:
    """Écrit le rapport CSV (crée les répertoires parents si besoin)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=REPORT_FIELDS)
        writer.writeheader()
        for r in results:
            writer.writerow(
                {
                    "source": str(r.source),
                    "destination": str(r.destination) if r.destination else "",
                    "action": r.action,
                    "sha256": r.sha256,
                    "taken_at": r.taken_at.isoformat() if r.taken_at else "",
                    "reason": r.reason,
                    "size_bytes": r.size_bytes,
                    "exif_status": r.exif_status,
                    "exif_detail": r.exif_detail,
                }
            )


# ---------------------------------------------------------------------------
# Manifeste de reprise (reprise incrémentale validée)
# ---------------------------------------------------------------------------

MANIFEST_VERSION = 1


def load_manifest(path: Path) -> dict:
    """Charge un manifeste JSON ; retourne une structure vide si absent."""
    manifest = {"version": MANIFEST_VERSION, "entries": {}}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            manifest["entries"] = data["entries"]
            manifest["version"] = data.get("version", MANIFEST_VERSION)
    except (OSError, json.JSONDecodeError):
        log.info("Manifeste absent ou illisible, on repart de zéro : %s", path)
    return manifest


def save_manifest(path: Path, manifest: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest["version"] = MANIFEST_VERSION
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Réinjection EXIF (exiftool) et alignement mtime
# ---------------------------------------------------------------------------

_EXIF_DATE_FORMATS = ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S")


def find_exiftool() -> Optional[str]:
    """Chemin de l'exécutable exiftool, ou None s'il est absent.

    Outre le PATH, on vérifie l'emplacement d'installation classique
    d'ExifTool sous Windows (utile si le terminal a un PATH périmé).
    """
    found = shutil.which("exiftool")
    if found:
        return found
    local = Path.home() / "AppData" / "Local" / "Programs" / "ExifTool" / "exiftool.exe"
    if local.is_file():
        return str(local)
    return None


def _valid_exif_date(value: Optional[str]) -> bool:
    """Vrai si la chaîne ressemble à une date EXIF exploitable."""
    if not value:
        return False
    for fmt in _EXIF_DATE_FORMATS:
        try:
            datetime.strptime(value.strip(), fmt)
            return True
        except ValueError:
            continue
    return False


def _read_exif_original(path: Path, exiftool: str) -> Optional[str]:
    """DateTimeOriginal existante via exiftool (lecture seule). None si absent."""
    try:
        proc = subprocess.run(
            [exiftool, "-json", "-DateTimeOriginal", str(path)],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        data = json.loads(proc.stdout)
        value = data[0].get("DateTimeOriginal") if data else None
    except (json.JSONDecodeError, IndexError, AttributeError):
        return None
    return value if isinstance(value, str) and value.strip() else None


def _has_gps(metadata: Optional[TakeoutMetadata]) -> bool:
    """Vrai si geoData/geoDataExif fournit des coordonnées non nulles et non (0,0)."""
    if metadata is None:
        return False
    lat, lon = metadata.latitude, metadata.longitude
    return (
        lat is not None and lon is not None and (lat != 0.0 or lon != 0.0)
    )


def _write_exif(
    dest: Path,
    metadata: Optional[TakeoutMetadata],
    taken_dt: Optional[datetime],
    exiftool: str,
) -> tuple[str, str]:
    """Réinjecte dates/GPS sur le fichier destination via exiftool.

    Retourne (exif_status, exif_detail). Ne lève jamais d'exception :
    un échec exiftool est journalisé et laisse la copie intacte.
    """
    try:
        existing = _read_exif_original(dest, exiftool)
        keep_date = _valid_exif_date(existing)
        write_dates = not keep_date and taken_dt is not None
        write_gps = _has_gps(metadata)

        if not write_dates and not write_gps:
            return "kept_existing_exif", "DateTimeOriginal existant conservé"

        args = ["-overwrite_original"]
        if write_dates and taken_dt is not None:
            stamp = taken_dt.strftime("%Y:%m:%d %H:%M:%S")
            args += [
                f"-DateTimeOriginal={stamp}",
                f"-CreateDate={stamp}",
                f"-ModifyDate={stamp}",
            ]
        if write_gps:
            lat, lon = metadata.latitude, metadata.longitude
            args += [
                f"-GPSLatitude={lat}",
                f"-GPSLatitudeRef={'N' if lat >= 0 else 'S'}",
                f"-GPSLongitude={lon}",
                f"-GPSLongitudeRef={'E' if lon >= 0 else 'W'}",
            ]
        args.append(str(dest))

        proc = subprocess.run(
            [exiftool, *args],
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "erreur exiftool").strip()
            return "error", detail[:300]
        parts = []
        if write_dates:
            parts.append("dates réinjectées")
        if write_gps:
            parts.append("GPS écrit")
        if keep_date:
            parts.append("date EXIF existante conservée")
        return "written", "; ".join(parts)
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", str(exc)[:300]


def _post_metadata(
    result: FileResult,
    source_path: Path,
    metadata: Optional[TakeoutMetadata],
    *,
    exiftool: Optional[str],
    write_exif: bool,
    align_mtime: bool,
    dry_run: bool,
) -> None:
    """Applique EXIF/mtime sur la destination et remplit exif_status/detail.

    En dry-run : aucune écriture, seulement le statut simulé (la source
    est inspectée en lecture seule pour connaître l'EXIF existant).
    """
    details: list[str] = []

    if result.action in ("copied", "moved") and result.destination is not None:
        dest = result.destination
        if align_mtime and result.taken_at is not None:
            try:
                ts = result.taken_at.timestamp()
                os.utime(dest, (ts, ts))
                details.append("mtime aligné sur la date de prise de vue")
            except OSError as exc:
                details.append(f"alignement mtime impossible : {exc}")
        if write_exif and exiftool:
            status, detail = _write_exif(dest, metadata, result.taken_at, exiftool)
            result.exif_status = status
            if detail:
                details.append(detail)
        elif write_exif:
            result.exif_status = "skipped_no_exiftool"
    elif result.action == "dry_run" and result.destination is not None:
        # Simulation : on inspecte la source (identique à la future copie).
        if write_exif:
            if exiftool is None:
                result.exif_status = "skipped_no_exiftool"
                details.append("exiftool absent du PATH")
            else:
                existing = _read_exif_original(source_path, exiftool)
                need_dates = not _valid_exif_date(existing)
                need_gps = _has_gps(metadata)
                if need_dates or need_gps:
                    result.exif_status = "would_write"
                    what = []
                    if need_dates:
                        what.append("dates")
                    if need_gps:
                        what.append("GPS")
                    details.append("serait réécrit : " + "+".join(what))
                else:
                    result.exif_status = "kept_existing_exif"
                    details.append("EXIF existant conservé")
        if align_mtime:
            details.append("mtime serait aligné")
    else:
        if result.action == "error":
            result.exif_status = "error"
        elif write_exif or align_mtime:
            result.exif_status = "skipped"

    if details:
        result.exif_detail = "; ".join(details)


# ---------------------------------------------------------------------------
# Traitement principal
# ---------------------------------------------------------------------------


def process_takeout(
    input_dir: Path,
    output_dir: Path,
    *,
    extensions: Optional[Iterable[str]] = None,
    timezone_name: str = "Europe/Paris",
    duplicates: str = "skip",
    duplicates_dir: Optional[Path] = None,
    dry_run: bool = False,
    move: bool = False,
    report_path: Optional[Path] = None,
    resume_manifest: Optional[Path] = None,
    write_exif: bool = False,
    align_mtime: bool = False,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> list[FileResult]:
    """Trie ``input_dir`` dans ``output_dir`` selon AAAA/MM.

    Retourne la liste des FileResult (une par fichier média rencontré,
    ou par erreur). ``progress_cb(done, total)`` est appelé après chaque
    fichier ; ``should_cancel()`` permet un arrêt propre.
    """
    if duplicates not in DUPLICATE_POLICIES:
        raise ValueError(f"duplicates doit être l'un de {DUPLICATE_POLICIES}")
    if duplicates == "quarantine" and duplicates_dir is None:
        raise ValueError("duplicates='quarantine' exige duplicates_dir")

    exiftool = find_exiftool() if write_exif else None
    if write_exif and exiftool is None and not dry_run:
        raise ValueError(
            "--write-exif demandé mais 'exiftool' est introuvable dans le PATH. "
            "Installez ExifTool (https://exiftool.org) ou désactivez l'option."
        )

    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    exts = {e.lower() for e in (extensions or DEFAULT_EXTENSIONS)}
    tz = load_timezone(timezone_name)
    meta_indexes: dict[Path, _DirMetaIndex] = {}

    # La sortie et le dossier de quarantaine sont exclus du parcours :
    # indispensable si l'un d'eux se trouve dans la source.
    exclude_dirs = [output_dir]
    if duplicates_dir is not None:
        exclude_dirs.append(Path(duplicates_dir))
    files = list(iter_media_files(input_dir, exts, exclude=exclude_dirs))

    manifest = load_manifest(resume_manifest) if resume_manifest else None
    manifest_entries = manifest["entries"] if manifest else {}

    total = len(files)
    if not output_dir.exists() and not dry_run:
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            # chaque fichier sera rapporté en erreur individuellement
            log.error("Impossible de créer la sortie %s : %s", output_dir, exc)

    # Pré-scan SHA-256 de la cible pour la détection incrémentale.
    known_hashes: dict[str, list[Path]] = {}
    if output_dir.is_dir():
        known_hashes = scan_existing_hashes(output_dir, exts)

    taken: set[Path] = set()
    seen_hashes: dict[str, Path] = {}  # hash -> première destination vue
    results: list[FileResult] = []

    for done, media in enumerate(files, start=1):
        if should_cancel and should_cancel():
            log.info("Traitement annulé après %d/%d fichiers.", done - 1, total)
            break

        result = FileResult(source=media)
        metadata: Optional[TakeoutMetadata] = None
        try:
            result.size_bytes = media.stat().st_size
            digest = sha256_file(media)
            result.sha256 = digest

            # Reprise : déjà traité et destination toujours présente.
            entry = manifest_entries.get(digest)
            if entry and Path(entry.get("destination", "")).exists():
                result.action = "skipped_manifest"
                result.reason = "déjà traité selon le manifeste"
                result.destination = Path(entry["destination"])
                _post_metadata(
                    result, media, None, exiftool=exiftool,
                    write_exif=write_exif, align_mtime=align_mtime,
                    dry_run=dry_run,
                )
                results.append(result)
                if progress_cb:
                    try:
                        progress_cb(done, total)
                    except Exception:
                        log.debug("progress_cb en échec", exc_info=True)
                continue

            directory = media.parent
            index = meta_indexes.get(directory)
            if index is None:
                index = meta_indexes[directory] = _DirMetaIndex(directory)
            metadata = index.find(media)

            dt = taken_datetime(media, metadata, tz)
            result.taken_at = dt
            base = destination_for(output_dir, media.name, dt)
            is_duplicate = digest in known_hashes or digest in seen_hashes

            if is_duplicate and duplicates != "keep":
                if duplicates == "skip":
                    result.action = "skipped_duplicate"
                    result.reason = "sha256 déjà présent dans la sortie"
                else:  # quarantine
                    qdir = Path(duplicates_dir)
                    if not dry_run:
                        qdir.mkdir(parents=True, exist_ok=True)
                    qbase = qdir / sanitize_filename(media.name)
                    qdest = unique_destination(qbase, taken) if not dry_run else qbase
                    result.destination = qdest
                    if not dry_run:
                        shutil.move(str(media), str(qdest))
                    result.action = "quarantined"
                    result.reason = "sha256 déjà présent ; déplacé hors de l'entrée"
            else:
                if is_duplicate:
                    result.reason = "doublon conservé (politique keep)"
                dest = unique_destination(base, taken)
                result.destination = dest
                if dry_run:
                    result.action = "dry_run"
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if move:
                        shutil.move(str(media), str(dest))
                        result.action = "moved"
                    else:
                        shutil.copy2(str(media), str(dest))
                        result.action = "copied"
                    if manifest is not None:
                        manifest_entries[digest] = {
                            "source": str(media),
                            "destination": str(dest),
                            "action": result.action,
                            "processed_at": datetime.now(timezone.utc).isoformat(),
                        }
                seen_hashes.setdefault(digest, dest)

        except OSError as exc:
            result.action = "error"
            result.reason = str(exc)
            log.warning("Erreur sur %s : %s", media, exc)

        _post_metadata(
            result, media, metadata, exiftool=exiftool,
            write_exif=write_exif, align_mtime=align_mtime, dry_run=dry_run,
        )
        results.append(result)
        if progress_cb:
            try:
                progress_cb(done, total)
            except Exception:
                log.debug("progress_cb en échec", exc_info=True)

    if manifest is not None and not dry_run:
        save_manifest(Path(resume_manifest), manifest)

    if report_path is not None:
        write_report_csv(Path(report_path), results)
    return results


def summarize(results: Iterable[FileResult]) -> dict[str, int]:
    """Compte les actions pour un résumé final (CLI/IHM)."""
    counts: dict[str, int] = {}
    for r in results:
        counts[r.action] = counts.get(r.action, 0) + 1
    return counts
