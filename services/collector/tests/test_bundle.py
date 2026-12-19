import hashlib
import io
import json
import tarfile
from datetime import datetime, timezone

import pytest

from ttc_collector.bundle import build_manifest, make_bundle, snapshot_key
from ttc_collector.feeds import USER_AGENT, FetchResult

MINUTE = datetime(2026, 12, 9, 14, 5, 0, tzinfo=timezone.utc)


def ok_result(name, body, at=MINUTE):
    return FetchResult(name, f"https://bustime.ttc.ca/gtfsrt/{name}", at, 200, body, None, 1)


def failed_result(name):
    return FetchResult(name, f"https://bustime.ttc.ca/gtfsrt/{name}", MINUTE, 503, None, "HTTP 503", 3)


def test_snapshot_key_format():
    assert snapshot_key(MINUTE) == "ttc/snapshots/dt=2026-12-09/hh=14/2026-12-09T14:05Z.tar.gz"


def test_snapshot_key_drops_seconds():
    assert snapshot_key(datetime(2026, 12, 9, 14, 5, 42, tzinfo=timezone.utc)).endswith("2026-12-09T14:05Z.tar.gz")


def test_snapshot_key_rejects_naive_datetime():
    with pytest.raises(ValueError):
        snapshot_key(datetime(2026, 12, 9, 14, 5))


def test_manifest_records_each_fetch(vehicles_bytes):
    manifest = build_manifest(MINUTE, [ok_result("vehicles", vehicles_bytes), failed_result("alerts")], ["a note"])

    assert manifest["schema_version"] == 1
    assert manifest["snapshot_minute"] == "2026-12-09T14:05:00Z"
    assert manifest["user_agent"] == USER_AGENT
    assert manifest["notes"] == ["a note"]
    ok, bad = manifest["fetches"]
    assert ok == {
        "name": "vehicles",
        "url": "https://bustime.ttc.ca/gtfsrt/vehicles",
        "fetched_at": "2026-12-09T14:05:00.000Z",  # milliseconds kept for freshness analysis
        "http_status": 200,
        "bytes": len(vehicles_bytes),
        "sha256": hashlib.sha256(vehicles_bytes).hexdigest(),
        "feed_header_ts": 1795656540,
        "error": None,
        "attempts": 1,
    }
    assert bad["name"] == "alerts"
    assert bad["http_status"] == 503
    assert bad["bytes"] == 0
    assert bad["sha256"] is None
    assert bad["feed_header_ts"] is None
    assert bad["error"] == "HTTP 503"
    assert bad["attempts"] == 3


def test_bundle_contains_only_successful_payloads_plus_manifest(vehicles_bytes):
    results = [ok_result("vehicles", vehicles_bytes), failed_result("alerts")]
    manifest = build_manifest(MINUTE, results, [])

    raw = make_bundle(results, manifest)

    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        assert set(tar.getnames()) == {"vehicles.pb", "manifest.json"}
        assert tar.extractfile("vehicles.pb").read() == vehicles_bytes
        assert json.loads(tar.extractfile("manifest.json").read()) == manifest


def test_bundle_is_gzip(vehicles_bytes):
    results = [ok_result("vehicles", vehicles_bytes)]
    raw = make_bundle(results, build_manifest(MINUTE, results, []))

    assert raw[:2] == b"\x1f\x8b"
