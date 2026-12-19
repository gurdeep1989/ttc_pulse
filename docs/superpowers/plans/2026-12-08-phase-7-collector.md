# Phase 7 — Collector Lambda Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every minute, fetch the three TTC feeds (plus a second vehicles fetch at :30), bundle them with a manifest into one `.tar.gz`, and write it to the snapshot bucket — with alarms that email when the feed or the schedule breaks.

**Architecture:** A dependency-free Python package `ttc_collector` (stdlib only; `boto3` comes with the Lambda runtime and is imported only in the handler). Pure functions — fetch-with-retry, protobuf header reader, manifest, bundle, S3 key — are wired by `run_collection()`, which takes its clock, HTTP getter, sleeper and uploader as arguments so every path is testable offline. Terraform in the existing `foundation` stack adds the Lambda, its IAM role, a 7-day log group, an EventBridge Scheduler `rate(1 minute)` schedule, an SNS email topic and two CloudWatch alarms.

**Tech Stack:** Python 3.12 runtime (local tests on 3.14), pytest; Terraform ≥ 1.10, hashicorp/aws 6.x, hashicorp/archive 2.x; AWS Lambda (arm64), EventBridge Scheduler, CloudWatch, SNS.

**Spec:** `docs/superpowers/specs/2026-11-04-ttc-pulse-design.pdf` §4.1, §2.1, §9, §11, §16 (V2, V7) — plus Build Journal decisions (us-east-2, 90-day retention, `aws login`, User-Agent carry-forward).

## Global Constraints

- Runtime **Python 3.12, arm64, 128 MB, 55 s timeout**; trigger **EventBridge Scheduler, every minute** (§4.1).
- Each invocation: fetch vehicles, trips, alerts → wait until **30 s after the start of the minute** → fetch vehicles again → one `.tar.gz` of the four payloads + `manifest.json` → **one PUT** (§4.1).
- Manifest holds per fetch: fetch time, HTTP status, byte size, sha256, feed header timestamp (§4.1); plus error and attempt count.
- Key: `ttc/snapshots/dt=YYYY-MM-DD/hh=HH/<YYYY-MM-DDTHH:MMZ>.tar.gz`, UTC, for the **scheduled** minute (§4.1; matches the `conftest.py` key shape in `ttc_schemas`).
- Failures: **two retries with backoff** per fetch; failed fetch recorded in the manifest, bundle still written; if **every** fetch failed, raise **after** writing (§4.1).
- Alarms: `Errors ≥ 1` in each of **10 consecutive 1-minute periods**; `Invocations < 1` over **10 minutes**; both email via SNS (§4.1).
- One poller; descriptive User-Agent naming the repo (§2.1): `ttc-pulse/0.1 (+https://github.com/gurdeep1989/ttc_pulse)` — **one constant**, reused by `scripts/feed_check` (Journal carry-forward 2026-11-28).
- CloudWatch log retention **7 days** (§9). Tags `project=ttc-pulse`, `stack=foundation`. Region us-east-2.
- The alert email address is private: Terraform variable `alert_email` with **no default**, set in gitignored `infra/terraform/foundation/terraform.tfvars`; never committed.
- Work on branch `phase-7-collector`; user merges via a GitHub PR as in Phase 6.

## Review Focus

1. **TTC slow or down** → the invocation must still finish under 55 s and write a bundle whose manifest shows the errors. Pinned by `test_slow_feed_still_writes_before_deadline` (Task 3).
2. **Late or repeated invocation** (Scheduler delay or retry) → same scheduled minute, same key, overwrite instead of a second object. Pinned by `test_key_comes_from_scheduled_time_not_clock` (Task 3).
3. **HTTP 200 with an HTML error page or empty body** → counted as a failed fetch (no readable feed header), not a success. Pinned by `test_200_html_page_is_a_failed_fetch` (Task 1).
4. **The simplified AWS account refusing IAM roles or Scheduler targets** → surfaces at apply; end-to-end check is real objects appearing in S3 (Task 6).
5. **Email address leaking into the public repo** → `git grep -n "@" -- infra` shows only `example.com` (Task 5 Step 5).

---

### Task 1: Collector package, fetch with retry, shared User-Agent

**Files:**
- Create: `services/collector/pyproject.toml`, `services/collector/src/ttc_collector/{__init__.py,feeds.py,pbheader.py}`
- Test: `services/collector/tests/test_fetch.py`
- Modify: `scripts/feed_check/feed_check.py` (import `FEEDS`, `USER_AGENT`), `scripts/feed_check/requirements.txt` (`-e ../../services/collector`), `Makefile` (target `py-test`: runs pytest in `libs/ttc_schemas` and `services/collector`)

**Interfaces:**
- Produces: `USER_AGENT: str`; `FEEDS: dict[str, str]` (`vehicles`, `trips`, `alerts` → URLs from §2.1); `feed_header_ts(raw: bytes) -> int | None` in `pbheader.py`; `@dataclass(frozen=True) FetchResult(name: str, url: str, fetched_at: datetime, http_status: int | None, body: bytes | None, error: str | None, attempts: int)` with property `ok: bool`; `fetch(name, url, *, get, sleep, now, timeout_s=5.0, backoff_s=(1.0, 2.0)) -> FetchResult` where `get(url, headers, timeout) -> tuple[int, bytes]` and `now() -> datetime`.
- A fetch is `ok` only when the status is 200 **and** `feed_header_ts(body)` is not `None`; anything else is retried, then recorded as failed.

- [ ] **Step 1: Write the failing tests** (`pyproject` sets `pythonpath = ["src"]`, `testpaths = ["tests"]`; fixtures read from `libs/ttc_schemas/tests/fixtures/feed_samples/2026-11-26T0129Z/`):
  - `test_header_ts_from_real_feeds`: `feed_header_ts(vehicles.pb) == 1795656540`, `feed_header_ts(trips.pb) == 1795656539`
  - `test_header_ts_of_garbage_is_none`: `b"<html>503</html>"`, `b""` → `None`
  - `test_success_first_try`: fake `get` returns `(200, vehicles_bytes)` → `ok`, `attempts == 1`, `http_status == 200`, `error is None`, sleeps `[]`
  - `test_retries_twice_with_backoff_then_succeeds`: `get` raises `TimeoutError` twice, then 200 → `attempts == 3`, sleeps `[1.0, 2.0]`
  - `test_gives_up_after_two_retries`: always 503 → `not ok`, `attempts == 3`, `http_status == 503`, `body is None`, `"503" in error`
  - `test_200_html_page_is_a_failed_fetch`: `(200, b"<html>")` every time → `not ok`, `"feed header" in error`, `attempts == 3`
  - `test_sends_user_agent`: the headers passed to `get` contain `{"User-Agent": USER_AGENT}` and `"github.com/gurdeep1989/ttc_pulse" in USER_AGENT`
- [ ] **Step 2:** `cd services/collector && python -m pytest -q` → FAIL (import error).
- [ ] **Step 3: Implement** `feeds.py` and `pbheader.py`. `feed_header_ts(raw: bytes) -> int | None`: read protobuf field 1 (FeedMessage.header, wire type 2) then inside it field 3 (FeedHeader.timestamp, varint); return `None` on any malformed input. Stdlib only.
- [ ] **Step 4:** tests PASS.
- [ ] **Step 5:** `pip install -e services/collector`; update `feed_check.py` to `from ttc_collector.feeds import FEEDS, USER_AGENT` (delete its own copies); run `python scripts/feed_check/feed_check.py --no-save` → V1 PASS line printed.
- [ ] **Step 6:** Commit.

### Task 2: Manifest, bundle, S3 key

**Files:**
- Create: `services/collector/src/ttc_collector/bundle.py`
- Test: `services/collector/tests/test_bundle.py`

**Interfaces:**
- Consumes: `FetchResult`, `feed_header_ts` (Task 1).
- Produces: `snapshot_key(minute: datetime) -> str`; `build_manifest(minute: datetime, results: list[FetchResult], notes: list[str]) -> dict`; `make_bundle(results: list[FetchResult], manifest: dict) -> bytes` (gzip tar). Member names: `vehicles.pb`, `trips.pb`, `alerts.pb`, `vehicles_30s.pb`, `manifest.json`. Result names used by Task 3: `"vehicles"`, `"trips"`, `"alerts"`, `"vehicles_30s"`.

- [ ] **Step 1: Write the failing tests:**
  - `test_snapshot_key_format`: `snapshot_key(datetime(2026,12,9,14,5,tzinfo=UTC)) == "ttc/snapshots/dt=2026-12-09/hh=14/2026-12-09T14:05Z.tar.gz"`
  - `test_snapshot_key_rejects_naive_datetime`: naive datetime → `ValueError`
  - `test_manifest_records_each_fetch`: two results (one ok vehicles fixture, one failed alerts) → `manifest["schema_version"] == 1`, `manifest["snapshot_minute"] == "2026-12-09T14:05:00Z"`, `manifest["user_agent"] == USER_AGENT`; ok entry has `http_status 200`, `bytes == len(body)`, `sha256` = hex digest computed in the test with `hashlib`, `feed_header_ts == 1795656540`; failed entry has `error`, `bytes == 0`, `sha256 is None`
  - `test_bundle_contains_only_successful_payloads_plus_manifest`: open with `tarfile`; member names `== {"vehicles.pb", "manifest.json"}`; `vehicles.pb` bytes identical to the fixture; manifest JSON round-trips
  - `test_bundle_is_gzip`: first two bytes `b"\x1f\x8b"`
- [ ] **Step 2:** FAIL. **Step 3:** implement (stdlib `tarfile`, `gzip`, `hashlib`, `json`). **Step 4:** PASS. **Step 5:** Commit.

### Task 3: `run_collection` orchestration and Lambda handler

**Files:**
- Create: `services/collector/src/ttc_collector/{collect.py,handler.py}`
- Test: `services/collector/tests/test_collect.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces: `class AllFetchesFailed(RuntimeError)`; `run_collection(*, scheduled: datetime, get, sleep, put, now, remaining_s, second_fetch: bool = True) -> str` (returns the S3 key; `put(key: str, body: bytes)`; `remaining_s() -> float`); `handler(event, context)` reading `event["scheduled_time"]` (ISO string from Scheduler, falls back to the current minute), env `SNAPSHOT_BUCKET`, env `SECOND_VEHICLE_FETCH` (`"true"` default; `"false"` = V2 cost fallback).

- [ ] **Step 1: Write the failing tests** (fake clock that advances when `sleep` is called; fake `put` records calls):
  - `test_happy_path_one_put_with_four_payloads`: all 200 → exactly 1 `put`; bundle members `{"vehicles.pb","trips.pb","alerts.pb","vehicles_30s.pb","manifest.json"}`
  - `test_second_vehicle_fetch_waits_until_30s`: scheduled 14:05:00, first round ends 14:05:04 → a sleep of 26.0 s happens before the `vehicles_30s` request
  - `test_second_fetch_disabled_by_flag`: `second_fetch=False` → no `vehicles_30s` request, no sleep to :30, manifest `notes` contains `"second vehicles fetch disabled"`
  - `test_second_fetch_skipped_when_time_is_short`: `remaining_s()` returns 15 at the :30 mark → no `vehicles_30s` request, notes contain `"skipped: low remaining time"`
  - `test_slow_feed_still_writes_before_deadline`: every `get` raises `TimeoutError` → `put` still called once, then `AllFetchesFailed` raised; manifest shows 4 failed entries (or 3 + skip note)
  - `test_partial_failure_writes_and_does_not_raise`: alerts always 503, others 200 → 1 `put`, no exception
  - `test_key_comes_from_scheduled_time_not_clock`: scheduled 14:05:00, clock starts 14:06:10 → key ends `2026-12-09T14:05Z.tar.gz`
  - `test_handler_parses_scheduler_time`: `handler({"scheduled_time": "2026-12-09T14:05:00Z"}, ctx)` with `run_collection` monkeypatched → called with `scheduled == datetime(2026,12,9,14,5,tzinfo=UTC)`
- [ ] **Step 2:** FAIL. **Step 3:** implement. The three first-round fetches run concurrently (`ThreadPoolExecutor(max_workers=3)`) so a slow TTC costs one timeout, not three; skip the second fetch when `remaining_s() < 20` at the :30 mark. `handler` builds the real `get` with `urllib.request`, `put` with `boto3.client("s3").put_object(Bucket=..., Key=..., Body=..., ContentType="application/gzip")`, `remaining_s` from `context.get_remaining_time_in_millis() / 1000`; logs one JSON line per invocation (key, statuses, bytes, duration).
- [ ] **Step 4:** PASS (whole package suite). **Step 5:** Commit.

### Task 4: Terraform — Lambda, IAM, logs, schedule

**Files:**
- Create: `infra/terraform/foundation/collector.tf`
- Modify: `infra/terraform/foundation/versions.tf` (add `hashicorp/archive >= 2.4, < 3.0`), `outputs.tf` (`collector_function_name`)
- Test: `infra/terraform/foundation/tests/collector.tftest.hcl`

**Interfaces:**
- Consumes: `aws_s3_bucket.snapshots` (Phase 6), source dir `services/collector/src/ttc_collector` (Tasks 1–3).
- Produces: `aws_lambda_function.collector` (name `ttc-pulse-collector`), `aws_scheduler_schedule.collector`, `aws_cloudwatch_log_group.collector` — consumed by Task 5's alarms.

- [ ] **Step 1: Write the failing tests** (mock AWS provider, real archive provider, `command = apply`):
  - `lambda_matches_spec`: `runtime == "python3.12"`, `architectures == ["arm64"]`, `memory_size == 128`, `timeout == 55`, `handler == "ttc_collector.handler.handler"`, env `SNAPSHOT_BUCKET == "ttc-pulse-snapshots-123456789012"`, env `SECOND_VEHICLE_FETCH == "true"`
  - `second_fetch_toggle_is_a_variable`: `variables { collector_second_fetch = false }` → env `"false"`
  - `schedule_every_minute_with_scheduled_time`: `schedule_expression == "rate(1 minute)"`, `flexible_time_window[0].mode == "OFF"`, `jsondecode(target[0].input).scheduled_time == "<aws.scheduler.scheduled-time>"`, `target[0].retry_policy[0].maximum_retry_attempts == 0`
  - `logs_kept_7_days`: log group name `"/aws/lambda/ttc-pulse-collector"`, `retention_in_days == 7`
  - `lambda_can_only_put_snapshots`: decode the role policy JSON → the only S3 action is `s3:PutObject`, resource `arn:aws:s3:::ttc-pulse-snapshots-123456789012/ttc/snapshots/*`
- [ ] **Step 2:** FAIL. **Step 3:** implement (`archive_file` zips the package dir; Scheduler role allows only `lambda:InvokeFunction` on this function; variable `collector_second_fetch`, bool, default `true`). **Step 4:** `make tf-test` PASS (all stacks), fmt/validate clean. **Step 5:** Commit.

### Task 5: Terraform — SNS email and the two alarms

**Files:**
- Create: `infra/terraform/foundation/alarms.tf`
- Modify: `variables.tf` (`alert_email`, string, no default, validation `can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))`)
- Test: `infra/terraform/foundation/tests/alarms.tftest.hcl` (`variables { alert_email = "alerts@example.com" }`); add the same variable to the Phase 6 test files so they still plan.

**Interfaces:**
- Consumes: `aws_lambda_function.collector` (Task 4).

- [ ] **Step 1: Write the failing tests:**
  - `feed_down_alarm`: metric `Errors`, namespace `AWS/Lambda`, dimension `FunctionName = "ttc-pulse-collector"`, statistic `Sum`, `period == 60`, `evaluation_periods == 10`, `datapoints_to_alarm == 10`, `threshold == 1`, `GreaterThanOrEqualToThreshold`, `treat_missing_data == "notBreaching"`
  - `schedule_broken_alarm`: metric `Invocations`, `period == 600`, `evaluation_periods == 1`, `threshold == 1`, `LessThanThreshold`, `treat_missing_data == "breaching"`
  - `both_alarms_email_on_alarm_and_recovery`: `alarm_actions` and `ok_actions` == `[aws_sns_topic.alerts.arn]`
  - `email_subscription`: protocol `"email"`, endpoint `"alerts@example.com"`
  - `bad_email_rejected`: `alert_email = "not-an-email"` → `expect_failures = [var.alert_email]`
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** `make tf-test` PASS.
- [ ] **Step 5: Leak check:** `git grep -nE "@" -- infra` shows only `example.com`; `git check-ignore infra/terraform/foundation/terraform.tfvars` succeeds. Commit.

### Task 6: Apply, verify end to end, hand over

- [ ] **Step 1: User:** gives the alert email; Claude writes it to gitignored `infra/terraform/foundation/terraform.tfvars`.
- [ ] **Step 2:** `make foundation-plan`. Expected: `Plan: N to add, 0 to change, 0 to destroy` where N counts only new collector/alarm resources (≈ 11: Lambda, 2 roles, 2 role policies, log group, schedule, SNS topic, subscription, 2 alarms). **Show the plan and get a yes**, then `make foundation-apply`.
- [ ] **Step 3: User:** clicks "Confirm subscription" in the AWS email.
- [ ] **Step 4: Verify (after ~3 minutes):**
  - `aws s3 ls s3://<snapshots>/ttc/snapshots/dt=<today>/ --recursive | tail -3` → one object per minute, ~250–300 KB each
  - Download the newest, untar: 5 members; manifest shows four `http_status: 200` and non-null `feed_header_ts`
  - **Cross-check with Phase 5:** `parse_vehicle_positions` on its `vehicles.pb` → more than 500 events and 0 invalid
  - CloudWatch: `aws cloudwatch describe-alarms --alarm-name-prefix ttc-pulse` → both `OK` after ~10 minutes
  - Alarm email test: `aws cloudwatch set-alarm-state --alarm-name ttc-pulse-collector-feed-down --state-value ALARM --state-reason test` → user receives the email; the alarm returns to OK on its own
- [ ] **Step 5:** `make foundation-plan` → `No changes.`; full suites green (Python: `ttc_schemas` + `ttc_collector`; Terraform: `make tf-test`).
- [ ] **Step 6:** Update both docs (Build Journal + Explained Simply: what the collector does, cost now ~$0.50–1/month, new words: Lambda handler, schedule, alarm, SNS); push branch; user merges the PR.

### Task 7: Follow-up checks (later days, not blocking the merge)

- [ ] **Day 2–3 — V2 (free allowance):** Billing → Bills → Lambda shows $0.00 compute. Expected usage ≈ 189,000 GB-s/month (35 s × 0.125 GB × 43,200), inside the 400,000 free. If charged: `collector_second_fetch = false` in tfvars → plan → apply (≈ 4 s per run, about 21,600 GB-s).
- [ ] **Day 7 — V7 (volumes):** `aws s3 ls --summarize --recursive` on the snapshot prefix → bytes per day; expect ~400 MB/day (±2×). Record in `docs/week1-verifications.md` and the Journal; outside 2× → revisit the 90-day retention cost.
