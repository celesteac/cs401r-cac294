# ── NorthStar Lab 6 alert architecture ──────────────────────────────────────
# Spec, tiers, escalation and suppression reasoning: monitoring/alerts/alerts.md
#
# Rules this file follows:
#   - every alarm name contains "northstar" (evidence section 10 and
#     scripts/teardown-lab6.sh find alarms by that string)
#   - every ModelLatency threshold is in MICROSECONDS (200 ms = 200000)
#   - latency and CPU alarms evaluate >= 3 periods so a deploy's cold start
#     (~24,000 us) or the junk first CPU datapoint cannot trip them
#   - descriptions are ASCII only
#
# Tear down with `terraform destroy` here BEFORE scripts/teardown-lab6.sh: the
# script deletes MetricAlarms only, not the composite alarm, SNS topics or the
# EventBridge rule.

variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "endpoint_name" {
  type    = string
  default = "northstar-churn-prod"
}

variable "variant" {
  description = "Variant the application and infrastructure alarms watch"
  type        = string
  default     = "champion"
}

locals {
  ep_dims = {
    EndpointName = var.endpoint_name
    VariantName  = var.variant
  }
  custom_ns   = "NorthStar/ChurnModel"
  custom_dims = { EndpointName = var.endpoint_name }
}

# ── Escalation: one SNS topic per tier ──────────────────────────────────────
# P1 wake on-call + page manager | P2 page on-call | P3 Slack + ticket | P4 ticket
# Subscriptions (pager, Slack webhook, ticketing) are attached outside this lab.
resource "aws_sns_topic" "tier" {
  for_each = toset(["p1", "p2", "p3", "p4"])
  name     = "northstar-alerts-${each.key}"
}

# EventBridge must be allowed to publish the Glue failure events to P3.
data "aws_iam_policy_document" "p3_events" {
  statement {
    sid       = "AllowEventBridgePublish"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.tier["p3"].arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
  }
}

resource "aws_sns_topic_policy" "p3_events" {
  arn    = aws_sns_topic.tier["p3"].arn
  policy = data.aws_iam_policy_document.p3_events.json
}

# ── A1 (P1) Application: endpoint returning server errors ───────────────────
resource "aws_cloudwatch_metric_alarm" "endpoint_5xx" {
  alarm_name          = "northstar-endpoint-5xx"
  alarm_description   = "P1: churn endpoint 5XX errors > 5 per minute in 2 of 3 minutes. Wake on-call and page manager."
  namespace           = "AWS/SageMaker"
  metric_name         = "Invocation5XXErrors"
  dimensions          = local.ep_dims
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p1"].arn]
  ok_actions          = [aws_sns_topic.tier["p1"].arn]
}

# ── A2 (P2) Application: p95 latency critical, runbook B ────────────────────
resource "aws_cloudwatch_metric_alarm" "latency_critical" {
  alarm_name          = "northstar-latency-p95-critical"
  alarm_description   = "P2: champion p95 ModelLatency > 500 ms (500000 microseconds) for 5 consecutive minutes. Page on-call, runbook B."
  namespace           = "AWS/SageMaker"
  metric_name         = "ModelLatency"
  dimensions          = local.ep_dims
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 500000
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p2"].arn]
  ok_actions          = [aws_sns_topic.tier["p2"].arn]
}

# ── A3 (P3) Application: p95 latency warning (Task 1 table: p95 > 200 ms) ───
resource "aws_cloudwatch_metric_alarm" "latency_warning" {
  alarm_name          = "northstar-churn-latency-p95"
  alarm_description   = "P3: champion p95 ModelLatency > 200 ms (200000 microseconds) in 3 of 5 minutes. Slack and ticket."
  namespace           = "AWS/SageMaker"
  metric_name         = "ModelLatency"
  dimensions          = local.ep_dims
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  threshold           = 200000
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

# ── A4 (P3) Infrastructure: CPU ─────────────────────────────────────────────
# CPUUtilization is summed across vCPUs: 0-200% on ml.t2.medium / ml.m5.large.
# 160 = 80% of the whole machine (our reading of "CPU > 80%").
resource "aws_cloudwatch_metric_alarm" "cpu" {
  alarm_name          = "northstar-endpoint-cpu"
  alarm_description   = "P3: champion CPUUtilization > 160 (80 pct of 2 vCPUs) for 3 consecutive 5-minute periods. Slack and ticket."
  namespace           = "/aws/sagemaker/Endpoints"
  metric_name         = "CPUUtilization"
  dimensions          = local.ep_dims
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 160
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

# ── A5 (P3) Pipeline: any Glue job failure ──────────────────────────────────
# Alarm on the job state-change EVENT, not task metrics: a driver that died on
# S3 AccessDenied reported numFailedTasks = 0 (trap 14).
resource "aws_cloudwatch_event_rule" "glue_failed" {
  name        = "northstar-glue-job-failed"
  description = "Glue Job State Change to FAILED, ERROR or TIMEOUT for NorthStar jobs"
  event_pattern = jsonencode({
    source        = ["aws.glue"]
    "detail-type" = ["Glue Job State Change"]
    detail = {
      jobName = [{ prefix = "northstar-" }]
      state   = ["FAILED", "ERROR", "TIMEOUT"]
    }
  })
}

resource "aws_cloudwatch_event_target" "glue_failed_p3" {
  rule = aws_cloudwatch_event_rule.glue_failed.name
  arn  = aws_sns_topic.tier["p3"].arn
}

resource "aws_cloudwatch_metric_alarm" "glue_failed" {
  alarm_name          = "northstar-glue-job-failed"
  alarm_description   = "P3: a NorthStar Glue job ended FAILED, ERROR or TIMEOUT. Slack and ticket. Suppresses model-layer alerts."
  namespace           = "AWS/Events"
  metric_name         = "TriggeredRules"
  dimensions          = { RuleName = aws_cloudwatch_event_rule.glue_failed.name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

# ── A6 (P3) Model: drift detected by the Evidently job ──────────────────────
# No actions of its own: it notifies through the composite alarm below, which
# is suppressed while the pipeline is broken.
resource "aws_cloudwatch_metric_alarm" "drift" {
  alarm_name          = "northstar-drift-detected"
  alarm_description   = "P3: Evidently drift run reported at least one violation (PSI > 0.2 or KS p < 0.05). Notifies via northstar-model-layer-composite."
  namespace           = local.custom_ns
  metric_name         = "DriftDetected"
  dimensions          = local.custom_dims
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

# ── A7 (P4) Business: churn alert volume dropped > 30% vs 7-day average ─────
resource "aws_cloudwatch_metric_alarm" "volume_drop" {
  alarm_name          = "northstar-churn-volume-drop"
  alarm_description   = "P4: daily churn alert volume below 0.7 x its 7-day average (drop > 30 pct). Ticket. Notifies via northstar-model-layer-composite."
  namespace           = local.custom_ns
  metric_name         = "ChurnAlertVolumeVs7dAvg"
  dimensions          = local.custom_dims
  statistic           = "Minimum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0.7
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
}

# ── Suppression rule ────────────────────────────────────────────────────────
# While northstar-glue-job-failed is in ALARM, stale features make the model
# and business layers look drifted. One root-cause page, not three: the
# composite's actions are suppressed while the Glue alarm is in ALARM and for
# 2 hours after it clears (the re-run window).
resource "aws_cloudwatch_composite_alarm" "model_layer" {
  alarm_name        = "northstar-model-layer-composite"
  alarm_description = "P3: drift or churn-volume drop. Suppressed while northstar-glue-job-failed is in ALARM and for 2 h after."
  alarm_rule        = "ALARM(\"${aws_cloudwatch_metric_alarm.drift.alarm_name}\") OR ALARM(\"${aws_cloudwatch_metric_alarm.volume_drop.alarm_name}\")"
  alarm_actions     = [aws_sns_topic.tier["p3"].arn]

  actions_suppressor {
    alarm            = aws_cloudwatch_metric_alarm.glue_failed.alarm_name
    wait_period      = 120
    extension_period = 7200
  }
}
