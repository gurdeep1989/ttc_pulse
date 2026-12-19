"""Manifest, .tar.gz bundle and S3 key for one minute of TTC data (spec §4.1)."""

import hashlib
import io
import json
import tarfile
from datetime import datetime, timezone

from .feeds import USER_AGENT, FetchResult
from .pbheader import feed_header_ts

KEY_PREFIX = "ttc/snapshots"


def _utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware (UTC)")
    return ts.astimezone(timezone.utc)


def snapshot_key(minute: datetime) -> str:
    """ttc/snapshots/dt=YYYY-MM-DD/hh=HH/YYYY-MM-DDTHH:MMZ.tar.gz for the scheduled minute."""
    m = _utc(minute)
    return f"{KEY_PREFIX}/dt={m:%Y-%m-%d}/hh={m:%H}/{m:%Y-%m-%dT%H:%M}Z.tar.gz"


def _iso_ms(ts: datetime) -> str:
    t = _utc(ts)
    return f"{t:%Y-%m-%dT%H:%M:%S}.{t.microsecond // 1000:03d}Z"


def build_manifest(minute: datetime, results: list[FetchResult], notes: list[str]) -> dict:
    return {
        "schema_version": 1,
        "snapshot_minute": f"{_utc(minute):%Y-%m-%dT%H:%M:00Z}",
        "user_agent": USER_AGENT,
        "notes": list(notes),
        "fetches": [
            {
                "name": r.name,
                "url": r.url,
                "fetched_at": _iso_ms(r.fetched_at),
                "http_status": r.http_status,
                "bytes": len(r.body) if r.body is not None else 0,
                "sha256": hashlib.sha256(r.body).hexdigest() if r.body is not None else None,
                "feed_header_ts": feed_header_ts(r.body) if r.body is not None else None,
                "error": r.error,
                "attempts": r.attempts,
            }
            for r in results
        ],
    }


def make_bundle(results: list[FetchResult], manifest: dict) -> bytes:
    """gzip tar of <name>.pb for each successful fetch, plus manifest.json."""
    mtime = int(datetime.fromisoformat(manifest["snapshot_minute"].replace("Z", "+00:00")).timestamp())
    members = [(f"{r.name}.pb", r.body) for r in results if r.ok]
    members.append(("manifest.json", json.dumps(manifest, indent=2).encode()))

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), mtime, 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()
