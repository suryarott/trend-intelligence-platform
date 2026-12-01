# Alarms: nobody would otherwise be told if the server or the database fell over.
# (2026-10-04 audit: the account had no CloudWatch alarms at all.)
#
# Alerts go to an SNS topic. Set `alarm_email` in terraform.tfvars to be emailed: AWS sends a
# confirmation mail to that address once, and nothing arrives until you click it. With the
# variable empty the alarms still exist (visible in the console) but notify no one.
#
# Not covered here, because CloudWatch cannot see inside the server without its agent: disk space
# and memory of the EC2 box. The compose file caps container logs and deploy.sh removes old images
# so the disk does not fill; an agent-based alarm is the next step if that proves not to be enough.

variable "alarm_email" {
  description = "Email address that receives alarm notifications. Empty = alarms exist but notify no one."
  type        = string
  default     = ""
}

resource "aws_sns_topic" "alerts" {
  name = "${var.project_name}-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

locals {
  alarm_actions = [aws_sns_topic.alerts.arn]
  db_dimensions = { DBInstanceIdentifier = aws_db_instance.postgres.identifier }
}

# --- The app server -------------------------------------------------------------

# Fails when AWS reports the instance or its host as unhealthy (a hung or dead server).
resource "aws_cloudwatch_metric_alarm" "ec2_status_check" {
  alarm_name          = "${var.project_name}-ec2-status-check-failed"
  alarm_description   = "The app server failed an AWS status check for 2 minutes. Every container is down."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "breaching" # a server that stops reporting is down
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "ec2_cpu" {
  alarm_name          = "${var.project_name}-ec2-cpu-high"
  alarm_description   = "The app server's CPU has been above 90% for 30 minutes (a stuck job or runaway collector)."
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 6
  threshold           = 90
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

# --- The database ---------------------------------------------------------------

resource "aws_cloudwatch_metric_alarm" "rds_free_storage" {
  alarm_name          = "${var.project_name}-rds-free-storage-low"
  alarm_description   = "Less than 4 GB of database storage is free (storage autoscaling should add space, this says it is not keeping up)."
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  dimensions          = local.db_dimensions
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 2
  threshold           = 4 * 1024 * 1024 * 1024
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

# On the 1 GB instance free memory normally sits at 45–90 MB (Postgres keeps most of it as cache),
# so 64 MB flapped dozens of times a day. 32 MB is "really close to swapping hard".
resource "aws_cloudwatch_metric_alarm" "rds_memory" {
  alarm_name          = "${var.project_name}-rds-freeable-memory-low"
  alarm_description   = "The database has under 32 MB of free memory for 15 minutes. Consider a larger instance class."
  namespace           = "AWS/RDS"
  metric_name         = "FreeableMemory"
  dimensions          = local.db_dimensions
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = 32 * 1024 * 1024
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "rds_cpu" {
  alarm_name          = "${var.project_name}-rds-cpu-high"
  alarm_description   = "The database CPU has been above 80% for 30 minutes."
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
  dimensions          = local.db_dimensions
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 6
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

# A small burstable instance throttles hard once its CPU credits run out.
resource "aws_cloudwatch_metric_alarm" "rds_cpu_credits" {
  alarm_name          = "${var.project_name}-rds-cpu-credits-low"
  alarm_description   = "The database is nearly out of CPU credits; it will be throttled. Consider a larger instance class."
  namespace           = "AWS/RDS"
  metric_name         = "CPUCreditBalance"
  dimensions          = local.db_dimensions
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 3
  threshold           = 30
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "rds_connections" {
  alarm_name          = "${var.project_name}-rds-connections-high"
  alarm_description   = "More than 70 open database connections (a micro instance allows about 100): a connection leak."
  namespace           = "AWS/RDS"
  metric_name         = "DatabaseConnections"
  dimensions          = local.db_dimensions
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 2
  threshold           = 70
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}
