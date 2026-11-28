from datetime import datetime, timezone
from pathlib import Path

import pytest

SAMPLE_DIR = Path(__file__).parent / "fixtures" / "feed_samples" / "2026-11-26T0129Z"

# Values a caller (publisher / backfill) passes in for the snapshot being parsed.
SNAPSHOT_TS = datetime(2026, 11, 26, 1, 29, 0, tzinfo=timezone.utc)
SNAPSHOT_KEY = "ttc/snapshots/dt=2026-11-26/hh=01/2026-11-26T01:29Z.tar.gz"


@pytest.fixture
def vehicles_raw() -> bytes:
    return (SAMPLE_DIR / "vehicles.pb").read_bytes()


@pytest.fixture
def trips_raw() -> bytes:
    return (SAMPLE_DIR / "trips.pb").read_bytes()


@pytest.fixture
def alerts_raw() -> bytes:
    return (SAMPLE_DIR / "alerts.pb").read_bytes()
