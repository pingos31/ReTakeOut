"""Tests du Lot 2 : CLI (takeout_cli) et manifeste de reprise."""

import csv
import json
from pathlib import Path

import pytest

import takeout_cli
import takeout_core as core


def write_media(directory: Path, name: str, content: bytes) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def write_json(path: Path, title: str, ts: str = "1441985580"):
    path.write_text(
        json.dumps({"photoTakenTime": {"timestamp": ts}, "title": title}),
        encoding="utf-8",
    )


def make_src(tmp_path) -> Path:
    src = tmp_path / "Takeout"
    write_media(src / "A", "one.jpg", b"UN")
    write_json(src / "A" / "one.jpg.json", "one.jpg")
    write_media(src / "B", "two.jpg", b"DEUX")
    write_json(src / "B" / "two.jpg.json", "two.jpg", ts="1500000000")
    return src


# ---------------------------------------------------------------------------
# Manifeste de reprise
# ---------------------------------------------------------------------------


def test_manifest_skips_already_processed(tmp_path):
    src = make_src(tmp_path)
    out = tmp_path / "out"
    manifest = tmp_path / "manifeste.json"

    r1 = core.process_takeout(src, out, resume_manifest=manifest,
                              timezone_name="Europe/Paris")
    assert all(r.action == "copied" for r in r1)
    assert manifest.exists()
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert len(data["entries"]) == 2

    r2 = core.process_takeout(src, out, resume_manifest=manifest,
                              timezone_name="Europe/Paris")
    assert all(r.action == "skipped_manifest" for r in r2)

    # Si une sortie est supprimée, le manifeste ne doit pas bloquer le re-traitement.
    (out / "2015" / "Septembre" / "one.jpg").unlink()
    r3 = core.process_takeout(src, out, resume_manifest=manifest,
                              timezone_name="Europe/Paris")
    by_name = {r.source.name: r for r in r3}
    assert by_name["one.jpg"].action == "copied"
    assert by_name["two.jpg"].action == "skipped_manifest"


def test_manifest_not_written_on_dry_run(tmp_path):
    src = make_src(tmp_path)
    manifest = tmp_path / "manifeste.json"
    core.process_takeout(src, tmp_path / "out", dry_run=True,
                         resume_manifest=manifest)
    assert not manifest.exists()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_dry_run(tmp_path, capsys):
    src = make_src(tmp_path)
    out = tmp_path / "out"
    report = tmp_path / "rapport.csv"
    rc = takeout_cli.main([
        "--input", str(src), "--output", str(out),
        "--dry-run", "--report", str(report),
    ])
    assert rc == 0
    assert not out.exists()
    rows = list(csv.DictReader(report.open(encoding="utf-8-sig")))
    assert len(rows) == 2
    assert "DRY-RUN" in capsys.readouterr().out


def test_cli_copy_end_to_end(tmp_path, capsys):
    src = make_src(tmp_path)
    out = tmp_path / "out"
    rc = takeout_cli.main([
        "--input", str(src), "--output", str(out),
        "--timezone", "Europe/Paris", "--quiet",
    ])
    assert rc == 0
    assert (out / "2015" / "Septembre" / "one.jpg").exists()
    assert (out / "2017" / "Juillet" / "two.jpg").exists()
    # sources intactes
    assert (src / "A" / "one.jpg").exists()
    assert (src / "A" / "one.jpg.json").exists()


def test_cli_quarantine_requires_dir(tmp_path):
    src = make_src(tmp_path)
    rc = takeout_cli.main([
        "--input", str(src), "--output", str(tmp_path / "out"),
        "--duplicates", "quarantine",
    ])
    assert rc == 2


def test_cli_quarantine_dir_inside_output_rejected(tmp_path):
    src = make_src(tmp_path)
    out = tmp_path / "out"
    rc = takeout_cli.main([
        "--input", str(src), "--output", str(out),
        "--duplicates", "quarantine",
        "--duplicates-dir", str(out / "doublons"),
    ])
    assert rc == 2


def test_cli_quarantine_flow(tmp_path):
    src = tmp_path / "src"
    write_media(src, "m.jpg", b"CONTENU")
    write_json(src / "m.jpg.json", "m.jpg")
    out = tmp_path / "out"
    qdir = tmp_path / "quarantaine"
    # sortie pré-existante avec le même contenu
    write_media(out / "2020" / "Janvier", "deja.jpg", b"CONTENU")

    rc = takeout_cli.main([
        "--input", str(src), "--output", str(out),
        "--duplicates", "quarantine", "--duplicates-dir", str(qdir),
        "--quiet",
    ])
    assert rc == 0
    assert (qdir / "m.jpg").exists()
    assert not (src / "m.jpg").exists()


def test_cli_bad_input(tmp_path):
    rc = takeout_cli.main([
        "--input", str(tmp_path / "inexistant"),
        "--output", str(tmp_path / "out"),
    ])
    assert rc == 2


def test_cli_extensions_parse():
    assert takeout_cli.parse_extensions("jpg,png") == [".jpg", ".png"]
    assert takeout_cli.parse_extensions(".JPG, .PNG") == [".jpg", ".png"]
    assert takeout_cli.parse_extensions(None) is None
    assert takeout_cli.parse_extensions("") is None


def test_output_inside_input_not_rescanned(tmp_path):
    """Si --output est dans --input, les fichiers triés ne sont pas retraités."""
    src = tmp_path / "Takeout"
    write_media(src, "x.jpg", b"XXX")
    write_json(src / "x.jpg.json", "x.jpg", ts="1441985580")
    out = src / "Trie"

    rc = takeout_cli.main([
        "--input", str(src), "--output", str(out),
        "--timezone", "Europe/Paris", "--quiet",
    ])
    assert rc == 0
    # un seul fichier en sortie, pas de récursion
    media = list(out.rglob("*.jpg"))
    assert len(media) == 1
    assert media[0].name == "x.jpg"
