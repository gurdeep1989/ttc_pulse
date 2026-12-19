import io
import json
import tarfile
import threading
from datetime import datetime, timedelta, timezone

import pytest

from ttc_collector import handler as handler_module
from ttc_collector.collect import AllFetchesFailed, run_collection
from ttc_collector.feeds import FEEDS

SCHEDULED = datetime(2026, 12, 9, 14, 5, 0, tzinfo=timezone.utc)
VEHICLES, TRIPS, ALERTS = FEEDS["vehicles"], FEEDS["trips"], FEEDS["alerts"]


class Clock:
    """Fake clock: sleep() advances time instantly and is recorded."""

    def __init__(self, start):
        self.t, self.sleeps, self._lock = start, [], threading.Lock()

    def now(self):
        with self._lock:
            return self.t

    def sleep(self, seconds):
        with self._lock:
            self.sleeps.append(seconds)
            self.t += timedelta(seconds=seconds)


class Feeds:
    """Fake TTC: answers per URL; records every request with the clock time it arrived."""

    def __init__(self, clock, answers):
        self.clock, self.answers, self.requests = clock, answers, []

    def __call__(self, url, headers, timeout):
        self.requests.append((url, self.clock.now()))
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Uploads:
    def __init__(self):
        self.calls = []

    def __call__(self, key, body):
        self.calls.append((key, body))

    def members(self):
        (_, body), = self.calls
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as tar:
            return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}


def all_ok(vehicles_bytes, trips_bytes, alerts_bytes):
    return {VEHICLES: (200, vehicles_bytes), TRIPS: (200, trips_bytes), ALERTS: (200, alerts_bytes)}


def collect(clock, feeds, uploads, *, remaining=50.0, second_fetch=True):
    return run_collection(
        scheduled=SCHEDULED, get=feeds, sleep=clock.sleep, put=uploads, now=clock.now,
        remaining_s=lambda: remaining, second_fetch=second_fetch,
    )


def test_happy_path_one_put_with_four_payloads(vehicles_bytes, trips_bytes, alerts_bytes):
    clock, uploads = Clock(SCHEDULED + timedelta(seconds=1)), Uploads()

    key = collect(clock, Feeds(clock, all_ok(vehicles_bytes, trips_bytes, alerts_bytes)), uploads)

    assert key == "ttc/snapshots/dt=2026-12-09/hh=14/2026-12-09T14:05Z.tar.gz"
    assert len(uploads.calls) == 1
    assert set(uploads.members()) == {"vehicles.pb", "trips.pb", "alerts.pb", "vehicles_30s.pb", "manifest.json"}


def test_second_vehicle_fetch_is_30s_after_the_first(vehicles_bytes, trips_bytes, alerts_bytes):
    # Scheduler starts each run at some second within the minute (seen live: :22), so the
    # second reading is timed from the first one, not from the clock's :30.
    clock, uploads = Clock(SCHEDULED + timedelta(seconds=22)), Uploads()
    feeds = Feeds(clock, all_ok(vehicles_bytes, trips_bytes, alerts_bytes))

    collect(clock, feeds, uploads)

    assert clock.sleeps == [30.0]
    vehicle_times = [at for url, at in feeds.requests if url == VEHICLES]
    assert vehicle_times == [SCHEDULED + timedelta(seconds=22), SCHEDULED + timedelta(seconds=52)]


def test_second_fetch_disabled_by_flag(vehicles_bytes, trips_bytes, alerts_bytes):
    clock, uploads = Clock(SCHEDULED + timedelta(seconds=1)), Uploads()
    feeds = Feeds(clock, all_ok(vehicles_bytes, trips_bytes, alerts_bytes))

    collect(clock, feeds, uploads, second_fetch=False)

    assert [url for url, _ in feeds.requests].count(VEHICLES) == 1
    assert clock.sleeps == []
    manifest = json.loads(uploads.members()["manifest.json"])
    assert "second vehicles fetch disabled" in manifest["notes"]


def test_second_fetch_skipped_when_time_is_short(vehicles_bytes, trips_bytes, alerts_bytes):
    clock, uploads = Clock(SCHEDULED + timedelta(seconds=1)), Uploads()
    feeds = Feeds(clock, all_ok(vehicles_bytes, trips_bytes, alerts_bytes))

    collect(clock, feeds, uploads, remaining=15.0)

    assert [url for url, _ in feeds.requests].count(VEHICLES) == 1
    manifest = json.loads(uploads.members()["manifest.json"])
    assert "second vehicles fetch skipped: low remaining time" in manifest["notes"]


def test_slow_feed_still_writes_before_deadline():
    clock, uploads = Clock(SCHEDULED + timedelta(seconds=1)), Uploads()
    feeds = Feeds(clock, {url: TimeoutError("timed out") for url in (VEHICLES, TRIPS, ALERTS)})

    with pytest.raises(AllFetchesFailed):
        collect(clock, feeds, uploads)

    assert len(uploads.calls) == 1  # the bundle is written before the error is raised
    manifest = json.loads(uploads.members()["manifest.json"])
    assert [f["name"] for f in manifest["fetches"]] == ["vehicles", "trips", "alerts", "vehicles_30s"]
    assert all(f["error"] and f["attempts"] == 3 for f in manifest["fetches"])


def test_partial_failure_writes_and_does_not_raise(vehicles_bytes, trips_bytes):
    clock, uploads = Clock(SCHEDULED + timedelta(seconds=1)), Uploads()
    feeds = Feeds(clock, {VEHICLES: (200, vehicles_bytes), TRIPS: (200, trips_bytes), ALERTS: (503, b"down")})

    collect(clock, feeds, uploads)

    assert len(uploads.calls) == 1
    assert "alerts.pb" not in uploads.members()


def test_key_comes_from_scheduled_time_not_clock(vehicles_bytes, trips_bytes, alerts_bytes):
    clock, uploads = Clock(SCHEDULED + timedelta(minutes=1, seconds=10)), Uploads()

    key = collect(clock, Feeds(clock, all_ok(vehicles_bytes, trips_bytes, alerts_bytes)), uploads)

    assert key.endswith("2026-12-09T14:05Z.tar.gz")


def test_handler_parses_scheduler_time(monkeypatch):
    seen = {}

    def fake_run_collection(**kwargs):
        seen.update(kwargs)
        return "ttc/snapshots/x.tar.gz"

    class Context:
        def get_remaining_time_in_millis(self):
            return 54_000

    monkeypatch.setattr(handler_module, "run_collection", fake_run_collection)
    monkeypatch.setenv("SNAPSHOT_BUCKET", "ttc-pulse-snapshots-123456789012")
    monkeypatch.setenv("SECOND_VEHICLE_FETCH", "false")

    result = handler_module.handler({"scheduled_time": "2026-12-09T14:05:00Z"}, Context())

    assert seen["scheduled"] == SCHEDULED
    assert seen["second_fetch"] is False
    assert seen["remaining_s"]() == 54.0
    assert result == {"key": "ttc/snapshots/x.tar.gz"}


def test_handler_falls_back_to_current_minute_if_time_is_unreadable(monkeypatch):
    # Seen live 2026-12-19: Scheduler passed the placeholder through unreplaced.
    # Collecting with the current minute beats crashing every minute and losing data.
    seen = {}

    def fake_run_collection(**kwargs):
        seen.update(kwargs)
        return "k"

    class Context:
        def get_remaining_time_in_millis(self):
            return 54_000

    monkeypatch.setattr(handler_module, "run_collection", fake_run_collection)
    monkeypatch.setenv("SNAPSHOT_BUCKET", "b")
    before = datetime.now(timezone.utc).replace(second=0, microsecond=0)

    handler_module.handler({"scheduled_time": "<aws.scheduler.scheduled-time>"}, Context())

    after = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    assert before <= seen["scheduled"] <= after
    assert seen["scheduled"].second == 0
