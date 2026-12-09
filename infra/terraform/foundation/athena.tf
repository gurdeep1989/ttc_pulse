# Athena workgroups (spec §8.2, §4.8): one per kind of caller, each with a hard
# per-query scan cutoff so a bad query can't run up a bill.

locals {
  gib = 1073741824
  athena_workgroups = {
    dbt         = 10 * local.gib # dbt builds (Phase 9)
    ai_readonly = 1 * local.gib  # AI chat app, read-only on marts (Phase 12)
    ci          = 1 * local.gib  # CI runs against tiny fixtures (Phase 11)
  }
}

resource "aws_athena_workgroup" "this" {
  for_each      = local.athena_workgroups
  name          = each.key
  force_destroy = true # only query history is lost, never data

  configuration {
    enforce_workgroup_configuration    = true # callers can't override the cutoff
    publish_cloudwatch_metrics_enabled = false
    bytes_scanned_cutoff_per_query     = each.value

    engine_version {
      selected_engine_version = "AUTO"
    }

    result_configuration {
      output_location = "s3://${aws_s3_bucket.lake.bucket}/athena-results/${each.key}/"
      encryption_configuration {
        encryption_option = "SSE_S3"
      }
    }
  }
}
