# Offline tests for the collector alarms and their email topic (mock AWS provider, no cost).
mock_provider "aws" {
  source = "./tests/mocks"
}

override_data {
  target = data.aws_caller_identity.current
  values = { account_id = "123456789012" }
}

variables {
  alert_email = "alerts@example.com" # example.com is reserved for examples; the real address lives in gitignored terraform.tfvars
}

run "feed_down_alarm" {
  command = apply # mock provider: offline
  assert {
    condition = (
      aws_cloudwatch_metric_alarm.feed_down.namespace == "AWS/Lambda" &&
      aws_cloudwatch_metric_alarm.feed_down.metric_name == "Errors" &&
      aws_cloudwatch_metric_alarm.feed_down.dimensions["FunctionName"] == "ttc-pulse-collector" &&
      aws_cloudwatch_metric_alarm.feed_down.statistic == "Sum"
    )
    error_message = "Feed-down alarm watches the collector's Errors metric (Sum)."
  }
  assert {
    condition = (
      aws_cloudwatch_metric_alarm.feed_down.period == 60 &&
      aws_cloudwatch_metric_alarm.feed_down.evaluation_periods == 10 &&
      aws_cloudwatch_metric_alarm.feed_down.datapoints_to_alarm == 10 &&
      aws_cloudwatch_metric_alarm.feed_down.threshold == 1 &&
      aws_cloudwatch_metric_alarm.feed_down.comparison_operator == "GreaterThanOrEqualToThreshold" &&
      aws_cloudwatch_metric_alarm.feed_down.treat_missing_data == "notBreaching"
    )
    error_message = "Errors >= 1 in each of 10 consecutive 1-minute periods (spec §4.1)."
  }
}

run "schedule_broken_alarm" {
  command = apply
  assert {
    condition = (
      aws_cloudwatch_metric_alarm.schedule_broken.metric_name == "Invocations" &&
      aws_cloudwatch_metric_alarm.schedule_broken.dimensions["FunctionName"] == "ttc-pulse-collector" &&
      aws_cloudwatch_metric_alarm.schedule_broken.statistic == "Sum" &&
      aws_cloudwatch_metric_alarm.schedule_broken.period == 600 &&
      aws_cloudwatch_metric_alarm.schedule_broken.evaluation_periods == 1 &&
      aws_cloudwatch_metric_alarm.schedule_broken.threshold == 1 &&
      aws_cloudwatch_metric_alarm.schedule_broken.comparison_operator == "LessThanThreshold"
    )
    error_message = "Invocations < 1 over 10 minutes means the schedule is broken (spec §4.1)."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.schedule_broken.treat_missing_data == "breaching"
    error_message = "No data at all means no runs, which must alarm."
  }
}

run "both_alarms_email_on_alarm_and_recovery" {
  command = apply
  assert {
    condition = alltrue([
      for a in [aws_cloudwatch_metric_alarm.feed_down, aws_cloudwatch_metric_alarm.schedule_broken] :
      toset(a.alarm_actions) == toset([aws_sns_topic.alerts.arn]) && toset(a.ok_actions) == toset([aws_sns_topic.alerts.arn])
    ])
    error_message = "Both alarms notify the alerts topic when they fire and when they recover."
  }
}

run "email_subscription" {
  command = apply
  assert {
    condition     = aws_sns_topic_subscription.alerts_email.protocol == "email"
    error_message = "Alerts go out by email."
  }
  assert {
    condition     = aws_sns_topic_subscription.alerts_email.endpoint == "alerts@example.com"
    error_message = "The subscription uses var.alert_email."
  }
}

run "bad_email_rejected" {
  command = plan
  variables {
    alert_email = "not-an-email"
  }
  expect_failures = [var.alert_email]
}
