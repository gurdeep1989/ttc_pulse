import hashlib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ttc_collector.timetable import (
    BadTimetable,
    TimetableInfo,
    capture,
    md5_from_headers,
    read_timetable,
    timetable_key,
)

NOW = datetime(2027, 1, 3, 9, 15, 4, tzinfo=timezone.utc)

CALENDAR = (
    "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
    "1,1,1,1,1,1,0,0,20270104,20270214\n"
    "2,0,0,0,0,0,1,1,20270103,20270207\n"
)


def make_gtfs(path: Path, *, feed_version: str | None = "S1000547", calendar: str = CALENDAR) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("trips.txt", "route_id,service_id,trip_id\n1,1,t1\n")
        z.writestr("calendar.txt", calendar)
        if feed_version is not None:
            z.writestr(
                "feed_info.txt",
                "feed_publisher_name,feed_publisher_url,feed_lang,feed_version\n"
                f"TTC,https://ttc.ca,en,{feed_version}\n",
            )
    return path


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- read_timetable / timetable_key / md5_from_headers -------------------------


def test_reads_version_and_dates(tmp_path):
    z = make_gtfs(tmp_path / "gtfs.zip")

    assert read_timetable(z) == TimetableInfo("S1000547", "20270103", "20270214", sha256_of(z))


def test_version_falls_back_to_sha256(tmp_path):
    z = make_gtfs(tmp_path / "gtfs.zip", feed_version=None)

    assert read_timetable(z).feed_version == "sha256-" + sha256_of(z)[:12]


def test_blank_feed_version_falls_back_to_sha256(tmp_path):
    z = make_gtfs(tmp_path / "gtfs.zip", feed_version="  ")

    assert read_timetable(z).feed_version == "sha256-" + sha256_of(z)[:12]


def test_not_a_zip_raises(tmp_path):
    f = tmp_path / "gtfs.zip"
    f.write_bytes(b"<html>503 Service Unavailable</html>")

    with pytest.raises(BadTimetable):
        read_timetable(f)


def test_zip_without_calendar_raises(tmp_path):
    f = tmp_path / "gtfs.zip"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("trips.txt", "trip_id\n")

    with pytest.raises(BadTimetable):
        read_timetable(f)


def test_key_format():
    assert timetable_key("S1000547") == "ttc/gtfs/feed_version=S1000547/gtfs.zip"


def test_md5_from_headers():
    assert md5_from_headers({"x-goog-hash": "crc32c=puDGGQ==, md5=Y7FA1MZWaTnEd0XIizJlQA=="}) == "Y7FA1MZWaTnEd0XIizJlQA=="
    assert md5_from_headers({"X-Goog-Hash": "md5=Y7FA1MZWaTnEd0XIizJlQA=="}) == "Y7FA1MZWaTnEd0XIizJlQA=="
    assert md5_from_headers({"x-goog-hash": "crc32c=puDGGQ=="}) is None
    assert md5_from_headers({}) is None


# --- capture --------------------------------------------------------------------


class World:
    """Fake S3 + mirror. Records every side effect so tests can check them."""

    def __init__(self, zip_path: Path, *, md5="NEWMD5==", marker=None, existing=()):
        self.zip_path = zip_path
        self.md5 = md5
        self.marker = marker
        self.existing = set(existing)
        self.downloads = 0
        self.puts = []
        self.markers_written = []

    def run(self):
        return capture(
            head=lambda: {"x-goog-hash": f"crc32c=AAAA==, md5={self.md5}"},
            download=self.download,
            exists=lambda key: key in self.existing,
            put_file=lambda path, key, metadata: self.puts.append((path, key, metadata)),
            read_marker=lambda: self.marker,
            write_marker=self.markers_written.append,
            now=lambda: NOW,
        )

    def download(self):
        self.downloads += 1
        return self.zip_path


def test_unchanged_md5_skips_download(tmp_path):
    w = World(make_gtfs(tmp_path / "gtfs.zip"), md5="SAME==", marker={"md5": "SAME==", "feed_version": "S1000546"})

    assert w.run() == "unchanged"
    assert w.downloads == 0
    assert w.puts == []
    assert w.markers_written == []


def test_new_version_is_stored_and_marker_updated(tmp_path):
    z = make_gtfs(tmp_path / "gtfs.zip")
    w = World(z, marker={"md5": "OLD==", "feed_version": "S1000546"}, existing={timetable_key("S1000546")})

    assert w.run() == "stored:S1000547"
    assert w.puts == [
        (
            z,
            "ttc/gtfs/feed_version=S1000547/gtfs.zip",
            {
                "feed-version": "S1000547",
                "service-start": "20270103",
                "service-end": "20270214",
                "downloaded": "2027-01-03",
                "source": "mobilitydb-mdb-2253",
                "sha256": sha256_of(z),
            },
        )
    ]
    assert w.markers_written == [{"md5": "NEWMD5==", "feed_version": "S1000547", "checked_at": "2027-01-03T09:15:04Z"}]


def test_first_run_with_no_marker_downloads(tmp_path):
    w = World(make_gtfs(tmp_path / "gtfs.zip"), marker=None)

    assert w.run() == "stored:S1000547"
    assert w.downloads == 1


def test_same_version_new_md5_does_not_upload(tmp_path):
    w = World(
        make_gtfs(tmp_path / "gtfs.zip"),
        marker={"md5": "OLD==", "feed_version": "S1000547"},
        existing={timetable_key("S1000547")},
    )

    assert w.run() == "known:S1000547"
    assert w.puts == []
    assert w.markers_written == [{"md5": "NEWMD5==", "feed_version": "S1000547", "checked_at": "2027-01-03T09:15:04Z"}]


def test_missing_md5_header_always_downloads(tmp_path):
    w = World(make_gtfs(tmp_path / "gtfs.zip"), marker={"md5": None, "feed_version": "S1000547"})
    w.md5 = None

    def run():
        return capture(
            head=lambda: {},
            download=w.download,
            exists=lambda key: True,
            put_file=lambda *a: w.puts.append(a),
            read_marker=lambda: w.marker,
            write_marker=w.markers_written.append,
            now=lambda: NOW,
        )

    assert run() == "known:S1000547"
    assert w.downloads == 1


def test_bad_zip_uploads_nothing(tmp_path):
    f = tmp_path / "gtfs.zip"
    f.write_bytes(b"<html>maintenance</html>")
    w = World(f, marker={"md5": "OLD==", "feed_version": "S1000546"})

    with pytest.raises(BadTimetable):
        w.run()
    assert w.puts == []
    assert w.markers_written == []


# --- timetable_handler (real wiring, no AWS) -------------------------------------

from ttc_collector import timetable_handler  # noqa: E402


def test_handler_wires_capture(monkeypatch, tmp_path):
    monkeypatch.setenv("SNAPSHOT_BUCKET", "bucket")
    monkeypatch.delenv("TIMETABLE_URL", raising=False)
    downloads = []
    fake_zip = make_gtfs(tmp_path / "gtfs.zip")
    monkeypatch.setattr(timetable_handler, "_download", lambda url, dest: downloads.append((url, dest)) or fake_zip)

    def fake_capture(**kw):
        assert set(kw) == {"head", "download", "exists", "put_file", "read_marker", "write_marker", "now"}
        kw["download"]()
        return "unchanged"

    monkeypatch.setattr(timetable_handler, "capture", fake_capture)

    assert timetable_handler.handler({}, None) == {"result": "unchanged"}
    assert downloads == [("https://files.mobilitydatabase.org/mdb-2253/latest.zip", Path("/tmp/gtfs.zip"))]


def test_download_streams_to_disk(tmp_path):
    src = tmp_path / "src.zip"
    src.write_bytes(b"x" * (3 * 1024 * 1024 + 5))  # bigger than one 1 MB chunk
    dest = tmp_path / "out" / "gtfs.zip"

    assert timetable_handler._download(src.as_uri(), dest) == dest
    assert dest.read_bytes() == src.read_bytes()
