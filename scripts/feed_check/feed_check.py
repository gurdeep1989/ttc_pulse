"""Week-1 feed check for TTC Pulse (design spec §16).

What it does, in plain terms:
  1. Downloads the three TTC live feeds (vehicles, trips, alerts) once.
  2. Saves the raw bytes as test fixtures for the future ttc_schemas library.
  3. Prints basic facts about the live feed (vehicle count, data age, crowding).
  4. Downloads the static schedule (GTFS zip) — V6. Default source is the
     Mobility Database mirror; see load_gtfs() for why.
  5. Checks what share of live trip IDs exist in that schedule — this tests V1
     (target: at least 95%).

Usage:
  python feed_check.py                      # normal run
  python feed_check.py --gtfs-zip path.zip  # use a schedule zip you already have
  python feed_check.py --no-save            # don't write fixture files
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import statistics
import sys
import time
import urllib.request
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from google.transit import gtfs_realtime_pb2
from ttc_collector.feeds import FEEDS, USER_AGENT  # one source for URLs and User-Agent (spec §2.1)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "libs" / "ttc_schemas" / "tests" / "fixtures" / "feed_samples"
CACHE_DIR = Path(__file__).resolve().parent / ".cache"

# City of Toronto open data portal (CKAN). The TTC schedule dataset lives here.
CKAN_PACKAGE_URL = (
    "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action/package_show"
    "?id=ttc-routes-and-schedules"
)
# Fallback mirror (Mobility Database feed mdb-2253).
MOBILITY_DB_URL = "https://files.mobilitydatabase.org/mdb-2253/latest.zip"

TORONTO = ZoneInfo("America/Toronto")
MATCH_TARGET = 0.95  # V1 threshold


# ---------------------------------------------------------------- helpers

def http_get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_with_retry(url: str, attempts: int = 3) -> bytes:
    for i in range(attempts):
        try:
            return http_get(url)
        except Exception as exc:  # noqa: BLE001 — report and retry any network error
            if i == attempts - 1:
                raise
            wait = 2 ** i
            print(f"  ! {url} failed ({exc}); retrying in {wait}s")
            time.sleep(wait)
    raise AssertionError("unreachable")


def parse_feed(raw: bytes) -> gtfs_realtime_pb2.FeedMessage:
    msg = gtfs_realtime_pb2.FeedMessage()
    msg.ParseFromString(raw)
    return msg


def pct(n: int, d: int) -> str:
    return f"{(100 * n / d):.1f}%" if d else "n/a"


# ---------------------------------------------------------------- live feed

def check_live_feeds(save: bool) -> dict[str, gtfs_realtime_pb2.FeedMessage]:
    print("\n== 1. Live feeds (GTFS-Realtime) ==")
    now = datetime.now(timezone.utc)
    raws: dict[str, bytes] = {}
    for name, url in FEEDS.items():
        raws[name] = fetch_with_retry(url)
        print(f"  {name:<9} {len(raws[name]) / 1024:8.1f} KB")

    if save:
        out = FIXTURE_DIR / now.strftime("%Y-%m-%dT%H%MZ")
        out.mkdir(parents=True, exist_ok=True)
        for name, raw in raws.items():
            (out / f"{name}.pb").write_bytes(raw)
        (out / "manifest.json").write_text(json.dumps({
            "fetched_at": now.isoformat(),
            "sizes_bytes": {k: len(v) for k, v in raws.items()},
        }, indent=2))
        print(f"  saved fixtures -> {out.relative_to(REPO_ROOT)}")

    feeds = {name: parse_feed(raw) for name, raw in raws.items()}

    v = feeds["vehicles"]
    now_s = time.time()
    vehicles = [e.vehicle for e in v.entity if e.HasField("vehicle")]
    with_trip = [x for x in vehicles if x.trip.trip_id]
    routes = {x.trip.route_id for x in with_trip if x.trip.route_id}
    ages = sorted(now_s - x.timestamp for x in vehicles if x.timestamp)
    occupancy = Counter(
        gtfs_realtime_pb2.VehiclePosition.OccupancyStatus.Name(x.occupancy_status)
        for x in vehicles if x.HasField("occupancy_status")
    )

    print(f"\n  feed header age : {now_s - v.header.timestamp:.0f} s")
    print(f"  vehicles        : {len(vehicles)}  (assigned to a trip: {len(with_trip)})")
    print(f"  routes in svc   : {len(routes)}")
    if ages:
        p90 = ages[int(0.9 * (len(ages) - 1))]
        print(f"  position age    : median {statistics.median(ages):.0f} s, p90 {p90:.0f} s")
    print(f"  occupancy       : {dict(occupancy) or 'not present'}")

    t = feeds["trips"]
    tu = [e.trip_update for e in t.entity if e.HasField("trip_update")]
    stop_preds = sum(len(x.stop_time_update) for x in tu)
    print(f"  trip updates    : {len(tu)} trips, {stop_preds} stop predictions")
    print(f"  alerts          : {sum(1 for e in feeds['alerts'].entity if e.HasField('alert'))}")
    return feeds


# ---------------------------------------------------------------- static schedule (V6)

def find_ckan_zip_url() -> str:
    meta = json.loads(http_get(CKAN_PACKAGE_URL))
    resources = meta["result"]["resources"]
    zips = [r for r in resources if str(r.get("url", "")).lower().endswith(".zip")
            or str(r.get("format", "")).lower() == "zip"]
    if not zips:
        raise RuntimeError("no zip resource in CKAN package")
    # Prefer the surface (bus + streetcar) GTFS file named in the spec.
    zips.sort(key=lambda r: "surface" not in (r.get("name", "") + r.get("url", "")).lower())
    print(f"  CKAN resource   : {zips[0].get('name')} ({zips[0]['url']})")
    return zips[0]["url"]


def load_gtfs(local_zip: Path | None, source: str) -> tuple[zipfile.ZipFile, str]:
    """Load the static schedule.

    Finding (2026-11-25): the City CKAN dataset only has the *full* TTC schedule
    (opendata_ttc_schedules.zip), whose trip_ids do NOT match the bustime realtime
    feed (~0.1% match). The Mobility Database mirror mdb-2253 (SurfaceGTFS) matches
    ~98%, so it is the default. `--source ckan` re-runs the comparison.
    """
    print(f"\n== 2. Static schedule (source: {source}) ==")
    if local_zip:
        print(f"  using local file {local_zip}")
        return zipfile.ZipFile(local_zip), "local file"

    CACHE_DIR.mkdir(exist_ok=True)
    cached = CACHE_DIR / f"gtfs-{source}-{datetime.now(TORONTO):%Y-%m-%d}.zip"
    if cached.exists():
        print(f"  using today's cached copy {cached.name}")
        return zipfile.ZipFile(cached), source

    url = find_ckan_zip_url() if source == "ckan" else MOBILITY_DB_URL
    data = http_get(url, timeout=300)
    cached.write_bytes(data)
    print(f"  size            : {len(data) / 1e6:.1f} MB")
    return zipfile.ZipFile(io.BytesIO(data)), source


def read_csv(zf: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    if name not in zf.namelist():
        return []
    with zf.open(name) as f:
        return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")))


def active_service_ids(zf: zipfile.ZipFile, day: datetime) -> set[str]:
    """Service IDs running on a given date (calendar.txt + calendar_dates.txt exceptions)."""
    ymd = day.strftime("%Y%m%d")
    weekday = day.strftime("%A").lower()
    active = {
        r["service_id"] for r in read_csv(zf, "calendar.txt")
        if r["start_date"] <= ymd <= r["end_date"] and r.get(weekday) == "1"
    }
    for r in read_csv(zf, "calendar_dates.txt"):
        if r["date"] == ymd:
            (active.add if r["exception_type"] == "1" else active.discard)(r["service_id"])
    return active


# ---------------------------------------------------------------- matching (V1)

def check_match(feeds, zf: zipfile.ZipFile) -> bool:
    print("\n== 3. Trip ID match (V1: >= 95% of in-service trip_ids in schedule) ==")
    trips = read_csv(zf, "trips.txt")
    service_of = {r["trip_id"]: r["service_id"] for r in trips}
    cal = read_csv(zf, "calendar.txt")
    today = datetime.now(TORONTO)
    if cal:
        first_day = min(r["start_date"] for r in cal)
        print(f"  schedule period : {first_day} → "
              f"{max(r['end_date'] for r in cal)}  ({len(trips)} trips)")
        # Changeover days: the mirror can publish the next timetable before it takes effect.
        # Comparing today's buses against it would be a false FAIL, so say so instead.
        if first_day > today.strftime("%Y%m%d"):
            print(f"\n  V1 SKIPPED — downloaded timetable starts {first_day}; "
                  "the live feed still runs the previous one")
            return True

    # A trip running at 1 a.m. can belong to *yesterday's* service day (times like 25:30:00).
    running = active_service_ids(zf, today) | active_service_ids(zf, today - timedelta(days=1))

    def report(label: str, ids: set[str]) -> float:
        in_sched = {i for i in ids if i in service_of}
        active = {i for i in in_sched if service_of[i] in running}
        rate = len(in_sched) / len(ids) if ids else 0.0
        print(f"  {label:<14}: {len(ids)} unique trip_ids · in schedule {pct(len(in_sched), len(ids))}"
              f" · active today {pct(len(active), len(ids))}")
        missing = sorted(ids - in_sched)[:5]
        if missing:
            print(f"    examples not found: {missing}")
        return rate

    veh_ids = {e.vehicle.trip.trip_id for e in feeds["vehicles"].entity
               if e.HasField("vehicle") and e.vehicle.trip.trip_id}
    tu_ids = {e.trip_update.trip.trip_id for e in feeds["trips"].entity
              if e.HasField("trip_update") and e.trip_update.trip.trip_id}
    rate = report("vehicles", veh_ids)
    report("trip updates", tu_ids)

    ok = rate >= MATCH_TARGET
    verdict = "PASS" if ok else "FAIL — use fallback: match on route + direction + nearest start time"
    print(f"\n  V1 {verdict}  (vehicle match {rate:.1%}, target {MATCH_TARGET:.0%})")
    return ok


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gtfs-zip", type=Path, help="use this GTFS zip instead of downloading")
    ap.add_argument("--no-save", action="store_true", help="don't save raw feed fixtures")
    ap.add_argument("--source", choices=["mobilitydb", "ckan"], default="mobilitydb",
                    help="where to download the schedule from (default: mobilitydb)")
    args = ap.parse_args()

    feeds = check_live_feeds(save=not args.no_save)
    zf, source = load_gtfs(args.gtfs_zip, args.source)
    ok = check_match(feeds, zf)
    print(f"\nDone. Schedule source: {source}. Record these results in docs/ (spec §16).")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
