# Two things the pilot readiness report (docs/PILOT_READINESS_REPORT.md, 2026-10-25) found missing on the app server:
#   H6  the server disk had no snapshot, so losing it lost the .env files (the app's keys live only there for the pilot);
#   H4  container logs vanished whenever a container was recreated.

# --- weekly snapshot of the app server's disk (Data Lifecycle Manager) ---------------------------------------------------------

resource "aws_iam_role" "dlm" {
  name = "${var.project_name}-${var.environment}-dlm"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "dlm.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "dlm" {
  role       = aws_iam_role.dlm.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

# Sundays 04:00 UTC (a quiet hour: no collector runs then), the last 4 kept. The instance is picked by its Name tag (ec2.tf).
resource "aws_dlm_lifecycle_policy" "app_disk" {
  description        = "${var.project_name}-${var.environment} app server disk weekly keep 4" # DLM allows letters, digits, space, _ and - only
  execution_role_arn = aws_iam_role.dlm.arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["INSTANCE"]
    target_tags = {
      Name = "${var.project_name}-${var.environment}-app"
    }

    schedule {
      name = "weekly"
      create_rule {
        cron_expression = "cron(0 4 ? * SUN *)"
      }
      retain_rule {
        count = 4
      }
      copy_tags = true
    }
  }

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

# --- container logs in CloudWatch ----------------------------------------------------------------------------------------------

# infra/docker-compose.aws.yml sends every container's log here (the awslogs driver, one stream per container). 30 days kept.
resource "aws_cloudwatch_log_group" "app" {
  name              = "/${var.project_name}/${var.environment}/containers"
  retention_in_days = 30

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

# The Docker daemon on the server writes the streams with the instance role (s3.tf). Only this log group.
resource "aws_iam_role_policy" "app_container_logs" {
  name = "container-logs-write"
  role = aws_iam_role.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
      Resource = ["${aws_cloudwatch_log_group.app.arn}", "${aws_cloudwatch_log_group.app.arn}:*"]
    }]
  })
}

output "container_log_group" {
  value = aws_cloudwatch_log_group.app.name
}
