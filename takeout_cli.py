#!/usr/bin/env python3
"""CLI de tri Google Takeout : classe les médias en AAAA/MM.

Exemples :
    python takeout_cli.py --input Takeout --output PhotosTriees
    python takeout_cli.py -i Takeout -o Sortie --dry-run --report rapport.csv
    python takeout_cli.py -i Takeout -o Sortie --duplicates quarantine \\
        --duplicates-dir _doublons --resume-manifest manifeste.json
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import takeout_core as core


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="takeout_cli",
        description="Trie un export Google Takeout en arborescence AAAA/MM.",
    )
    parser.add_argument(
        "--input", "-i", required=True, type=Path,
        help="dossier source (export Takeout)",
    )
    parser.add_argument(
        "--output", "-o", required=True, type=Path,
        help="dossier de destination (sera créé si absent)",
    )
    parser.add_argument(
        "--extensions", type=str, default=None,
        help="extensions séparées par des virgules "
             "(défaut : liste Takeout intégrée)",
    )
    parser.add_argument(
        "--timezone", type=str, default="Europe/Paris",
        help="fuseau IANA pour AAAA/MM (défaut : Europe/Paris)",
    )
    parser.add_argument(
        "--duplicates", choices=core.DUPLICATE_POLICIES, default="skip",
        help="politique doublons SHA-256 : skip (défaut), quarantine, keep",
    )
    parser.add_argument(
        "--duplicates-dir", type=Path, default=None,
        help="dossier de mise de côté (requis si --duplicates quarantine)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="simule sans rien écrire (hormis le rapport)",
    )
    parser.add_argument(
        "--move", action="store_true",
        help="déplace les médias au lieu de les copier (les .json restent)",
    )
    parser.add_argument(
        "--report", type=Path, default=None,
        help="chemin du rapport CSV",
    )
    parser.add_argument(
        "--resume-manifest", type=Path, default=None,
        help="manifeste JSON de reprise : évite de retraiter un lot déjà fait",
    )
    parser.add_argument(
        "--write-exif", action="store_true",
        help="réinjecte dates/GPS EXIF sur les copies via exiftool "
             "(n'écrase jamais un DateTimeOriginal existant)",
    )
    parser.add_argument(
        "--align-mtime", action="store_true",
        help="aligne la date de modification des copies sur la date de prise de vue",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="pas de progression temps réel",
    )
    return parser


def parse_extensions(raw: str | None) -> list[str] | None:
    """'jpg,png' ou '.jpg,.png' -> ['.jpg', '.png'] ; None si non fourni."""
    if not raw:
        return None
    exts = []
    for item in raw.split(","):
        item = item.strip().lower()
        if not item:
            continue
        exts.append(item if item.startswith(".") else "." + item)
    return exts or None


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    # Consoles Windows : s'assurer que les accents s'affichent correctement.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and stream.encoding:
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)

    input_dir = args.input
    output_dir = args.output
    if not input_dir.is_dir():
        print(f"Erreur : --input '{input_dir}' n'est pas un dossier existant.",
              file=sys.stderr)
        return 2

    if args.duplicates == "quarantine":
        if args.duplicates_dir is None:
            print("Erreur : --duplicates quarantine exige --duplicates-dir.",
                  file=sys.stderr)
            return 2
        # La quarantaine ne doit pas être scannée comme contenu de sortie.
        if _is_within(args.duplicates_dir, output_dir):
            print("Erreur : --duplicates-dir ne peut pas être dans --output.",
                  file=sys.stderr)
            return 2

    extensions = parse_extensions(args.extensions)

    start = time.monotonic()
    last_line = [0]

    def progress(done: int, total: int) -> None:
        if args.quiet:
            return
        # Une ligne toutes les ~2 % ou tous les 25 fichiers, + temps écoulé.
        step = max(1, total // 50)
        if done == total or done - last_line[0] >= step:
            last_line[0] = done
            elapsed = time.monotonic() - start
            print(f"\r{done}/{total} fichiers ({elapsed:.0f}s)", end="",
                  flush=True)

    try:
        results = core.process_takeout(
            input_dir,
            output_dir,
            extensions=extensions,
            timezone_name=args.timezone,
            duplicates=args.duplicates,
            duplicates_dir=args.duplicates_dir,
            dry_run=args.dry_run,
            move=args.move,
            report_path=args.report,
            resume_manifest=args.resume_manifest,
            write_exif=args.write_exif,
            align_mtime=args.align_mtime,
            progress_cb=progress,
        )
    except KeyboardInterrupt:
        print("\nInterrompu par l'utilisateur.", file=sys.stderr)
        return 130
    except ValueError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2

    if not args.quiet:
        print()

    counts = core.summarize(results)
    elapsed = time.monotonic() - start
    mode = "DRY-RUN" if args.dry_run else ("MOVE" if args.move else "COPY")
    print(f"Terminé en {elapsed:.1f}s — {len(results)} fichiers ({mode}) :")
    labels = {
        "copied": "copiés",
        "moved": "déplacés",
        "skipped_duplicate": "doublons ignorés",
        "quarantined": "mis en quarantaine",
        "skipped_manifest": "déjà traités (manifeste)",
        "dry_run": "à traiter (dry-run)",
        "error": "erreurs",
    }
    for action, count in sorted(counts.items()):
        print(f"  {labels.get(action, action)} : {count}")
    errors = [r for r in results if r.action == "error"]
    for r in errors[:10]:
        print(f"  ! {r.source} : {r.reason}", file=sys.stderr)
    if args.report:
        print(f"Rapport : {args.report}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
