"""AWS Lambda entry point: ttc_collector.timetable_handler.handler (Phase 7b).

Runs once a day. Connects the pure logic in ``timetable.py`` to the real world:
the mirror (urllib), Lambda's scratch disk (/tmp) and S3 (boto3). Environment:
  SNAPSHOT_BUCKET   target bucket (required)
  TIMETABLE_URL     where to get the timetable (default: the Mobility Database mirror)
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .feeds import USER_AGENT
from .timetable import capture, md5_from_headers

DEFAULT_URL = "https://files.mobilitydatabase.org/mdb-2253/latest.zip"
DOWNLOAD_PATH = Path("/tmp/gtfs.zip")  # Lambda's only writable disk; sized to 1024 MB in Terraform
MARKER_KEY = "ttc/gtfs/_latest.json"
CHUNK = 1 << 20  # 1 MB: the ~116 MB file never sits in memory all at once
TIMEOUT_S = 60


def _head(url: str) -> dict[str, str]:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        # Repeated headers (e.g. two x-goog-hash lines) are joined with ", ".
        headers: dict[str, str] = {}
        for name, value in response.headers.items():
            key = name.lower()
            headers[key] = f"{headers[key]}, {value}" if key in headers else value
        return headers


def _download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response, open(dest, "wb") as out:
        while chunk := response.read(CHUNK):
            out.write(chunk)
    return dest


def handler(event, context):
    bucket = os.environ["SNAPSHOT_BUCKET"]
    url = os.environ.get("TIMETABLE_URL", DEFAULT_URL)
    started = time.monotonic()
    seen: dict = {"md5": None, "bytes": 0}

    def s3():
        import boto3  # provided by the Lambda runtime; imported here so tests don't need it

        return boto3.client("s3")

    def head() -> dict[str, str]:
        headers = _head(url)
        seen["md5"] = md5_from_headers(headers)
        return headers

    def download() -> Path:
        path = _download(url, DOWNLOAD_PATH)
        seen["bytes"] = path.stat().st_size
        return path

    def exists(key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            s3().head_object(Bucket=bucket, Key=key)
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise  # e.g. 403: a permissions bug must fail loudly, not look like "missing"

    def put_file(path: Path, key: str, metadata: dict[str, str]) -> None:
        s3().upload_file(str(path), bucket, key, ExtraArgs={"Metadata": metadata, "ContentType": "application/zip"})

    def read_marker() -> dict | None:
        from botocore.exceptions import ClientError

        try:
            body = s3().get_object(Bucket=bucket, Key=MARKER_KEY)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey"):
                return None
            raise
        return json.loads(body)

    def write_marker(marker: dict) -> None:
        s3().put_object(
            Bucket=bucket, Key=MARKER_KEY, Body=json.dumps(marker).encode(), ContentType="application/json"
        )

    result = capture(
        head=head,
        download=download,
        exists=exists,
        put_file=put_file,
        read_marker=read_marker,
        write_marker=write_marker,
        now=lambda: datetime.now(timezone.utc),
    )
    print(
        json.dumps(
            {
                "result": result,
                "md5": seen["md5"],
                "bytes": seen["bytes"],
                "seconds": round(time.monotonic() - started, 1),
            }
        )
    )
    return {"result": result}
