"""Tests unitaires du Lot 1 : matching JSON, SHA-256, AAAA/MM, collisions,
doublons et mode incrémental."""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import takeout_core as core

UTC = timezone.utc
PARIS = core.load_timezone("Europe/Paris")


def write_media(directory: Path, name: str, content: bytes = b"data") -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def write_json(path: Path, title: str, ts: str = "1441985580", key: str = "photoTakenTime"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({key: {"timestamp": ts, "formatted": ""}, "title": title}),
        encoding="utf-8",
    )
    return path


def actions(results):
    return {r.source.name: r for r in results}


# ---------------------------------------------------------------------------
# Matching JSON Takeout
# ---------------------------------------------------------------------------


def test_metadata_supplemental(tmp_path):
    media = write_media(tmp_path, "IMG_1.jpg")
    write_json(tmp_path / "IMG_1.jpg.supplemental-metadata.json", "IMG_1.jpg")
    index = core._DirMetaIndex(tmp_path)
    meta = index.find(media)
    assert meta is not None
    assert meta.timestamp == 1441985580
    assert meta.source.name.endswith("supplemental-metadata.json")


def test_metadata_plain_json(tmp_path):
    media = write_media(tmp_path, "photo.png")
    write_json(tmp_path / "photo.png.json", "photo.png")
    index = core._DirMetaIndex(tmp_path)
    meta = index.find(media)
    assert meta is not None and meta.timestamp == 1441985580


def test_metadata_found_by_title_scan(tmp_path):
    """JSON au nom quelconque, retrouvé via le champ 'title'."""
    media = write_media(tmp_path / "SousDossier", "renomme.jpg")
    # Le titre Takeout correspond au nom d'origine, pas forcément au fichier.
    write_json(tmp_path / "SousDossier" / "metadata.json", "renomme.jpg")
    index = core._DirMetaIndex(media.parent)
    meta = index.find(media)
    assert meta is not None and meta.timestamp == 1441985580


def test_metadata_creationtime_fallback(tmp_path):
    media = write_media(tmp_path, "old.jpg")
    write_json(tmp_path / "old.jpg.json", "old.jpg", ts="1400000000", key="creationTime")
    index = core._DirMetaIndex(tmp_path)
    meta = index.find(media)
    assert meta.timestamp == 1400000000


def test_metadata_missing_json(tmp_path):
    media = write_media(tmp_path, "seul.jpg")
    index = core._DirMetaIndex(tmp_path)
    assert index.find(media) is None


def test_metadata_corrupt_json_ignored(tmp_path):
    media = write_media(tmp_path, "casse.jpg")
    (tmp_path / "casse.jpg.json").write_text("{pas du json", encoding="utf-8")
    index = core._DirMetaIndex(tmp_path)
    assert index.find(media) is None


def test_parse_timestamp_string_and_int(tmp_path):
    assert core._parse_timestamp("1441985580") == 1441985580
    assert core._parse_timestamp(1441985580) == 1441985580
    assert core._parse_timestamp("1441985580.0") == 1441985580
    assert core._parse_timestamp("abc") is None
    assert core._parse_timestamp(None) is None


# ---------------------------------------------------------------------------
# Hash SHA-256 et dates
# ---------------------------------------------------------------------------


def test_sha256_file_streaming(tmp_path):
    f = write_media(tmp_path, "a.bin", b"abc")
    assert core.sha256_file(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_taken_datetime_prefers_photo_taken(tmp_path):
    media = write_media(tmp_path, "x.jpg")
    meta = core.TakeoutMetadata(timestamp=1441985580)
    dt = core.taken_datetime(media, meta, PARIS)
    assert (dt.year, dt.month, dt.day) == (2015, 9, 11)
    assert dt.utcoffset().total_seconds() == 7200  # UTC+2 en septembre


def test_taken_datetime_falls_back_to_mtime(tmp_path):
    media = write_media(tmp_path, "x.jpg")
    dt = core.taken_datetime(media, None, UTC)
    assert dt.tzinfo is UTC


def test_destination_for_year_month(tmp_path):
    dest = core.destination_for(tmp_path, "IMG.jpg", datetime(2015, 9, 11, tzinfo=UTC))
    assert dest == tmp_path / "2015" / "Septembre" / "IMG.jpg"


def test_sanitize_filename():
    assert core.sanitize_filename('a<b>c:d"e/f\\g|h?i*j') == "a_b_c_d_e_f_g_h_i_j"
    assert core.sanitize_filename("...") == "_"


# ---------------------------------------------------------------------------
# Collisions
# ---------------------------------------------------------------------------


def test_unique_destination_collision(tmp_path):
    base = tmp_path / "photo.jpg"
    base.write_bytes(b"x")
    taken: set = set()
    d1 = core.unique_destination(base, taken)
    d2 = core.unique_destination(base, taken)
    assert d1.name == "photo_1.jpg"
    assert d2.name == "photo_2.jpg"


def test_unique_destination_long_filename(tmp_path):
    """Un nom très long est tronqué sous la limite MAX_PATH."""
    long_name = "a" * 300 + ".jpg"
    base = tmp_path / long_name
    taken: set = set()
    dest = core.unique_destination(base, taken)
    assert len(str(dest)) <= core.MAX_PATH_CHARS
    assert dest.suffix == ".jpg"
    assert dest.stem.startswith("a")


def test_process_long_filename_end_to_end(tmp_path):
    src = tmp_path / "src"
    deep_out = tmp_path / ("d" * 100) / ("e" * 20)
    write_media(src, "x" * 100 + ".jpg", b"LONG")
    results = core.process_takeout(src, deep_out)
    r = results[0]
    assert r.action == "copied"
    assert len(str(r.destination)) <= core.MAX_PATH_CHARS
    assert r.destination.exists()


# ---------------------------------------------------------------------------
# Traitement de bout en bout
# ---------------------------------------------------------------------------


def make_takeout(tmp_path):
    """Petit Takeout factice : 2 photos datées + 1 sans JSON."""
    src = tmp_path / "Takeout"
    write_media(src / "Bretagne", "a.jpg", b"AAA")
    write_json(src / "Bretagne" / "a.jpg.supplemental-metadata.json", "a.jpg")
    write_media(src / "fleurs", "b.jpg", b"BBB")
    write_json(src / "fleurs" / "b.jpg.json", "b.jpg", ts="1400000000", key="creationTime")
    write_media(src / "Divers", "c.png", b"CCC")  # pas de JSON -> mtime
    return src


def test_process_copies_into_year_month(tmp_path):
    src = make_takeout(tmp_path)
    out = tmp_path / "out"
    results = core.process_takeout(src, out, timezone_name="Europe/Paris")
    by_name = actions(results)

    assert by_name["a.jpg"].action == "copied"
    assert by_name["a.jpg"].destination == out / "2015" / "Septembre" / "a.jpg"
    assert by_name["b.jpg"].destination == out / "2014" / "Mai" / "b.jpg"
    # c.png sans JSON : rangé selon sa mtime (année courante)
    assert by_name["c.png"].destination.parent.parent.parent == out
    assert all(r.destination.exists() for r in results)
    # les .json sources ne sont jamais supprimés/déplacés
    assert (src / "Bretagne" / "a.jpg.supplemental-metadata.json").exists()


def test_process_dry_run_writes_nothing(tmp_path):
    src = make_takeout(tmp_path)
    out = tmp_path / "out"
    report = tmp_path / "rapport.csv"
    results = core.process_takeout(src, out, dry_run=True, report_path=report)
    assert all(r.action == "dry_run" for r in results)
    assert not out.exists()
    assert report.exists()


def test_process_move_relocates_media(tmp_path):
    src = tmp_path / "src"
    write_media(src, "m.jpg", b"MMM")
    write_json(src / "m.jpg.json", "m.jpg")
    out = tmp_path / "out"
    results = core.process_takeout(src, out, move=True)
    r = results[0]
    assert r.action == "moved"
    assert not (src / "m.jpg").exists()
    assert r.destination.exists()
    assert (src / "m.jpg.json").exists()  # JSON conservé sur place


def test_duplicate_skip_policy(tmp_path):
    src = tmp_path / "src"
    write_media(src, "un.jpg", b"IDENTIQUE")
    write_media(src, "deux.jpg", b"IDENTIQUE")
    out = tmp_path / "out"
    # pré-remplir la sortie avec le même contenu
    write_media(out / "2020" / "Janvier", "existant.jpg", b"IDENTIQUE")

    results = core.process_takeout(src, out, duplicates="skip")
    by_name = actions(results)
    assert by_name["un.jpg"].action == "skipped_duplicate"
    assert by_name["deux.jpg"].action == "skipped_duplicate"
    assert len(list(out.rglob("*.jpg"))) == 1  # rien de copié en plus


def test_duplicate_keep_policy(tmp_path):
    src = tmp_path / "src"
    # même nom de fichier, contenu identique, deux dossiers sources
    write_media(src / "d1", "photo.jpg", b"IDENTIQUE")
    write_media(src / "d2", "photo.jpg", b"IDENTIQUE")
    write_json(src / "d1" / "photo.jpg.json", "photo.jpg", ts="1441985580")
    write_json(src / "d2" / "photo.jpg.json", "photo.jpg", ts="1441985581")
    out = tmp_path / "out"

    results = core.process_takeout(src, out, duplicates="keep", timezone_name="Europe/Paris")
    assert len(results) == 2
    assert all(r.action == "copied" for r in results)
    assert any("doublon conservé" in r.reason for r in results)
    # même mois + même nom -> collision gérée par _1
    names = {p.name for p in (out / "2015" / "Septembre").iterdir()}
    assert names == {"photo.jpg", "photo_1.jpg"}


def test_duplicate_quarantine_policy(tmp_path):
    src = tmp_path / "src"
    write_media(src, "un.jpg", b"IDENTIQUE")
    write_media(src, "deux.jpg", b"IDENTIQUE")
    out = tmp_path / "out"
    qdir = tmp_path / "doublons"
    write_media(out / "2020" / "Janvier", "existant.jpg", b"IDENTIQUE")

    results = core.process_takeout(
        src, out, duplicates="quarantine", duplicates_dir=qdir
    )
    by_name = actions(results)
    assert by_name["un.jpg"].action == "quarantined"
    assert by_name["deux.jpg"].action == "quarantined"
    assert not (src / "un.jpg").exists()          # sorti de l'entrée
    assert (qdir / "un.jpg").exists()             # mis de côté
    assert not (src / "deux.jpg").exists()


def test_duplicate_within_same_run(tmp_path):
    """Deux fichiers identiques dans la même fournée : le second est doublon."""
    src = tmp_path / "src"
    write_media(src / "d1", "a.jpg", b"MEME")
    write_media(src / "d2", "b.jpg", b"MEME")
    write_json(src / "d1" / "a.jpg.json", "a.jpg", ts="1441985580")
    write_json(src / "d2" / "b.jpg.json", "b.jpg", ts="1441985581")
    out = tmp_path / "out"
    results = core.process_takeout(src, out, duplicates="skip", timezone_name="Europe/Paris")
    by_name = actions(results)
    assert by_name["a.jpg"].action == "copied"
    assert by_name["b.jpg"].action == "skipped_duplicate"


def test_incremental_second_run(tmp_path):
    """2e passage : la photo déjà sortie n'est pas retraitée, la nouvelle l'est."""
    src = tmp_path / "src"
    write_media(src, "vieux.jpg", b"VIEUX")
    write_json(src / "vieux.jpg.json", "vieux.jpg", ts="1441985580")
    out = tmp_path / "out"

    r1 = core.process_takeout(src, out, duplicates="skip", timezone_name="Europe/Paris")
    assert actions(r1)["vieux.jpg"].action == "copied"

    # ajout d'une nouvelle photo dans le Takeout
    write_media(src, "neuf.jpg", b"NEUF")
    write_json(src / "neuf.jpg.json", "neuf.jpg", ts="1500000000")

    r2 = core.process_takeout(src, out, duplicates="skip", timezone_name="Europe/Paris")
    by_name = actions(r2)
    assert by_name["vieux.jpg"].action == "skipped_duplicate"  # hash connu
    assert by_name["neuf.jpg"].action == "copied"
    assert (out / "2015" / "Septembre" / "vieux.jpg").exists()
    assert (out / "2017" / "Juillet" / "neuf.jpg").exists()


def test_extensions_filter(tmp_path):
    src = tmp_path / "src"
    write_media(src, "photo.jpg", b"JPG")
    write_media(src, "notes.txt", b"TXT")
    write_media(src, "clip.mp4", b"MP4")
    out = tmp_path / "out"
    results = core.process_takeout(src, out, extensions={".jpg"})
    assert {r.source.name for r in results} == {"photo.jpg"}


def test_report_csv_content(tmp_path):
    src = tmp_path / "src"
    write_media(src, "r.jpg", b"RAPPORT")
    write_json(src / "r.jpg.json", "r.jpg", ts="1441985580")
    out = tmp_path / "out"
    report = tmp_path / "sous" / "rapport.csv"
    core.process_takeout(src, out, report_path=report, timezone_name="Europe/Paris")

    rows = list(csv.DictReader(report.open(encoding="utf-8-sig")))
    assert len(rows) == 1
    row = rows[0]
    assert row["action"] == "copied"
    assert row["sha256"] == core.sha256_file(src / "r.jpg")
    assert row["taken_at"].startswith("2015-09-11T17:33:00")
    assert row["destination"].endswith("r.jpg")


def test_process_cancel(tmp_path):
    src = tmp_path / "src"
    for i in range(5):
        write_media(src, f"f{i}.jpg", f"C{i}".encode())
    out = tmp_path / "out"
    calls = {"n": 0}

    def cancel_after_one():
        calls["n"] += 1
        return calls["n"] > 1

    results = core.process_takeout(src, out, should_cancel=cancel_after_one)
    assert len(results) == 1


def test_summarize(tmp_path):
    src = make_takeout(tmp_path)
    out = tmp_path / "out"
    results = core.process_takeout(src, out)
    counts = core.summarize(results)
    assert counts.get("copied") == 3
