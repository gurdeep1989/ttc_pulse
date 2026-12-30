# Phase 7b — Daily timetable (GTFS) capture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Once a day, save every new TTC static timetable (GTFS) version to S3 before the mirror replaces it, so lateness can be computed for every service date.

**Architecture:** Two new modules in the existing stdlib-only `ttc_collector` package (so the timetable job reuses `USER_AGENT` and ships in the same zip): `timetable.py` (pure logic: decide, read version, build key) and `timetable_handler.py` (wires urllib, /tmp and boto3). A second Lambda `ttc-pulse-timetable` runs daily from EventBridge Scheduler. It first asks the mirror for the file's md5 (HEAD); if it matches the marker `ttc/gtfs/_latest.json`, it stops. Otherwise it downloads to `/tmp`, reads `feed_version` and service dates from the zip, uploads `ttc/gtfs/feed_version=<v>/gtfs.zip` only if that key doesn't exist, and rewrites the marker. Two alarms reuse the Phase 7 SNS topic.

**Tech Stack:** Python 3.12 stdlib (`urllib`, `zipfile`, `hashlib`, `csv`), boto3 (Lambda runtime), pytest; Terraform (foundation stack), EventBridge Scheduler, CloudWatch, SNS.

**Spec:** `docs/superpowers/specs/2026-11-04-ttc-pulse-design.pdf` §2.2, §4.6 (`load_ttc_schedule` will read these files), §16 V6; Build Journal decision 2026-12-19 (GTFS capture, "PARTLY DONE").

## Global Constraints

- Source: `https://files.mobilitydatabase.org/mdb-2253/latest.zip` (Journal decision 2026-11-25). HEAD returns `x-goog-hash: md5=<base64>` and `last-modified`; size ~116 MB.
- Key: `ttc/gtfs/feed_version=<feed_version>/gtfs.zip`, never expires (only `ttc/snapshots/` has a lifecycle rule). Object metadata: `feed-version`, `service-start`, `service-end`, `downloaded`, `source`, `sha256` — the same shape as the two versions uploaded by hand on 2026-12-19 (S1000544, S1000546).
- Never overwrite an existing `feed_version` key.
- Marker: `ttc/gtfs/_latest.json` = `{"md5": ..., "feed_version": ..., "checked_at": ...}`.
- One request per day to the mirror with the project `USER_AGENT` (spec §2.1).
- Lambda: Python 3.12, arm64, **512 MB**, **180 s** timeout, `/tmp` ephemeral storage **1024 MB** (a 116 MB zip plus headroom). Async retries 0. Logs 7 days.
- Schedule: `cron(15 9 * * ? *)` UTC (4:15 a.m. Toronto), flexible window OFF. Scheduler input as a **literal string** if any placeholder is used (Phase 7 bug: `jsonencode` escapes `<` `>`).
- Lambda IAM: `s3:GetObject`, `s3:PutObject` on `ttc/gtfs/*`, plus `s3:ListBucket` limited to prefix `ttc/gtfs/` (so a missing key returns 404, not 403). Nothing else in S3.
- Alarms on the existing `aws_sns_topic.alerts`: errors ≥ 1 in a day; no run for 2 days.
- Work on branch `phase-7b-timetable`; user merges via PR.

## Review Focus

1. **Mirror republishes the same timetable** (new md5, same `feed_version`) → no duplicate upload; marker updated. Pinned by `test_same_version_new_md5_does_not_upload` (Task 1).
2. **Zip without `feed_info.txt`** → key falls back to `feed_version=sha256-<first 12 hex>`; never crashes. Pinned by `test_version_falls_back_to_sha256` (Task 1).
3. **Half-downloaded or HTML response** → nothing uploaded, marker unchanged, run fails (alarm). Pinned by `test_bad_zip_uploads_nothing` (Task 1).
4. **Disk/time limits** → 116 MB streamed to `/tmp` in chunks, not read into memory; 180 s timeout. Verified live (Task 4).
5. **feed_check false V1 FAIL on changeover days** → reports "timetable not in effect yet" instead of FAIL. Pinned in Task 3.

---

### Task 1: `timetable.py` — decide, read, name (pure logic)

**Files:** Create `services/collector/src/ttc_collector/timetable.py`; Test `services/collector/tests/test_timetable.py`

**Interfaces — Produces:**
- `@dataclass(frozen=True) TimetableInfo(feed_version: str, service_start: str, service_end: str, sha256: str)`
- `read_timetable(path: Path) -> TimetableInfo` — `feed_info.txt` `feed_version` (fallback `"sha256-" + sha256[:12]`); service dates = min `start_date` / max `end_date` from `calendar.txt`; raises `BadTimetable` if not a zip or no `calendar.txt`/`trips.txt`.
- `timetable_key(feed_version: str) -> str` → `"ttc/gtfs/feed_version=<v>/gtfs.zip"`
- `md5_from_headers(headers: Mapping[str, str]) -> str | None` — reads `x-goog-hash` (may hold `crc32c=...,md5=...` or repeated headers).
- `capture(*, head, download, exists, put_file, read_marker, write_marker, now) -> str` — returns one of `"unchanged"`, `"stored:<v>"`, `"known:<v>"`.

- [ ] **Step 1: Write the failing tests** (build tiny GTFS zips in `tmp_path` with `zipfile`):
  - `test_reads_version_and_dates`: feed_info `S1000547`, calendar 20270103–20270214 → `TimetableInfo("S1000547","20270103","20270214", <sha256 computed in test>)`
  - `test_version_falls_back_to_sha256`: no `feed_info.txt` → `feed_version == "sha256-" + sha[:12]`
  - `test_not_a_zip_raises`: `b"<html>"` file → `BadTimetable`
  - `test_key_format`: `timetable_key("S1000547") == "ttc/gtfs/feed_version=S1000547/gtfs.zip"`
  - `test_md5_from_headers`: `{"x-goog-hash": "crc32c=puDGGQ==, md5=Y7FA1MZWaTnEd0XIizJlQA=="}` → `"Y7FA1MZWaTnEd0XIizJlQA=="`; no header → `None`
  - `test_unchanged_md5_skips_download`: marker md5 == head md5 → returns `"unchanged"`, `download` never called
  - `test_new_version_is_stored_and_marker_updated`: new md5, key absent → `put_file` called once with that key and metadata (6 fields), marker written with new md5 and version, returns `"stored:S1000547"`
  - `test_same_version_new_md5_does_not_upload`: key exists → no `put_file`, marker updated, returns `"known:S1000547"`
  - `test_bad_zip_uploads_nothing`: download yields HTML → `BadTimetable` raised, no `put_file`, no `write_marker`
- [ ] **Step 2:** `make py-test` → FAIL (import error). **Step 3:** implement (stdlib only). **Step 4:** PASS. **Step 5:** Commit.

### Task 2: `timetable_handler.py` — real wiring

**Files:** Create `services/collector/src/ttc_collector/timetable_handler.py`; Test: add to `test_timetable.py`

**Interfaces:** `handler(event, context) -> dict` (`{"result": ...}`); env `SNAPSHOT_BUCKET`, `TIMETABLE_URL` (default the mirror URL). Real `head` = urllib HEAD with `USER_AGENT`; `download` streams to `/tmp/gtfs.zip` in 1 MB chunks; `exists` = `head_object` (404 → False); `put_file` = `upload_file` with `ExtraArgs={"Metadata": ..., "ContentType": "application/zip"}`; markers via `get_object`/`put_object`. boto3 imported inside the functions (tests don't need it).

- [ ] **Step 1: Failing test** `test_handler_wires_capture`: monkeypatch `capture` → handler returns `{"result": "unchanged"}` and passed a `download` that targets `/tmp/gtfs.zip`.
- [ ] **Step 2:** FAIL. **Step 3:** implement; prints one JSON log line (result, md5, version, bytes, seconds). **Step 4:** PASS. **Step 5: local live dry run** (no AWS): real `head` + `download` to the scratchpad + `read_timetable` → prints today's `feed_version` and dates. **Step 6:** Commit.

### Task 3: `feed_check` — honest result on changeover days

**Files:** Modify `scripts/feed_check/feed_check.py` (`check_match`)

- [ ] **Step 1:** Run `make feed-check ARGS=--no-save` and record today's output (baseline).
- [ ] **Step 2:** When the downloaded timetable's earliest `start_date` is after today (Toronto), print `V1 SKIPPED — downloaded timetable starts <date>; the live feed still runs the previous one` and exit 0 instead of `V1 FAIL`.
- [ ] **Step 3:** Verify by pointing `--gtfs-zip` at a copy whose `calendar.txt` starts tomorrow (made in the scratchpad) → prints SKIPPED; normal run unchanged. **Step 4:** Commit.

### Task 4: Terraform — Lambda, IAM, schedule, alarms; apply and verify

**Files:** Create `infra/terraform/foundation/timetable.tf`; Modify `outputs.tf`; Test `infra/terraform/foundation/tests/timetable.tftest.hcl`

**Interfaces — Consumes:** `data.archive_file.collector` (same zip), `aws_s3_bucket.snapshots`, `aws_sns_topic.alerts`, `local.collector_name` pattern.

- [ ] **Step 1: Failing tests** (mock provider, `command = apply`):
  - `timetable_lambda_matches_spec`: name `ttc-pulse-timetable`, handler `ttc_collector.timetable_handler.handler`, python3.12, arm64, memory 512, timeout 180, `ephemeral_storage[0].size == 1024`, env `SNAPSHOT_BUCKET`
  - `runs_daily_at_0915_utc`: `schedule_expression == "cron(15 9 * * ? *)"`, timezone `UTC`, window OFF, retries 0
  - `can_only_touch_ttc_gtfs`: S3 actions exactly `{GetObject, PutObject}` on `.../ttc/gtfs/*` and `ListBucket` with condition prefix `ttc/gtfs/*`
  - `no_lambda_retries`: event-invoke config retries 0
  - `alarms`: errors ≥ 1 over 86400 s; invocations < 1 for 2 × 86400 s (breaching); both → `aws_sns_topic.alerts`
- [ ] **Step 2:** `make tf-test` → FAIL. **Step 3:** implement. **Step 4:** PASS (all stacks); fmt/validate clean. **Step 5:** Commit.
- [ ] **Step 6:** `make foundation-plan` → expect `10 to add` (Lambda, role, role policy, log group, event-invoke config, scheduler role, scheduler policy, schedule, 2 alarms), `1 to change` (the collector Lambda's code zip: same package, new modules), `0 to destroy`. **Show the plan; get a yes;** apply.
- [ ] **Step 7: Verify live:** `aws lambda invoke --function-name ttc-pulse-timetable` once → log line shows result; `aws s3 ls s3://<snapshots>/ttc/gtfs/ --recursive` → a third version if the mirror's file is new (S1000544, S1000546 + any new), marker present; run it again → `"unchanged"`; collector still 1 run/min, 0 errors; `make foundation-plan` → No changes.
- [ ] **Step 8:** Update the Build Journal and Explained Simply; **offer** (don't apply unasked) to add the new files to the Detailed Architecture doc (Group 2: timetable modules; Group 3: `timetable.tf`); push branch; open PR for the user to merge.
