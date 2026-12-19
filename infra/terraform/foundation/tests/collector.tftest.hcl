# Offline tests for the collector Lambda and its schedule (mock AWS provider, no cost).
# The archive provider is real: it zips services/collector/src locally.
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

run "lambda_matches_spec" {
  command = apply # mock provider: offline
  assert {
    condition = (
      aws_lambda_function.collector.function_name == "ttc-pulse-collector" &&
      aws_lambda_function.collector.runtime == "python3.12" &&
      aws_lambda_function.collector.architectures == tolist(["arm64"]) &&
      aws_lambda_function.collector.memory_size == 128 &&
      aws_lambda_function.collector.timeout == 55 &&
      aws_lambda_function.collector.handler == "ttc_collector.handler.handler"
    )
    error_message = "Collector must be Python 3.12, arm64, 128 MB, 55 s, handler ttc_collector.handler.handler (spec §4.1)."
  }
  assert {
    condition     = aws_lambda_function.collector.environment[0].variables["SNAPSHOT_BUCKET"] == "ttc-pulse-snapshots-123456789012"
    error_message = "Collector must write to the snapshot bucket."
  }
  assert {
    condition     = aws_lambda_function.collector.environment[0].variables["SECOND_VEHICLE_FETCH"] == "true"
    error_message = "The :30 vehicles fetch is on by default."
  }
}

run "second_fetch_toggle_is_a_variable" {
  command = apply
  variables {
    collector_second_fetch = false
  }
  assert {
    condition     = aws_lambda_function.collector.environment[0].variables["SECOND_VEHICLE_FETCH"] == "false"
    error_message = "collector_second_fetch = false must switch off the :30 fetch (V2 cost fallback)."
  }
}

run "schedule_every_minute_with_scheduled_time" {
  command = apply
  assert {
    # cron fires at second 0 of every minute. rate(1 minute) counts from when the schedule
    # was created (seen live 2026-12-19: runs at :37), which makes the :30 fetch impossible.
    condition     = aws_scheduler_schedule.collector.schedule_expression == "cron(* * * * ? *)"
    error_message = "Collector runs at the start of every clock minute."
  }
  assert {
    condition     = aws_scheduler_schedule.collector.flexible_time_window[0].mode == "OFF"
    error_message = "No flexible window: one run per minute, on time."
  }
  assert {
    condition     = jsondecode(aws_scheduler_schedule.collector.target[0].input).scheduled_time == "<aws.scheduler.scheduled-time>"
    error_message = "The schedule must pass its scheduled time so late runs write the right minute."
  }
  assert {
    # Scheduler only substitutes the literal placeholder text. jsonencode() writes < and >
    # as < and >, which Scheduler passes through unchanged (bug found 2026-12-19).
    condition     = strcontains(aws_scheduler_schedule.collector.target[0].input, "\"<aws.scheduler.scheduled-time>\"")
    error_message = "The input must contain the placeholder with literal < and >, not \\u003c/\\u003e escapes."
  }
  assert {
    condition     = aws_scheduler_schedule.collector.target[0].retry_policy[0].maximum_retry_attempts == 0
    error_message = "No retries: the next minute's run is the retry."
  }
}

run "logs_kept_7_days" {
  command = apply
  assert {
    condition     = aws_cloudwatch_log_group.collector.name == "/aws/lambda/ttc-pulse-collector"
    error_message = "Log group must be the Lambda's own."
  }
  assert {
    condition     = aws_cloudwatch_log_group.collector.retention_in_days == 7
    error_message = "Logs are kept 7 days (spec §9)."
  }
}

run "lambda_can_only_put_snapshots" {
  command = apply
  assert {
    condition = flatten([
      for s in jsondecode(aws_iam_role_policy.collector.policy).Statement : s.Action
      if anytrue([for a in s.Action : startswith(a, "s3:")])
    ]) == ["s3:PutObject"]
    error_message = "The collector's only S3 permission is PutObject."
  }
  assert {
    condition = flatten([
      for s in jsondecode(aws_iam_role_policy.collector.policy).Statement : s.Resource
      if contains(s.Action, "s3:PutObject")
    ]) == ["arn:aws:s3:::ttc-pulse-snapshots-123456789012/ttc/snapshots/*"]
    error_message = "PutObject is limited to ttc/snapshots/ in the snapshot bucket."
  }
}

run "lambda_does_not_retry_failed_runs" {
  command = apply
  assert {
    # Lambda retries failed async invocations twice by default, so one bad minute became
    # three runs (seen 2026-12-19). The next scheduled minute is the retry.
    condition = (
      aws_lambda_function_event_invoke_config.collector.function_name == "ttc-pulse-collector" &&
      aws_lambda_function_event_invoke_config.collector.maximum_retry_attempts == 0 &&
      aws_lambda_function_event_invoke_config.collector.maximum_event_age_in_seconds == 60
    )
    error_message = "Failed collector runs must not be retried by Lambda."
  }
}
