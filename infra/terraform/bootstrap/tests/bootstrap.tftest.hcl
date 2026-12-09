# Offline tests: a mock AWS provider, so no AWS calls and no cost.
mock_provider "aws" {}

override_data {
  target = data.aws_caller_identity.current
  values = { account_id = "123456789012" }
}

run "state_bucket_named_by_account" {
  command = plan
  assert {
    condition     = aws_s3_bucket.state.bucket == "ttc-pulse-tfstate-123456789012"
    error_message = "State bucket must be ttc-pulse-tfstate-<account-id>."
  }
}

run "versioning_enabled" {
  command = plan
  assert {
    condition     = aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled"
    error_message = "State bucket must keep old versions so a bad state write can be rolled back."
  }
}

run "public_access_fully_blocked" {
  command = plan
  assert {
    condition = alltrue([
      aws_s3_bucket_public_access_block.state.block_public_acls,
      aws_s3_bucket_public_access_block.state.block_public_policy,
      aws_s3_bucket_public_access_block.state.ignore_public_acls,
      aws_s3_bucket_public_access_block.state.restrict_public_buckets,
    ])
    error_message = "All four public-access blocks must be on."
  }
}

run "encrypted_with_s3_managed_keys" {
  command = plan
  assert {
    condition = [
      for r in aws_s3_bucket_server_side_encryption_configuration.state.rule :
      r.apply_server_side_encryption_by_default[0].sse_algorithm
    ] == ["AES256"]
    error_message = "State bucket must use SSE-S3 (AES256) encryption."
  }
}

run "old_state_versions_expire_after_30_days" {
  command = plan
  assert {
    condition = [
      for r in aws_s3_bucket_lifecycle_configuration.state.rule :
      r.noncurrent_version_expiration[0].noncurrent_days
    ] == [30]
    error_message = "Noncurrent state versions must expire after 30 days."
  }
}
