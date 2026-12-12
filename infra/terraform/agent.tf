# Memory and disk alarms for the app server. CloudWatch can't see inside the server, so AWS's CloudWatch agent reports
# them. 12-12: about 1 GB available out of 8 GB, with 0.9 GB of swap in use, and nothing would have warned us.
# Systems Manager installs and configures the agent (the instance already has SSM), so there's nothing to run by hand.
# Cost: 2 custom metrics + 2 alarms, about $0.80/mo.

resource "aws_iam_role_policy_attachment" "app_cloudwatch_agent" {
  role       = aws_iam_role.app.name
  policy_arn = "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
}

resource "aws_ssm_parameter" "cloudwatch_agent_config" {
  name = "/${var.project_name}/cloudwatch-agent"
  type = "String"
  # Only the two numbers the alarms need, rolled up to InstanceId so the alarm dimensions are stable.
  value = jsonencode({
    agent = { metrics_collection_interval = 60 }
    metrics = {
      append_dimensions      = { InstanceId = "$${aws:InstanceId}" }
      aggregation_dimensions = [["InstanceId"]]
      metrics_collected = {
        mem  = { measurement = ["mem_used_percent"] }
        disk = { measurement = ["used_percent"], resources = ["/"], drop_device = true }
      }
    }
  })
}

resource "aws_ssm_association" "cloudwatch_agent_install" {
  name = "AWS-ConfigureAWSPackage"
  parameters = {
    action = "Install"
    name   = "AmazonCloudWatchAgent"
  }
  targets {
    key    = "InstanceIds"
    values = [aws_instance.app.id]
  }
}

resource "aws_ssm_association" "cloudwatch_agent_configure" {
  name = "AmazonCloudWatch-ManageAgent"
  parameters = {
    action                        = "configure"
    mode                          = "ec2"
    optionalConfigurationSource   = "ssm"
    optionalConfigurationLocation = aws_ssm_parameter.cloudwatch_agent_config.name
    optionalRestart               = "yes"
  }
  targets {
    key    = "InstanceIds"
    values = [aws_instance.app.id]
  }
  depends_on = [aws_ssm_association.cloudwatch_agent_install, aws_iam_role_policy_attachment.app_cloudwatch_agent]
}

resource "aws_cloudwatch_metric_alarm" "ec2_memory" {
  alarm_name          = "${var.project_name}-ec2-memory-high"
  alarm_description   = "The app server has used over 90% of its memory for 15 minutes. Containers are at risk of being killed."
  namespace           = "CWAgent"
  metric_name         = "mem_used_percent"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = 90
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching" # the status-check alarm covers a server that stops reporting
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "ec2_disk" {
  alarm_name          = "${var.project_name}-ec2-disk-high"
  alarm_description   = "The app server's root disk is over 85% full. Deploys, image pulls and container logs start failing when it fills."
  namespace           = "CWAgent"
  metric_name         = "disk_used_percent"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}
