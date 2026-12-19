"""The TTC feeds and a polite, retrying fetch (spec §2.1, §4.1)."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .pbheader import feed_header_ts

# The one User-Agent for every TTC request in this project (spec §2.1).
# scripts/feed_check imports it from here.
USER_AGENT = "ttc-pulse/0.1 (+https://github.com/gurdeep1989/ttc_pulse)"

FEEDS = {
    "vehicles": "https://bustime.ttc.ca/gtfsrt/vehicles",
    "trips": "https://bustime.ttc.ca/gtfsrt/trips",
    "alerts": "https://bustime.ttc.ca/gtfsrt/alerts",
}

# get(url, headers, timeout_seconds) -> (http_status, body). Raises on network errors.
Getter = Callable[[str, dict[str, str], float], tuple[int, bytes]]


@dataclass(frozen=True)
class FetchResult:
    name: str  # "vehicles", "trips", "alerts" or "vehicles_30s"
    url: str
    fetched_at: datetime  # start of the last attempt
    http_status: int | None  # None if no HTTP response at all
    body: bytes | None  # only set for a usable feed
    error: str | None
    attempts: int

    @property
    def ok(self) -> bool:
        return self.body is not None and self.error is None


def fetch(
    name: str,
    url: str,
    *,
    get: Getter,
    sleep: Callable[[float], None],
    now: Callable[[], datetime],
    timeout_s: float = 5.0,
    backoff_s: tuple[float, ...] = (1.0, 2.0),
) -> FetchResult:
    """One try plus len(backoff_s) retries. A 200 that isn't a GTFS-RT feed counts as failed."""
    status: int | None = None
    error: str | None = None
    started = now()
    for attempt in range(1, len(backoff_s) + 2):
        if attempt > 1:
            sleep(backoff_s[attempt - 2])
        started = now()
        try:
            status, body = get(url, {"User-Agent": USER_AGENT}, timeout_s)
        except Exception as exc:  # network errors, timeouts: retry
            status, error = None, f"{type(exc).__name__}: {exc}"
            continue
        if status != 200:
            error = f"HTTP {status}"
            continue
        if feed_header_ts(body) is None:
            error = "no readable feed header (response is not a GTFS-Realtime feed)"
            continue
        return FetchResult(name, url, started, status, body, None, attempt)
    return FetchResult(name, url, started, status, None, error, len(backoff_s) + 1)
