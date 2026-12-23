"""Tests du Lot 3 : réinjection EXIF (exiftool mocké) et alignement mtime."""

import json
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import takeout_core as core

PARIS = core.load_timezone("Europe/Paris")


def write_media(directory: Path, name: str, content: bytes = b"data") -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def write_takeout_json(
    path: Path,
    title: str,
    ts: str = "1441985580",
    lat=None,
    lon=None,
):
    geo = {}
    if lat is not None or lon is not None:
        geo = {"latitude": lat if lat is not None else 0.0,
               "longitude": lon if lon is not None else 0.0}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({
            "photoTakenTime": {"timestamp": ts},
            "title": title,
            "geoData": geo,
        }),
        encoding="utf-8",
    )


class FakeExiftool:
    """Mock de subprocess.run : 'existing_exif' = DateTimeOriginal lu."""

    def __init__(self, existing_exif: str | None = None):
        self.existing_exif = existing_exif
        self.write_calls: list[list[str]] = []
        self.read_calls: list[list[str]] = []

    def __call__(self, cmd, capture_output, text, timeout):
        if "-json" in cmd:
            self.read_calls.append(list(cmd))
            payload = [{}]
            if self.existing_exif:
                payload = [{"DateTimeOriginal": self.existing_exif}]
            return SimpleNamespace(
                returncode=0, stdout=json.dumps(payload), stderr=""
            )
        self.write_calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture
def fake_exiftool(monkeypatch):
    """Active un faux exiftool ; retourne la fabrique de mocks."""
    monkeypatch.setattr(core, "find_exiftool", lambda: "exiftool")
    holder = {}

    def install(existing_exif=None):
        fake = FakeExiftool(existing_exif)
        monkeypatch.setattr(core.subprocess, "run", fake)
        holder["fake"] = fake
        return fake

    return install


def make_src(tmp_path, name="p.jpg", content=b"IMG", ts="1441985580",
             lat=None, lon=None):
    src = tmp_path / "src"
    write_media(src, name, content)
    write_takeout_json(src / f"{name}.json", name, ts=ts, lat=lat, lon=lon)
    return src


# ---------------------------------------------------------------------------
# write_exif
# ---------------------------------------------------------------------------


def test_gps_zero_coordinates_ignored(tmp_path, fake_exiftool):
    fake = fake_exiftool(existing_exif=None)
    src = make_src(tmp_path, lat=0.0, lon=0.0)
    out = tmp_path / "out"

    results = core.process_takeout(src, out, write_exif=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    assert r.action == "copied"
    assert r.exif_status == "written"
    assert len(fake.write_calls) == 1
    cmd = fake.write_calls[0]
    assert "-overwrite_original" in cmd
    assert any(a.startswith("-DateTimeOriginal=2015:09:11 17:33:00") for a in cmd)
    assert not any(a.startswith("-GPSLatitude") for a in cmd)
    assert not any(a.startswith("-GPSLongitude") for a in cmd)


def test_existing_exif_date_is_kept(tmp_path, fake_exiftool):
    fake = fake_exiftool(existing_exif="2020:01:02 03:04:05")
    src = make_src(tmp_path)
    out = tmp_path / "out"

    results = core.process_takeout(src, out, write_exif=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    assert r.exif_status == "kept_existing_exif"
    # aucun appel d'écriture : la date existante est conservée
    assert fake.write_calls == []


def test_photo_taken_time_written_when_exif_absent(tmp_path, fake_exiftool):
    fake = fake_exiftool(existing_exif=None)
    src = make_src(tmp_path, ts="1441985580")
    out = tmp_path / "out"

    results = core.process_takeout(src, out, write_exif=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    assert r.exif_status == "written"
    cmd = fake.write_calls[0]
    assert "-DateTimeOriginal=2015:09:11 17:33:00" in cmd
    assert "-CreateDate=2015:09:11 17:33:00" in cmd
    assert "-ModifyDate=2015:09:11 17:33:00" in cmd
    assert cmd[-1].endswith("p.jpg")


def test_gps_written_when_coordinates_present(tmp_path, fake_exiftool):
    fake = fake_exiftool(existing_exif="2020:01:02 03:04:05")
    src = make_src(tmp_path, lat=48.8566, lon=2.3522)
    out = tmp_path / "out"

    results = core.process_takeout(src, out, write_exif=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    # date existante conservée, mais GPS ajouté
    assert r.exif_status == "written"
    assert "date EXIF existante conservée" in r.exif_detail
    cmd = fake.write_calls[0]
    assert "-GPSLatitude=48.8566" in cmd
    assert "-GPSLatitudeRef=N" in cmd
    assert "-GPSLongitude=2.3522" in cmd
    assert "-GPSLongitudeRef=E" in cmd
    # pas de réécriture de date
    assert not any(a.startswith("-DateTimeOriginal") for a in cmd)


def test_gps_southern_western_refs(tmp_path, fake_exiftool):
    fake = fake_exiftool(existing_exif=None)
    src = make_src(tmp_path, lat=-22.9, lon=-43.2)
    out = tmp_path / "out"
    core.process_takeout(src, out, write_exif=True, timezone_name="Europe/Paris")
    cmd = fake.write_calls[0]
    assert "-GPSLatitudeRef=S" in cmd
    assert "-GPSLongitudeRef=W" in cmd


def test_exiftool_failure_does_not_block(tmp_path, fake_exiftool, monkeypatch):
    fake = fake_exiftool(existing_exif=None)

    def failing_run(cmd, capture_output, text, timeout):
        if "-json" in cmd:
            return fake(cmd, capture_output, text, timeout)
        fake.write_calls.append(list(cmd))
        return SimpleNamespace(returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr(core.subprocess, "run", failing_run)
    src = make_src(tmp_path)
    out = tmp_path / "out"

    results = core.process_takeout(src, out, write_exif=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    assert r.action == "copied"          # la copie reste intacte
    assert r.exif_status == "error"
    assert "boom" in r.exif_detail
    assert r.destination.exists()


def test_write_exif_requires_exiftool(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "find_exiftool", lambda: None)
    src = make_src(tmp_path)
    with pytest.raises(ValueError, match="exiftool"):
        core.process_takeout(src, tmp_path / "out", write_exif=True)


# ---------------------------------------------------------------------------
# dry-run
# ---------------------------------------------------------------------------


def test_dry_run_write_exif_simulates_without_writing(tmp_path, fake_exiftool):
    fake = fake_exiftool(existing_exif=None)
    src = make_src(tmp_path)
    out = tmp_path / "out"

    results = core.process_takeout(src, out, write_exif=True, dry_run=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    assert r.action == "dry_run"
    assert r.exif_status == "would_write"
    assert "dates" in r.exif_detail
    # aucune écriture exiftool, aucun fichier créé
    assert fake.write_calls == []
    assert not out.exists()


def test_dry_run_write_exif_kept_existing(tmp_path, fake_exiftool):
    fake_exiftool(existing_exif="2020:01:02 03:04:05")
    src = make_src(tmp_path)
    results = core.process_takeout(src, tmp_path / "out", write_exif=True,
                                   dry_run=True, timezone_name="Europe/Paris")
    assert results[0].exif_status == "kept_existing_exif"


def test_dry_run_write_exif_no_exiftool(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "find_exiftool", lambda: None)
    src = make_src(tmp_path)
    # pas de ValueError en dry-run : on simule avec skipped_no_exiftool
    results = core.process_takeout(src, tmp_path / "out", write_exif=True,
                                   dry_run=True)
    assert results[0].exif_status == "skipped_no_exiftool"


# ---------------------------------------------------------------------------
# align_mtime
# ---------------------------------------------------------------------------


def test_align_mtime_sets_destination_timestamp(tmp_path):
    src = make_src(tmp_path, ts="1441985580")
    out = tmp_path / "out"
    results = core.process_takeout(src, out, align_mtime=True,
                                   timezone_name="Europe/Paris")
    r = results[0]
    dest = r.destination
    assert dest.exists()
    expected = datetime(2015, 9, 11, 17, 33, 0, tzinfo=PARIS).timestamp()
    assert abs(os.path.getmtime(dest) - expected) < 2
    assert "mtime" in r.exif_detail


def test_align_mtime_dry_run_no_change(tmp_path):
    src = make_src(tmp_path)
    results = core.process_takeout(src, tmp_path / "out", align_mtime=True,
                                   dry_run=True)
    assert results[0].action == "dry_run"
    assert "mtime serait aligné" in results[0].exif_detail


def test_report_csv_has_exif_columns(tmp_path, fake_exiftool):
    fake_exiftool(existing_exif=None)
    src = make_src(tmp_path)
    report = tmp_path / "rapport.csv"
    core.process_takeout(src, tmp_path / "out", write_exif=True,
                         report_path=report, timezone_name="Europe/Paris")
    import csv
    rows = list(csv.DictReader(report.open(encoding="utf-8-sig")))
    assert rows[0]["exif_status"] == "written"
    assert "dates" in rows[0]["exif_detail"]
