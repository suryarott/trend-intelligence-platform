# No custom parameter group needed for pgvector: apps/api/migrations/
# versions/0001_initial.py already runs `CREATE EXTENSION IF NOT EXISTS
# vector` as part of `alembic upgrade head` — pgvector 0.5+ (bundled with
# RDS PostgreSQL 15.4+/16.x) doesn't need shared_preload_libraries the
# way some other extensions do, so the default parameter group is enough.

resource "aws_db_instance" "postgres" {
  identifier = "${var.project_name}-${var.environment}"

  engine         = "postgres"
  engine_version = var.postgres_engine_version
  instance_class = var.instance_class

  allocated_storage     = var.allocated_storage_gb
  max_allocated_storage = var.max_allocated_storage_gb
  storage_type          = "gp3"
  storage_encrypted     = true

  db_name  = "trend_intel"
  username = "postgres"
  port     = 5432

  # RDS generates and rotates the master password itself, stored in
  # Secrets Manager — nobody (including whoever runs `terraform apply`)
  # ever sees or types a plaintext master password. Retrieve it with:
  #   aws secretsmanager get-secret-value \
  #     --secret-id $(terraform output -raw master_user_secret_arn) \
  #     --query SecretString --output text
  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  publicly_accessible    = var.publicly_accessible

  multi_az                = var.multi_az
  backup_retention_period = var.backup_retention_days
  backup_window           = "07:00-08:00" # UTC, low-traffic window guess — revisit once there's real usage data
  maintenance_window      = "sun:08:30-sun:09:30"

  # Pilot-stage, not yet a real customer-facing deployment (see
  # docs/PILOT_RUNBOOK.md's own "no deployment target exists at all" —
  # this Terraform module is what closes that) — skip_final_snapshot=true
  # avoids an orphaned snapshot every time this gets torn down in testing.
  # Flip to false (and set final_snapshot_identifier) before this holds
  # any real client data.
  skip_final_snapshot        = true
  deletion_protection        = false
  copy_tags_to_snapshot      = true
  auto_minor_version_upgrade = true

  performance_insights_enabled = true

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}
