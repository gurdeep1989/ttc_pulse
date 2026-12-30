"""Daily timetable (static GTFS) capture — the pure logic.

The Mobility Database mirror keeps only the *latest* TTC timetable. Once a new
one replaces it, the old one is gone, and we could no longer work out lateness
for the days it covered. So once a day we:

1. ask the mirror for the file's fingerprint (md5) without downloading it;
2. stop if it matches the fingerprint we saw last time (the "marker");
3. otherwise download it, read its version name and dates,
4. upload it under its version name — unless that version is already saved —
5. and remember the new fingerprint.

Everything that touches the network or S3 is passed in as a function, so the
tests can run this with fakes. The real wiring is in ``timetable_handler.py``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SOURCE = "mobilitydb-mdb-2253"  # same label as the two versions uploaded by hand on 2026-12-19


class BadTimetable(Exception):
    """The downloaded file is not a usable GTFS zip (half-downloaded, an HTML error page, ...)."""


@dataclass(frozen=True)
class TimetableInfo:
    feed_version: str
    service_start: str  # YYYYMMDD, earliest calendar start_date
    service_end: str  # YYYYMMDD, latest calendar end_date
    sha256: str


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rows(z: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    with z.open(name) as f:
        return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")))


def read_timetable(path: Path) -> TimetableInfo:
    """Read version name and service dates from a GTFS zip on disk."""
    sha = _sha256(path)
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            missing = {"calendar.txt", "trips.txt"} - names
            if missing:
                raise BadTimetable(f"zip has no {', '.join(sorted(missing))}")
            calendar = _rows(z, "calendar.txt")
            info = _rows(z, "feed_info.txt") if "feed_info.txt" in names else []
    except zipfile.BadZipFile as e:
        raise BadTimetable(f"not a zip file: {e}") from e

    starts = [r["start_date"].strip() for r in calendar if r.get("start_date", "").strip()]
    ends = [r["end_date"].strip() for r in calendar if r.get("end_date", "").strip()]
    if not starts or not ends:
        raise BadTimetable("calendar.txt has no service dates")

    version = (info[0].get("feed_version") or "").strip() if info else ""
    if not version:
        version = "sha256-" + sha[:12]
    return TimetableInfo(version, min(starts), max(ends), sha)


def timetable_key(feed_version: str) -> str:
    return f"ttc/gtfs/feed_version={feed_version}/gtfs.zip"


def md5_from_headers(headers: Mapping[str, str]) -> str | None:
    """Pull the md5 out of Google Cloud Storage's ``x-goog-hash`` header.

    The header looks like ``crc32c=puDGGQ==, md5=Y7FA1MZWaTnEd0XIizJlQA==``.
    """
    for name, value in headers.items():
        if name.lower() != "x-goog-hash":
            continue
        for part in value.split(","):
            kind, _, digest = part.strip().partition("=")
            if kind == "md5" and digest:
                return digest
    return None


def capture(
    *,
    head: Callable[[], Mapping[str, str]],
    download: Callable[[], Path],
    exists: Callable[[str], bool],
    put_file: Callable[[Path, str, dict[str, str]], None],
    read_marker: Callable[[], dict | None],
    write_marker: Callable[[dict], None],
    now: Callable[[], datetime],
) -> str:
    """Run one daily check. Returns ``unchanged``, ``stored:<v>`` or ``known:<v>``."""
    md5 = md5_from_headers(head())
    marker = read_marker()
    if md5 is not None and marker is not None and marker.get("md5") == md5:
        return "unchanged"

    path = download()
    info = read_timetable(path)  # raises BadTimetable -> nothing uploaded, marker untouched
    key = timetable_key(info.feed_version)
    at = now().astimezone(timezone.utc)

    if exists(key):
        result = f"known:{info.feed_version}"  # same timetable re-published: never overwrite
    else:
        put_file(
            path,
            key,
            {
                "feed-version": info.feed_version,
                "service-start": info.service_start,
                "service-end": info.service_end,
                "downloaded": at.strftime("%Y-%m-%d"),
                "source": SOURCE,
                "sha256": info.sha256,
            },
        )
        result = f"stored:{info.feed_version}"

    write_marker({"md5": md5, "feed_version": info.feed_version, "checked_at": at.strftime("%Y-%m-%dT%H:%M:%SZ")})
    return result
