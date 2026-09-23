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
