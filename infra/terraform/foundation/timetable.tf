# Daily timetable (static GTFS) capture (Phase 7b). The mirror keeps only the latest
# timetable, so once a day we save any new version before it is replaced. Same package zip
# as the collector (data.archive_file.collector); only the handler differs.

locals {
  timetable_name = "ttc-pulse-timetable"
}

resource "aws_cloudwatch_log_group" "timetable" {
  name              = "/aws/lambda/${local.timetable_name}"
  retention_in_days = 7 # spec §9
}

# --- Lambda execution role: read/write ttc/gtfs/ only, write its own logs.
resource "aws_iam_role" "timetable" {
  name = local.timetable_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = ["sts:AssumeRole"]
    }]
  })
}

resource "aws_iam_role_policy" "timetable" {
  name = "${local.timetable_name}-permissions"
  role = aws_iam_role.timetable.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadWriteTimetables"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = ["arn:aws:s3:::${aws_s3_bucket.snapshots.bucket}/ttc/gtfs/*"]
      },
      {
        # Without ListBucket, S3 answers 403 (not 404) for a key that doesn't exist yet,
        # and "missing" would look like "forbidden".
        Sid       = "ListTimetables"
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = ["arn:aws:s3:::${aws_s3_bucket.snapshots.bucket}"]
        Condition = { StringLike = { "s3:prefix" = ["ttc/gtfs/*"] } }
      },
      {
        Sid      = "WriteOwnLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = ["${aws_cloudwatch_log_group.timetable.arn}:*"]
      },
    ]
  })
}

resource "aws_lambda_function" "timetable" {
  function_name    = local.timetable_name
  role             = aws_iam_role.timetable.arn
  handler          = "ttc_collector.timetable_handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 512 # faster network and CPU for a ~116 MB download + upload
  timeout          = 180
  filename         = data.archive_file.collector.output_path
  source_code_hash = data.archive_file.collector.output_base64sha256

  ephemeral_storage {
    size = 1024 # MB of /tmp: the zip plus headroom
  }

  environment {
    variables = {
      SNAPSHOT_BUCKET = aws_s3_bucket.snapshots.bucket
    }
  }

  depends_on = [aws_cloudwatch_log_group.timetable, aws_iam_role_policy.timetable]
}

# A failed day emails an alarm; tomorrow's run is the retry.
resource "aws_lambda_function_event_invoke_config" "timetable" {
  function_name                = aws_lambda_function.timetable.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

# --- Scheduler role: may invoke this one function only.
resource "aws_iam_role" "timetable_scheduler" {
  name = "${local.timetable_name}-scheduler"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = ["sts:AssumeRole"]
      Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "timetable_scheduler" {
  name = "${local.timetable_name}-invoke"
  role = aws_iam_role.timetable_scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["lambda:InvokeFunction"]
      Resource = [aws_lambda_function.timetable.arn]
    }]
  })
}

resource "aws_scheduler_schedule" "timetable" {
  name                         = "${local.timetable_name}-daily"
  schedule_expression          = "cron(15 9 * * ? *)" # 09:15 UTC = 4:15 a.m. Toronto (5:15 in summer)
  schedule_expression_timezone = "UTC"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.timetable.arn
    role_arn = aws_iam_role.timetable_scheduler.arn
    # No input: the handler does not use the event.

    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 60
    }
  }
}

# --- Alarms on the existing email topic (alarms.tf).
resource "aws_cloudwatch_metric_alarm" "timetable_failed" {
  alarm_name          = "${local.timetable_name}-failed"
  alarm_description   = "The daily timetable check failed: a new TTC timetable may not have been saved."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.timetable.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "timetable_not_running" {
  alarm_name          = "${local.timetable_name}-not-running"
  alarm_description   = "The daily timetable check has not run for 2 days: check the EventBridge schedule."
  namespace           = "AWS/Lambda"
  metric_name         = "Invocations"
  dimensions          = { FunctionName = aws_lambda_function.timetable.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 2
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching" # no data = no runs
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
