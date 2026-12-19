# Offline tests for the Glue databases and Athena workgroups (mock AWS provider, no cost).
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

run "eight_glue_databases" {
  command = apply # mock provider: offline
  assert {
    condition = toset(keys(aws_glue_catalog_database.this)) == toset([
      "raw", "staging", "marts", "ops", "dev_raw", "dev_staging", "dev_marts", "dev_ops",
    ])
    error_message = "Need raw, staging, marts, ops and their dev_ twins (spec §8.2)."
  }
}

run "database_location_under_lake" {
  command = apply
  assert {
    condition     = aws_glue_catalog_database.this["marts"].location_uri == "s3://ttc-pulse-lake-123456789012/marts/"
    error_message = "Each database's tables must live under s3://<lake>/<database>/."
  }
  assert {
    condition     = aws_glue_catalog_database.this["dev_raw"].location_uri == "s3://ttc-pulse-lake-123456789012/dev_raw/"
    error_message = "dev_ databases get their own lake prefix, apart from prod."
  }
}

run "workgroup_scan_cutoffs" {
  command = apply
  assert {
    condition     = aws_athena_workgroup.this["ai_readonly"].configuration[0].bytes_scanned_cutoff_per_query == 1073741824
    error_message = "ai_readonly must stop any query that would scan more than 1 GiB (spec §4.8)."
  }
  assert {
    condition     = aws_athena_workgroup.this["ci"].configuration[0].bytes_scanned_cutoff_per_query == 1073741824
    error_message = "ci must stop any query that would scan more than 1 GiB."
  }
  assert {
    condition     = aws_athena_workgroup.this["dbt"].configuration[0].bytes_scanned_cutoff_per_query == 10737418240
    error_message = "dbt must stop any query that would scan more than 10 GiB."
  }
}

run "workgroup_settings_enforced" {
  command = apply
  assert {
    condition = alltrue([
      for wg in values(aws_athena_workgroup.this) :
      wg.configuration[0].enforce_workgroup_configuration && !wg.configuration[0].publish_cloudwatch_metrics_enabled
    ])
    error_message = "Every workgroup must enforce its settings (clients can't override the cutoff) and skip paid metrics."
  }
  assert {
    condition     = toset(keys(aws_athena_workgroup.this)) == toset(["dbt", "ai_readonly", "ci"])
    error_message = "Workgroups must be exactly dbt, ai_readonly, ci."
  }
}

run "results_go_to_lake_bucket" {
  command = apply
  assert {
    condition     = aws_athena_workgroup.this["ai_readonly"].configuration[0].result_configuration[0].output_location == "s3://ttc-pulse-lake-123456789012/athena-results/ai_readonly/"
    error_message = "Query results go to the lake's athena-results/<workgroup>/ prefix, which expires after 7 days."
  }
}
