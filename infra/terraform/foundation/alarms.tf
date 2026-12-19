# Collector alarms (spec §4.1, §11). Standard Lambda metrics only, so no custom-metric cost.
# Both email the author when they fire and when they recover.

resource "aws_sns_topic" "alerts" {
  name = "ttc-pulse-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email # AWS emails a confirmation link; nothing arrives until it is clicked
}

# The TTC feed is down: the collector errored in each of 10 consecutive minutes.
resource "aws_cloudwatch_metric_alarm" "feed_down" {
  alarm_name          = "${local.collector_name}-feed-down"
  alarm_description   = "Every collector run failed for 10 minutes: the TTC feed is probably down."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.collector.function_name }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 10
  datapoints_to_alarm = 10
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# The schedule is broken: no collector run at all in 10 minutes.
resource "aws_cloudwatch_metric_alarm" "schedule_broken" {
  alarm_name          = "${local.collector_name}-schedule-broken"
  alarm_description   = "The collector has not run for 10 minutes: check the EventBridge schedule."
  namespace           = "AWS/Lambda"
  metric_name         = "Invocations"
  dimensions          = { FunctionName = aws_lambda_function.collector.function_name }
  statistic           = "Sum"
  period              = 600
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching" # no data = no runs
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
