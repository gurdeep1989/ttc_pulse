# Offline tests for the daily timetable (GTFS) capture Lambda (mock AWS provider, no cost).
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

run "timetable_lambda_matches_spec" {
  command = apply # mock provider: offline
  assert {
    condition = (
      aws_lambda_function.timetable.function_name == "ttc-pulse-timetable" &&
      aws_lambda_function.timetable.handler == "ttc_collector.timetable_handler.handler" &&
      aws_lambda_function.timetable.runtime == "python3.12" &&
      aws_lambda_function.timetable.architectures == tolist(["arm64"]) &&
      aws_lambda_function.timetable.memory_size == 512 &&
      aws_lambda_function.timetable.timeout == 180
    )
    error_message = "Timetable Lambda: Python 3.12, arm64, 512 MB, 180 s, handler ttc_collector.timetable_handler.handler."
  }
  assert {
    condition     = aws_lambda_function.timetable.ephemeral_storage[0].size == 1024
    error_message = "/tmp must hold the ~116 MB zip with headroom (1024 MB)."
  }
  assert {
    condition     = aws_lambda_function.timetable.environment[0].variables["SNAPSHOT_BUCKET"] == "ttc-pulse-snapshots-123456789012"
    error_message = "Timetables are saved in the snapshot bucket."
  }
  assert {
    condition     = aws_lambda_function.timetable.filename == aws_lambda_function.collector.filename
    error_message = "Timetable and collector ship in the same package zip."
  }
  assert {
    condition     = aws_cloudwatch_log_group.timetable.name == "/aws/lambda/ttc-pulse-timetable" && aws_cloudwatch_log_group.timetable.retention_in_days == 7
    error_message = "Logs are the Lambda's own and kept 7 days."
  }
}

run "runs_daily_at_0915_utc" {
  command = apply
  assert {
    condition = (
      aws_scheduler_schedule.timetable.schedule_expression == "cron(15 9 * * ? *)" &&
      aws_scheduler_schedule.timetable.schedule_expression_timezone == "UTC" &&
      aws_scheduler_schedule.timetable.flexible_time_window[0].mode == "OFF"
    )
    error_message = "The timetable check runs once a day at 09:15 UTC, on time."
  }
  assert {
    condition     = aws_scheduler_schedule.timetable.target[0].arn == aws_lambda_function.timetable.arn
    error_message = "The schedule targets the timetable Lambda."
  }
  assert {
    condition     = aws_scheduler_schedule.timetable.target[0].retry_policy[0].maximum_retry_attempts == 0
    error_message = "No scheduler retries: a failure emails an alarm instead."
  }
}

run "can_only_touch_ttc_gtfs" {
  command = apply
  assert {
    condition = toset(flatten([
      for s in jsondecode(aws_iam_role_policy.timetable.policy).Statement : s.Action
      if anytrue([for a in s.Action : startswith(a, "s3:")])
    ])) == toset(["s3:GetObject", "s3:PutObject", "s3:ListBucket"])
    error_message = "S3 permissions are exactly GetObject, PutObject and ListBucket."
  }
  assert {
    condition = flatten([
      for s in jsondecode(aws_iam_role_policy.timetable.policy).Statement : s.Resource
      if contains(s.Action, "s3:PutObject")
    ]) == ["arn:aws:s3:::ttc-pulse-snapshots-123456789012/ttc/gtfs/*"]
    error_message = "Get/Put are limited to ttc/gtfs/ in the snapshot bucket."
  }
  assert {
    condition = one([
      for s in jsondecode(aws_iam_role_policy.timetable.policy).Statement : s
      if contains(s.Action, "s3:ListBucket")
      ]).Resource == ["arn:aws:s3:::ttc-pulse-snapshots-123456789012"] && one([
      for s in jsondecode(aws_iam_role_policy.timetable.policy).Statement : s
      if contains(s.Action, "s3:ListBucket")
    ]).Condition.StringLike["s3:prefix"] == ["ttc/gtfs/*"]
    error_message = "ListBucket (so a missing key is 404, not 403) is limited to prefix ttc/gtfs/."
  }
}

run "no_lambda_retries" {
  command = apply
  assert {
    condition = (
      aws_lambda_function_event_invoke_config.timetable.function_name == "ttc-pulse-timetable" &&
      aws_lambda_function_event_invoke_config.timetable.maximum_retry_attempts == 0
    )
    error_message = "Failed timetable runs are not retried by Lambda."
  }
}

run "alarms" {
  command = apply
  assert {
    condition = (
      aws_cloudwatch_metric_alarm.timetable_failed.metric_name == "Errors" &&
      aws_cloudwatch_metric_alarm.timetable_failed.dimensions["FunctionName"] == "ttc-pulse-timetable" &&
      aws_cloudwatch_metric_alarm.timetable_failed.period == 86400 &&
      aws_cloudwatch_metric_alarm.timetable_failed.evaluation_periods == 1 &&
      aws_cloudwatch_metric_alarm.timetable_failed.threshold == 1 &&
      aws_cloudwatch_metric_alarm.timetable_failed.comparison_operator == "GreaterThanOrEqualToThreshold" &&
      aws_cloudwatch_metric_alarm.timetable_failed.treat_missing_data == "notBreaching"
    )
    error_message = "Any timetable error in a day raises an alarm."
  }
  assert {
    condition = (
      aws_cloudwatch_metric_alarm.timetable_not_running.metric_name == "Invocations" &&
      aws_cloudwatch_metric_alarm.timetable_not_running.dimensions["FunctionName"] == "ttc-pulse-timetable" &&
      aws_cloudwatch_metric_alarm.timetable_not_running.period == 86400 &&
      aws_cloudwatch_metric_alarm.timetable_not_running.evaluation_periods == 2 &&
      aws_cloudwatch_metric_alarm.timetable_not_running.threshold == 1 &&
      aws_cloudwatch_metric_alarm.timetable_not_running.comparison_operator == "LessThanThreshold" &&
      aws_cloudwatch_metric_alarm.timetable_not_running.treat_missing_data == "breaching"
    )
    error_message = "No timetable run for 2 days raises an alarm."
  }
  assert {
    condition = alltrue([
      for a in [aws_cloudwatch_metric_alarm.timetable_failed, aws_cloudwatch_metric_alarm.timetable_not_running] :
      a.alarm_actions == toset([aws_sns_topic.alerts.arn]) && a.ok_actions == toset([aws_sns_topic.alerts.arn])
    ])
    error_message = "Both alarms email via the existing alerts topic."
  }
}
