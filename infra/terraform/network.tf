# Reuses the account's default VPC/subnets rather than creating a
# dedicated one — this is the project's first-ever piece of AWS
# infrastructure, and a custom VPC's usual companion (a NAT gateway, for
# private-subnet outbound internet) costs ~$32/month sitting idle for no
# benefit RDS actually needs (RDS doesn't need outbound internet access
# itself). Revisit once a real compute layer (ECS/EC2) needs its own
# private subnets + NAT for outbound calls to DataForSEO/OpenRouter/etc.

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# RDS requires a DB subnet group spanning >=2 AZs even for a single-AZ
# instance (Multi-AZ failover target reservation) — the default VPC
# already has a subnet per AZ in the region, so this just references them.
resource "aws_db_subnet_group" "this" {
  name       = "${var.project_name}-${var.environment}-db-subnets"
  subnet_ids = data.aws_subnets.default.ids

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

resource "aws_security_group" "rds" {
  name        = "${var.project_name}-${var.environment}-rds"
  description = "Postgres access for ${var.project_name} ${var.environment}, VPC-internal by default, see admin_cidr_blocks for temporary external access"
  vpc_id      = data.aws_vpc.default.id

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

# Anything inside the default VPC can always reach the database —
# this is where the app's eventual compute layer (ECS/EC2 in this same
# VPC) gets access, with no further security group change needed once
# it exists.
resource "aws_security_group_rule" "postgres_from_vpc" {
  type              = "ingress"
  from_port         = 5432
  to_port           = 5432
  protocol          = "tcp"
  cidr_blocks       = [data.aws_vpc.default.cidr_block]
  security_group_id = aws_security_group.rds.id
  description       = "Postgres from anywhere inside the default VPC"
}

# Temporary/bootstrap access only — see variables.tf's admin_cidr_blocks
# docstring. Skipped entirely (creates zero rules) when the list is empty,
# which is the default and the state this should return to after initial
# migration setup.
resource "aws_security_group_rule" "postgres_from_admin_cidrs" {
  count             = length(var.admin_cidr_blocks) > 0 ? 1 : 0
  type              = "ingress"
  from_port         = 5432
  to_port           = 5432
  protocol          = "tcp"
  cidr_blocks       = var.admin_cidr_blocks
  security_group_id = aws_security_group.rds.id
  description       = "Temporary bootstrap access (admin_cidr_blocks), remove once migrations have run"
}

resource "aws_security_group_rule" "egress_all" {
  type              = "egress"
  from_port         = 0
  to_port           = 0
  protocol          = "-1"
  cidr_blocks       = ["0.0.0.0/0"]
  security_group_id = aws_security_group.rds.id
  description       = "Default allow-all egress, RDS does not initiate outbound connections that matter here"
}
