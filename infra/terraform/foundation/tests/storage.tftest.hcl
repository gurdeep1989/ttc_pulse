# Offline tests for the snapshot and lake buckets (mock AWS provider, no cost).
mock_provider "aws" {
  source = "./tests/mocks"
}

override_data {
  target = data.aws_caller_identity.current
  values = { account_id = "123456789012" }
}

variables {
  alert_email = "alerts@example.com"
}

run "buckets_named_by_account" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  assert {
    condition     = aws_s3_bucket.snapshots.bucket == "ttc-pulse-snapshots-123456789012"
    error_message = "Snapshot bucket must be ttc-pulse-snapshots-<account-id>."
  }
  assert {
    condition     = aws_s3_bucket.lake.bucket == "ttc-pulse-lake-123456789012"
    error_message = "Lake bucket must be ttc-pulse-lake-<account-id>."
  }
}

run "snapshots_expire_after_90_days" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  assert {
    condition = [
      for r in aws_s3_bucket_lifecycle_configuration.snapshots.rule :
      r.expiration[0].days if try(r.filter[0].prefix, "") == "ttc/snapshots/"
    ] == [90]
    error_message = "Objects under ttc/snapshots/ must expire after 90 days."
  }
}

run "retention_is_a_variable" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  variables {
    snapshot_retention_days = 120
  }
  assert {
    condition = [
      for r in aws_s3_bucket_lifecycle_configuration.snapshots.rule :
      r.expiration[0].days if try(r.filter[0].prefix, "") == "ttc/snapshots/"
    ] == [120]
    error_message = "Snapshot expiry must follow var.snapshot_retention_days."
  }
}

run "retention_below_30_rejected" {
  command = plan
  variables {
    snapshot_retention_days = 9
  }
  expect_failures = [var.snapshot_retention_days]
}

run "athena_results_expire_after_7_days" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  assert {
    condition = [
      for r in aws_s3_bucket_lifecycle_configuration.lake.rule :
      r.expiration[0].days if try(r.filter[0].prefix, "") == "athena-results/"
    ] == [7]
    error_message = "Athena query results must expire after 7 days."
  }
}

run "lake_data_never_expires_by_lifecycle" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  assert {
    condition = alltrue([
      for r in aws_s3_bucket_lifecycle_configuration.lake.rule :
      length(r.expiration) == 0 || try(r.filter[0].prefix, "") == "athena-results/"
    ])
    error_message = "Only athena-results/ may expire in the lake; Iceberg owns table retention."
  }
}

run "public_access_blocked_and_encrypted" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  assert {
    condition = alltrue(flatten([
      for b in ["snapshots", "lake"] : [
        aws_s3_bucket_public_access_block.this[b].block_public_acls,
        aws_s3_bucket_public_access_block.this[b].block_public_policy,
        aws_s3_bucket_public_access_block.this[b].ignore_public_acls,
        aws_s3_bucket_public_access_block.this[b].restrict_public_buckets,
      ]
    ]))
    error_message = "Both buckets must block all public access."
  }
  assert {
    condition = alltrue([
      for b in ["snapshots", "lake"] : [
        for r in aws_s3_bucket_server_side_encryption_configuration.this[b].rule :
        r.apply_server_side_encryption_by_default[0].sse_algorithm
      ] == ["AES256"]
    ])
    error_message = "Both buckets must use SSE-S3 (AES256)."
  }
}

run "incomplete_uploads_cleaned" {
  command = apply # mock provider: offline, but fills values a plan leaves unknown
  assert {
    condition = alltrue([
      for lc in [aws_s3_bucket_lifecycle_configuration.snapshots, aws_s3_bucket_lifecycle_configuration.lake] : [
        for r in lc.rule : r.abort_incomplete_multipart_upload[0].days_after_initiation
        if length(r.abort_incomplete_multipart_upload) > 0
      ] == [1]
    ])
    error_message = "Both buckets must abort incomplete multipart uploads after 1 day."
  }
}
