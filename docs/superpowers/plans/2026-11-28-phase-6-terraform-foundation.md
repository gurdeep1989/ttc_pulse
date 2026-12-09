# Phase 6 — Terraform bootstrap + foundation (storage) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create, from code, the always-on AWS storage layer: a Terraform state bucket, the raw-snapshot and Iceberg-lake buckets, the Glue databases, and the Athena workgroups.

**Architecture:** Two Terraform stacks under `infra/terraform/`. `bootstrap` (local state) creates only the state bucket. `foundation` (state in that bucket, native S3 locking) creates everything else in this phase. Behaviour is pinned by `terraform test` files that run against a mock AWS provider (no AWS calls, no cost), then the real apply is verified with AWS CLI reads and one `SELECT 1` Athena query.

**Tech Stack:** Terraform ≥ 1.10 (installed: 1.17.2), hashicorp/aws provider 6.x (latest 6.74.0), AWS CLI 2 with `aws login` session credentials, GNU make.

**Spec:** `docs/superpowers/specs/2026-11-04-ttc-pulse-design.pdf` §8.1, §8.2, §8.4, §9, §5.2 — plus the deviations recorded in the Build Journal's Decisions table.

## Global Constraints

- Region **us-east-2** (Journal decision 2026-11-27; the spec's us-east-1 is overridden).
- Terraform state: S3 backend with native locking `use_lockfile = true`, Terraform ≥ 1.10 (§8.2).
- Every resource tagged `project=ttc-pulse` and `stack=<bootstrap|foundation>` via provider `default_tags` (§8.2).
- Bucket names: `ttc-pulse-snapshots-<aws-account-id>`, `ttc-pulse-lake-<aws-account-id>` (§8.4); state bucket `ttc-pulse-tfstate-<aws-account-id>`. Account ID comes from `data.aws_caller_identity` — **never hard-coded or committed** (public repo).
- Buckets: encryption on, all public access blocked (§8.2, §9).
- Raw snapshot retention: **90 days** (Journal decision 2026-11-28; spec said 30).
- Glue databases: `raw`, `staging`, `marts`, `ops` and `dev_` twins (§8.2). `ci_*` databases are created by CI, not here.
- Athena workgroups `dbt`, `ai_readonly`, `ci` with per-query scan cutoffs; `ai_readonly` = 1 GB (§4.8).
- Credentials: short-lived `aws login` session only; no long-lived keys (§8.3).

**Deferred to later phases (not in this plan):** collector Lambda, EventBridge schedule, CloudWatch alarms and SNS (Phase 7); GitHub OIDC provider and CI roles (Phase 11); SSM parameters (Phases 11–12). **Budgets stay as created by hand in the console** (Phase 3) — a Terraform copy would duplicate the alerts.

## Review Focus

1. **Terraform can't read `aws login` credentials** → Task 1 proves auth before any resource code; fallback is `aws configure export-credentials --format env` in the Makefile.
2. **Expired session mid-apply** → a clear "run `aws login`" message, not a half-applied stack; Makefile checks `aws sts get-caller-identity` first (Task 1).
3. **Accidental `terraform destroy` of data buckets** → `prevent_destroy` on the snapshot, lake and state buckets; proven after apply by `terraform plan -destroy` refusing with "Instance cannot be destroyed" (Task 2 Step 6, Task 5 Step 4).
4. **Account ID leaking into the public repo** → backend bucket passed with `-backend-config` at init time, never written to a committed file (Task 3 grep check).
5. **Retention typo (e.g. 9 instead of 90) silently deleting data** → `snapshot_retention_days` validation: integer ≥ 30 (Task 3 test with `expect_failures`).

---

### Task 1: Terraform can authenticate; Makefile wrapper

**Files:**
- Create: `Makefile`
- Create: `infra/terraform/README.md`

**Interfaces:**
- Produces: make targets `aws-check`, `bootstrap-init`, `bootstrap-apply`, `foundation-init`, `foundation-plan`, `foundation-apply`, `tf-test`; each Terraform target first runs `aws-check`, and exports session credentials with `eval "$$(aws configure export-credentials --format env)"` so Terraform needs no provider support for `aws login`.

- [ ] **Step 1:** `make aws-check` with an expired session. Expected: exits non-zero with the message `AWS session expired or missing — run: aws login`.
- [ ] **Step 2:** After `aws login`, `make aws-check`. Expected: prints `AWS OK: account <id>, region us-east-2`.
- [ ] **Step 3:** README: one paragraph per stack, the order (bootstrap once → foundation), and "bootstrap state is local in `infra/terraform/bootstrap/terraform.tfstate`; keep it (gitignored)".
- [ ] **Step 4:** Commit `Makefile`, `infra/terraform/README.md`.

### Task 2: bootstrap stack — state bucket

**Files:**
- Create: `infra/terraform/bootstrap/{versions.tf,main.tf,outputs.tf}`
- Test: `infra/terraform/bootstrap/tests/bootstrap.tftest.hcl`

**Interfaces:**
- Produces: output `state_bucket` (string) = `ttc-pulse-tfstate-<account-id>`; used by `make foundation-init`.

- [ ] **Step 1: Write the failing test** — `mock_provider "aws" {}` with `override_data { target = data.aws_caller_identity.current, values = { account_id = "123456789012" } }`; `command = plan` runs asserting:
  - `aws_s3_bucket.state.bucket == "ttc-pulse-tfstate-123456789012"`
  - `aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled"`
  - all four `aws_s3_bucket_public_access_block.state` flags `== true`
  - SSE rule `sse_algorithm == "AES256"`
  - lifecycle: noncurrent versions expire after 30 days
- [ ] **Step 2:** `make tf-test` → FAIL (resources not defined).
- [ ] **Step 3:** Implement. `required_version = ">= 1.10"`, `aws ">= 6.60, < 7.0"`, provider region from `var.region` (default `"us-east-2"`), `default_tags { project = "ttc-pulse", stack = "bootstrap" }`, `lifecycle { prevent_destroy = true }` on the bucket.
- [ ] **Step 4:** `make tf-test` → PASS; `terraform fmt -check -recursive infra/terraform` and `terraform validate` clean.
- [ ] **Step 5:** **Ask the user**, show `terraform plan` output (expect 5 to add, 0 to change, 0 to destroy), then `make bootstrap-apply`.
- [ ] **Step 6: Verify:** `aws s3api get-bucket-versioning --bucket <state_bucket>` → `"Status": "Enabled"`; `terraform -chdir=infra/terraform/bootstrap plan -destroy` → error "Instance cannot be destroyed" (plan only, nothing changes).
- [ ] **Step 7:** Commit the stack and `.terraform.lock.hcl` (not the `.tfstate`).

### Task 3: foundation stack — snapshot and lake buckets

**Files:**
- Create: `infra/terraform/foundation/{versions.tf,providers.tf,variables.tf,storage.tf,outputs.tf}`
- Test: `infra/terraform/foundation/tests/storage.tftest.hcl`

**Interfaces:**
- Consumes: `state_bucket` from Task 2 (via `-backend-config="bucket=..."` in `make foundation-init`; `versions.tf` has `backend "s3" { key = "foundation/terraform.tfstate", region = "us-east-2", use_lockfile = true }` and **no bucket**).
- Produces: outputs `snapshots_bucket`, `lake_bucket` (strings); variable `snapshot_retention_days` (number, default 90).

- [ ] **Step 1: Write the failing tests** (mock provider, account `123456789012`, `command = plan`):
  - `snapshots_bucket_named_by_account`: `aws_s3_bucket.snapshots.bucket == "ttc-pulse-snapshots-123456789012"`, `aws_s3_bucket.lake.bucket == "ttc-pulse-lake-123456789012"`
  - `snapshots_expire_after_90_days`: snapshots lifecycle rule with `filter[0].prefix == "ttc/snapshots/"` has `expiration[0].days == 90`
  - `retention_is_a_variable`: `variables { snapshot_retention_days = 120 }` → `expiration[0].days == 120`
  - `retention_below_30_rejected`: `variables { snapshot_retention_days = 9 }`, `expect_failures = [var.snapshot_retention_days]`
  - `athena_results_expire_after_7_days`: lake lifecycle rule `filter[0].prefix == "athena-results/"` → `expiration[0].days == 7`
  - `lake_data_never_expires_by_lifecycle`: no lake rule without a prefix filter (Iceberg owns retention, §4.6)
  - `public_access_blocked_and_encrypted`: both buckets, four flags `true`, `AES256`
  - `incomplete_uploads_cleaned`: both buckets abort incomplete multipart uploads after 1 day
- [ ] **Step 2:** `make tf-test` → FAIL.
- [ ] **Step 3:** Implement. `default_tags { project = "ttc-pulse", stack = "foundation" }`; `prevent_destroy = true` on both buckets; no versioning on data buckets (cost; snapshots are write-once, Iceberg has its own snapshots).
- [ ] **Step 4:** `make tf-test` → PASS; fmt/validate clean.
- [ ] **Step 5: Account-ID leak check:** `git grep -nE '[0-9]{12}' -- infra Makefile` → only the test value `123456789012`.
- [ ] **Step 6:** Commit.

### Task 4: foundation — Glue databases and Athena workgroups

**Files:**
- Create: `infra/terraform/foundation/{glue.tf,athena.tf}`
- Modify: `infra/terraform/foundation/outputs.tf`
- Test: `infra/terraform/foundation/tests/catalog.tftest.hcl`

**Interfaces:**
- Consumes: `aws_s3_bucket.lake` (Task 3).
- Produces: `aws_glue_catalog_database.this` (for_each over the 8 names, `location_uri = "s3://<lake>/<name>/"`); `aws_athena_workgroup.this` (for_each over `dbt`, `ai_readonly`, `ci`); outputs `glue_databases` (list) and `athena_workgroups` (map name → results location). Later phases: dbt (Phase 9) uses workgroup `dbt`; the AI app (Phase 12) uses `ai_readonly`.

- [ ] **Step 1: Write the failing tests** (mock provider, `command = plan`):
  - `eight_glue_databases`: `toset(keys(aws_glue_catalog_database.this)) == toset(["raw","staging","marts","ops","dev_raw","dev_staging","dev_marts","dev_ops"])`
  - `database_location_under_lake`: `aws_glue_catalog_database.this["marts"].location_uri == "s3://ttc-pulse-lake-123456789012/marts/"`
  - `workgroup_scan_cutoffs`: `ai_readonly` and `ci` = `1073741824` (1 GiB); `dbt` = `10737418240` (10 GiB)
  - `workgroup_settings_enforced`: every workgroup `enforce_workgroup_configuration == true`, `publish_cloudwatch_metrics_enabled == false`
  - `results_go_to_lake_bucket`: `ai_readonly` result `output_location == "s3://ttc-pulse-lake-123456789012/athena-results/ai_readonly/"`
- [ ] **Step 2:** `make tf-test` → FAIL.
- [ ] **Step 3:** Implement. Workgroups: engine version `AUTO`, result encryption `SSE_S3`, `force_destroy = true` (query history only, no data).
- [ ] **Step 4:** `make tf-test` → all foundation tests PASS; fmt/validate clean.
- [ ] **Step 5:** Commit.

### Task 5: Apply foundation and verify for real

**Files:** none (operations + docs).

- [ ] **Step 1:** `make foundation-init`, then `make foundation-plan`. Expected: `Plan: 19 to add, 0 to change, 0 to destroy` (2 buckets + 2 × 3 settings [public-access block, encryption, lifecycle] + 8 databases + 3 workgroups = 19). **Show the plan to the user and get a yes.**
- [ ] **Step 2:** `make foundation-apply`.
- [ ] **Step 3: Verify (read-only):**
  - `aws s3api get-bucket-lifecycle-configuration --bucket <snapshots>` → a rule with `"Days": 90`
  - `aws s3api get-public-access-block --bucket <lake>` → four `true`
  - `aws glue get-databases --query 'DatabaseList[].Name'` → the 8 names
  - `aws athena list-work-groups --query 'WorkGroups[].Name'` → includes `dbt`, `ai_readonly`, `ci`
  - Smoke query: `aws athena start-query-execution --work-group ai_readonly --query-string 'SELECT 1'`, then `get-query-execution` → `SUCCEEDED` (billed at the 10 MB minimum ≈ $0.00005)
- [ ] **Step 4:** Re-run `make foundation-plan` → `No changes.` (code and AWS agree); `make foundation-plan ARGS=-destroy` → error "Instance cannot be destroyed" for both data buckets (plan only).
- [ ] **Step 5: User action:** Billing → Cost allocation tags → activate `project` (closes the Phase 3 leftover; spec §9).
- [ ] **Step 6:** Update the Build Journal (Phase 6 section, status, decisions: budgets kept manual, deferred resources) **and** the "Explained Simply" doc (Phase 6 explanation, new terms: state, plan/apply, lifecycle rule, Glue catalog, workgroup). Commit.
