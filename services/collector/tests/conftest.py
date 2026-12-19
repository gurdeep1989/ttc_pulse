from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DIR = REPO_ROOT / "libs" / "ttc_schemas" / "tests" / "fixtures" / "feed_samples" / "2026-11-26T0129Z"


@pytest.fixture
def vehicles_bytes() -> bytes:
    return (SAMPLE_DIR / "vehicles.pb").read_bytes()


@pytest.fixture
def trips_bytes() -> bytes:
    return (SAMPLE_DIR / "trips.pb").read_bytes()


@pytest.fixture
def alerts_bytes() -> bytes:
    return (SAMPLE_DIR / "alerts.pb").read_bytes()
