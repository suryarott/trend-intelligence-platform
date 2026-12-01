output "db_endpoint" {
  description = "Host:port to put in DATABASE_URL/DATABASE_URL_ADMIN/DATABASE_URL_PLATFORM_ADMIN."
  value       = aws_db_instance.postgres.endpoint
}

output "db_address" {
  description = "Host only, no port."
  value       = aws_db_instance.postgres.address
}

output "db_port" {
  value = aws_db_instance.postgres.port
}

output "db_name" {
  value = aws_db_instance.postgres.db_name
}

output "master_username" {
  value = aws_db_instance.postgres.username
}

output "master_user_secret_arn" {
  description = "Secrets Manager ARN holding the RDS-generated master password. See rds.tf's own comment for the retrieval command."
  value       = aws_db_instance.postgres.master_user_secret[0].secret_arn
}

output "security_group_id" {
  value = aws_security_group.rds.id
}

output "app_server_public_ip" {
  description = "Elastic IP of the app server (ec2.tf) — SSH here. API at http://<this>:8000 (while api_port_cidr_blocks allows it), or https://<API_DOMAIN> once enable_tls is on and DNS points here."
  value       = aws_eip.app.public_ip
}

output "app_server_ssh_key_path" {
  description = "Local path to the SSH private key for the app server. Gitignored — the only copy AWS doesn't also hold in Terraform state."
  value       = local_file.ec2_private_key.filename
}

output "raw_archive_bucket" {
  description = "Put in infra/.env as RAW_ARCHIVE_BUCKET on the app server."
  value       = aws_s3_bucket.raw.bucket
}

output "github_deploy_role_arn" {
  description = "The role .github/workflows/deploy.yml assumes (github_deploy.tf); the workflow names it literally."
  value       = aws_iam_role.github_deploy.arn
}

output "app_instance_id" {
  description = "The app server; .github/workflows/deploy.yml names it literally as APP_INSTANCE_ID."
  value       = aws_instance.app.id
}
