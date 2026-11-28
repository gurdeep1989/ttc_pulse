# Week-1 verifications (spec §16)

Run with `scripts/feed_check/feed_check.py`.

| # | Verify | Result | Date | Notes |
|---|--------|--------|------|-------|
| V1 | ≥ 95% of in-service realtime `trip_id`s match the static schedule | **PASS — 98.1%** (vehicles), 98.5% (trip updates) | 2026-11-25, ~20:30 ET (Wed) | Only when matched against the Mobility Database mirror (see V6). Unmatched IDs are negative numbers, likely added/extra trips. |
| V2 | Lambda free allowance applies | not yet run | | needs AWS account |
| V3 | Compatible pinned versions (Airflow 3, Cosmos, dbt-athena, PyIceberg, Strimzi) | not yet run | | |
| V4 | dbt-athena Iceberg `merge` incremental works | not yet run | | needs AWS account |
| V5 | Claude Haiku on Bedrock (region is us-east-2, not us-east-1) | **PASS — Haiku 4.5** | 2026-11-28 | Works in the us-east-2 playground on "reduced quotas" access (AWS Support case). Haiku 5.5 is listed but unavailable under reduced quotas, so the project stays on Haiku 4.5. |
| V6 | GTFS static zip downloadable via City of Toronto CKAN API | **FAIL → fallback adopted** | 2026-11-25 | See below. |
| V7 | Raw-table volumes within 2× of §5.2 | not yet run | | needs collector running |

## V6 detail: the CKAN schedule is the wrong schedule

- The CKAN package `ttc-routes-and-schedules` has a single resource, `opendata_ttc_schedules.zip` (the full TTC schedule, incl. subway). There is no `SurfaceGTFS.zip` in it.
- It downloads fine, but its `trip_id`s use a different ID system: only **0.1%** of live trip IDs match.
- The Mobility Database mirror `https://files.mobilitydatabase.org/mdb-2253/latest.zip` (66 MB zipped, service period 2026-11-01 → 2026-12-19) matches **98.1%**.
- **Decision:** `load_ttc_schedule` uses the Mobility Database mirror as the primary source. Spec §2.2 and the DAG description need updating; worth an ADR.

## Live-feed observations (vs. spec §2.1)

| Measure | Spec (2026-11-04) | Measured (2026-11-25 ~20:30 ET) |
|---|---|---|
| Vehicles | 1,648 | 1,695 |
| Assigned to a trip | ~980 | 998–1,000 (not a hard cap: varied between runs) |
| Routes in service | 163 | 165–166 |
| Feed header age | 19–32 s | 5–26 s |
| Position age (median / p90) | 23 s / 29 s | 36–48 s / 40–53 s |
| Vehicles payload | 106 KB | 106 KB |
| Trip updates payload | 565 KB | ~546 KB (≈1,580 trips, ≈24,800 stop predictions) |
| Alerts | 2.4 KB | 4.3 KB (18 alerts) |
| Occupancy present | yes | yes — EMPTY 1,536 · FEW_SEATS 131 · FULL 3 |

Notes:
- 696 vehicles had no trip at all (out of service) — expected.
- Position age is higher than the spec measured. Re-check at rush hour before relying on 30 s resolution.
- Occupancy is ~90% `EMPTY` in the evening; check at rush hour whether it is meaningful before featuring "share FULL" in marts.

## Fixtures captured

`libs/ttc_schemas/tests/fixtures/feed_samples/2026-11-26T0129Z/` — raw `vehicles.pb`, `trips.pb`, `alerts.pb` + `manifest.json`, for `ttc_schemas` unit tests.
