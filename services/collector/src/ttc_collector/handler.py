"""AWS Lambda entry point: ttc_collector.handler.handler (spec §4.1).

EventBridge Scheduler passes {"scheduled_time": "<aws.scheduler.scheduled-time>"}, so a
late or repeated run writes the same minute's key. Environment:
  SNAPSHOT_BUCKET        target bucket (required)
  SECOND_VEHICLE_FETCH   "true" (default) or "false" — the V2 cost fallback
"""

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .collect import run_collection


def _get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:  # 4xx/5xx: report the status, let fetch() retry
        return exc.code, exc.read()


def _scheduled_minute(event: dict) -> datetime:
    raw = (event or {}).get("scheduled_time")
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            # Keep collecting rather than crash every minute; the log line flags the config bug.
            print(json.dumps({"warning": "unreadable scheduled_time, using current minute", "value": raw}))
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def handler(event, context):
    bucket = os.environ["SNAPSHOT_BUCKET"]

    def put(key: str, body: bytes) -> None:
        import boto3  # provided by the Lambda runtime; imported here so tests don't need it

        boto3.client("s3").put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/gzip")

    key = run_collection(
        scheduled=_scheduled_minute(event),
        get=_get,
        sleep=time.sleep,
        put=put,
        now=lambda: datetime.now(timezone.utc),
        remaining_s=lambda: context.get_remaining_time_in_millis() / 1000,
        second_fetch=os.environ.get("SECOND_VEHICLE_FETCH", "true").lower() == "true",
    )
    return {"key": key}
