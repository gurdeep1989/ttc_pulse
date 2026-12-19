"""One minute of collection (spec §4.1): three feeds, vehicles again 30 s later, one bundle, one PUT."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from .bundle import build_manifest, make_bundle, snapshot_key
from .feeds import FEEDS, FetchResult, Getter, fetch

SECOND_FETCH_AFTER_S = 30  # vehicle positions refresh about every 30 s (spec §2.1)
MIN_REMAINING_FOR_SECOND_FETCH_S = 20  # worst case for one fetch with retries is ~18 s


class AllFetchesFailed(RuntimeError):
    """Every fetch failed. Raised after the bundle is written, so the gap is still recorded
    and the Lambda invocation counts as an error (which drives the feed-down alarm)."""


def run_collection(
    *,
    scheduled: datetime,
    get: Getter,
    sleep: Callable[[float], None],
    put: Callable[[str, bytes], None],
    now: Callable[[], datetime],
    remaining_s: Callable[[], float],
    second_fetch: bool = True,
) -> str:
    minute = scheduled.replace(second=0, microsecond=0)
    notes: list[str] = []

    def one(name: str, url: str) -> FetchResult:
        return fetch(name, url, get=get, sleep=sleep, now=now)

    # First round in parallel, so a slow TTC costs one timeout, not three.
    first_round_at = now()
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
        futures = [pool.submit(one, name, url) for name, url in FEEDS.items()]
        results = [f.result() for f in futures]  # FEEDS order, not completion order

    if not second_fetch:
        notes.append("second vehicles fetch disabled")
    else:
        # Timed from the first round, not the clock's :30: Scheduler starts each run at
        # some second within the minute (seen live: :22), which would squeeze the gap.
        wait = (first_round_at + timedelta(seconds=SECOND_FETCH_AFTER_S) - now()).total_seconds()
        if remaining_s() - max(wait, 0.0) < MIN_REMAINING_FOR_SECOND_FETCH_S:
            notes.append("second vehicles fetch skipped: low remaining time")
        else:
            if wait > 0:
                sleep(wait)
            results.append(one("vehicles_30s", FEEDS["vehicles"]))

    manifest = build_manifest(minute, results, notes)
    key = snapshot_key(minute)
    put(key, make_bundle(results, manifest))

    # One log line per invocation (CloudWatch Logs, kept 7 days).
    print(json.dumps({
        "key": key,
        "fetches": {r.name: r.http_status if r.ok else r.error for r in results},
        "notes": notes,
    }))
    if not any(r.ok for r in results):
        raise AllFetchesFailed(f"all {len(results)} fetches failed for {key}")
    return key
