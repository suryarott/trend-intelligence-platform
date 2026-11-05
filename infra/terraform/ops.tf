# The pilot readiness report (docs/PILOT_READINESS_REPORT.md, 2026-10-25) found the app server disk had no snapshot (H6), so losing it
# lost the .env files (the app's keys live only there for the pilot). Its other finding here, container logs lost on a recreate (H4), is
# solved on the server instead: containers log to the system journal, kept 4 days (infra/journald-retention.conf, owner 2026-10-30).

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
