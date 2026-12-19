# The always-on collector (spec §4.1): a Lambda run every minute by EventBridge Scheduler.

variable "collector_second_fetch" {
  description = "Fetch vehicles a second time, 30 s after the first, each minute. false = the V2 cost fallback (~90% less run time)."
  type        = bool
  default     = true
}

locals {
  collector_name = "ttc-pulse-collector"
}

# Zip the stdlib-only package; Lambda unpacks it so `ttc_collector/` sits at the root.
data "archive_file" "collector" {
  type        = "zip"
  source_dir  = "${path.module}/../../../services/collector/src"
  output_path = "${path.module}/.build/collector.zip"
  excludes    = ["ttc_collector/__pycache__"]
}

resource "aws_cloudwatch_log_group" "collector" {
  name              = "/aws/lambda/${local.collector_name}"
  retention_in_days = 7 # spec §9
}

# --- Lambda execution role: write snapshots, write its own logs, nothing else.
resource "aws_iam_role" "collector" {
  name = local.collector_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = ["sts:AssumeRole"]
    }]
  })
}

resource "aws_iam_role_policy" "collector" {
  name = "${local.collector_name}-permissions"
  role = aws_iam_role.collector.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "WriteSnapshots"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["arn:aws:s3:::${aws_s3_bucket.snapshots.bucket}/ttc/snapshots/*"]
      },
      {
        Sid      = "WriteOwnLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = ["${aws_cloudwatch_log_group.collector.arn}:*"]
      },
    ]
  })
}

resource "aws_lambda_function" "collector" {
  function_name    = local.collector_name
  role             = aws_iam_role.collector.arn
  handler          = "ttc_collector.handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 128
  timeout          = 55
  filename         = data.archive_file.collector.output_path
  source_code_hash = data.archive_file.collector.output_base64sha256

  environment {
    variables = {
      SNAPSHOT_BUCKET      = aws_s3_bucket.snapshots.bucket
      SECOND_VEHICLE_FETCH = tostring(var.collector_second_fetch)
    }
  }

  depends_on = [aws_cloudwatch_log_group.collector, aws_iam_role_policy.collector]
}

# Lambda retries failed async runs twice by default; the next minute is our retry.
resource "aws_lambda_function_event_invoke_config" "collector" {
  function_name                = aws_lambda_function.collector.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

# --- Scheduler role: may invoke this one function only.
resource "aws_iam_role" "collector_scheduler" {
  name = "${local.collector_name}-scheduler"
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

resource "aws_iam_role_policy" "collector_scheduler" {
  name = "${local.collector_name}-invoke"
  role = aws_iam_role.collector_scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["lambda:InvokeFunction"]
      Resource = [aws_lambda_function.collector.arn]
    }]
  })
}

resource "aws_scheduler_schedule" "collector" {
  name = "${local.collector_name}-every-minute"
  # cron = second 0 of every clock minute (UTC). Not rate(1 minute): a rate counts from
  # when the schedule was created, so runs would start mid-minute and miss :30.
  schedule_expression          = "cron(* * * * ? *)"
  schedule_expression_timezone = "UTC"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.collector.arn
    role_arn = aws_iam_role.collector_scheduler.arn
    # The scheduled minute travels with the event, so a late run writes the right key.
    # Written as a literal string on purpose: jsonencode() would escape < and > as
    # </> and Scheduler would then pass the placeholder through unreplaced.
    input = "{\"scheduled_time\": \"<aws.scheduler.scheduled-time>\"}"

    retry_policy {
      maximum_retry_attempts       = 0  # the next minute is the retry
      maximum_event_age_in_seconds = 60 # the minimum allowed
    }
  }
}
