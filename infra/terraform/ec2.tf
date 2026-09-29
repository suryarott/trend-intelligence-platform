# Single-instance deployment for the "just the API" testing phase (2026-09-23)
# — deliberately the cheapest real deployment option, not a production
# architecture: one EC2 box runs api+worker+beat+redis via Docker Compose,
# talking to the RDS instance (rds.tf) already provisioned. No ALB, no
# ECR, no ElastiCache, no NAT Gateway — each of those is a real monthly
# cost this testing phase doesn't need yet. Revisit (ECS Fargate + ALB,
# per the options already discussed) once end-to-end testing here is done
# and this needs to survive real traffic/scaling.

resource "tls_private_key" "ec2" {
  algorithm = "RSA"
  rsa_bits  = 4096
}

resource "aws_key_pair" "ec2" {
  key_name   = "${var.project_name}-${var.environment}-ec2"
  public_key = tls_private_key.ec2.public_key_openssh
}

# Saved locally, gitignored (*.pem already covered by *.local.env? no —
# explicit pattern added in .gitignore) — this is the only copy; AWS
# never stores the private half.
resource "local_file" "ec2_private_key" {
  filename        = "${path.module}/${var.project_name}-${var.environment}-ec2.pem"
  content         = tls_private_key.ec2.private_key_pem
  file_permission = "0600"
}

data "aws_ami" "amazon_linux" {
  most_recent = true
  owners      = ["amazon"]

  # arm64 to match var.ec2_instance_type's default (t4g.small, Graviton)
  # — mismatching these two is a hard RunInstances error, hit for real
  # provisioning this (2026-09-23): AWS won't run an x86_64 AMI on an
  # arm64 instance type or vice versa.
  # "2023.*" excludes the ECS-optimized variant (al2023-ami-ecs-hvm-*),
  # which the old "al2023-ami-*" pattern picked and which runs an idle ECS
  # agent. The running box keeps its AMI (ignore_changes below).
  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-arm64"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_security_group" "ec2" {
  name        = "${var.project_name}-${var.environment}-ec2"
  description = "App server for ${var.project_name} ${var.environment}, SSH from admin_cidr_blocks only, API port open for testing"
  vpc_id      = data.aws_vpc.default.id

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

resource "aws_security_group_rule" "ec2_ssh_from_admin" {
  count             = length(var.admin_cidr_blocks) > 0 ? 1 : 0
  type              = "ingress"
  from_port         = 22
  to_port           = 22
  protocol          = "tcp"
  cidr_blocks       = var.admin_cidr_blocks
  security_group_id = aws_security_group.ec2.id
  description       = "SSH, admin_cidr_blocks only, never opened to 0.0.0.0/0"
}

# Plain-HTTP API port. Open to the world by default only to keep the
# existing testing endpoint working; once TLS is up (enable_tls below),
# set api_port_cidr_blocks = [] (or your own /32) so the API is reachable
# only over HTTPS. Creates no rule at all when the list is empty.
resource "aws_security_group_rule" "ec2_api_public" {
  count             = length(var.api_port_cidr_blocks) > 0 ? 1 : 0
  type              = "ingress"
  from_port         = 8000
  to_port           = 8000
  protocol          = "tcp"
  cidr_blocks       = var.api_port_cidr_blocks
  security_group_id = aws_security_group.ec2.id
  description       = "Plain-HTTP API port, close once TLS is enabled"
}

# The rule above gained `count`; keep the existing rule instead of
# destroying and recreating it.
moved {
  from = aws_security_group_rule.ec2_api_public
  to   = aws_security_group_rule.ec2_api_public[0]
}

# HTTPS via the Caddy container in infra/docker-compose.aws.yml (profile
# "tls"), which gets and renews a free Let's Encrypt certificate itself —
# no ALB (~$16-20/month) needed for a single box. Port 80 is required for
# the ACME HTTP-01 challenge and for redirecting http -> https.
resource "aws_security_group_rule" "ec2_http" {
  count             = var.enable_tls ? 1 : 0
  type              = "ingress"
  from_port         = 80
  to_port           = 80
  protocol          = "tcp"
  cidr_blocks       = ["0.0.0.0/0"]
  security_group_id = aws_security_group.ec2.id
  description       = "HTTP, ACME challenge and redirect to HTTPS"
}

resource "aws_security_group_rule" "ec2_https" {
  count             = var.enable_tls ? 1 : 0
  type              = "ingress"
  from_port         = 443
  to_port           = 443
  protocol          = "tcp"
  cidr_blocks       = ["0.0.0.0/0"]
  security_group_id = aws_security_group.ec2.id
  description       = "HTTPS, Caddy reverse proxy to the API"
}

resource "aws_security_group_rule" "ec2_egress_all" {
  type              = "egress"
  from_port         = 0
  to_port           = 0
  protocol          = "-1"
  cidr_blocks       = ["0.0.0.0/0"]
  security_group_id = aws_security_group.ec2.id
  description       = "Outbound to RDS, ECR-less docker pulls, OpenRouter/DataForSEO/etc APIs"
}

# rds.tf's own security group already allows anything inside the default
# VPC's CIDR on 5432 (network.tf's postgres_from_vpc rule) — this
# instance needs no separate grant to reach the database, only to exist
# in the same VPC, which it does by default (no explicit vpc/subnet
# argument needed below beyond the AMI's own default-subnet placement).

resource "aws_instance" "app" {
  ami                    = data.aws_ami.amazon_linux.id
  instance_type          = var.ec2_instance_type
  key_name               = aws_key_pair.ec2.key_name
  vpc_security_group_ids = [aws_security_group.ec2.id]
  # Write-only access to the raw data bucket (s3.tf). Attached in place.
  iam_instance_profile = aws_iam_instance_profile.app.name

  # Public subnet + a public IP, same NAT-Gateway-avoidance reasoning as
  # network.tf's own comment: this box needs outbound internet (pulling
  # Docker images, calling OpenRouter/DataForSEO) and a NAT Gateway to
  # give a private-subnet instance that same access costs ~$32/month
  # sitting idle for no benefit over just placing it in a public subnet
  # directly, for a single testing-phase box.
  subnet_id                   = data.aws_subnets.default.ids[0]
  associate_public_ip_address = true

  root_block_device {
    # 30GB minimum — the arm64 AL2023 AMI's own base snapshot requires it
    # (hit for real provisioning this: 20GB was rejected outright).
    volume_size = 30
    volume_type = "gp3"
  }

  # Docker + Compose plugin only — no app code, no secrets, nothing
  # cloned here. Deliberately minimal/idempotent; the actual app
  # deployment (clone, .env, docker compose up) happens over SSH after
  # boot, not baked into user_data, so it can be re-run/iterated on
  # without replacing the instance.
  user_data = <<-EOF
    #!/bin/bash
    dnf update -y
    dnf install -y docker git
    systemctl enable docker
    systemctl start docker
    usermod -aG docker ec2-user
    # -aarch64, not -x86_64 — must match var.ec2_instance_type's
    # architecture (t4g.small = Graviton/arm64), same mismatch class as
    # the AMI filter above. Hit for real: the instance booted fine with
    # an x86_64 binary silently present, only failed with "Exec format
    # error" the first time docker-compose actually ran.
    curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-aarch64 -o /usr/local/bin/docker-compose
    chmod +x /usr/local/bin/docker-compose
    # AL2023's own `docker` package doesn't bundle the buildx plugin (no
    # docker-buildx-plugin dnf package exists on this AMI either) — the
    # docker-compose v2 binary above requires it for `compose build`,
    # confirmed live: "compose build requires buildx 0.17.0 or later"
    # with no plugin installed at all. Installed manually, not via dnf.
    mkdir -p /usr/local/lib/docker/cli-plugins
    curl -SL https://github.com/docker/buildx/releases/download/v0.37.1/buildx-v0.37.1.linux-arm64 -o /usr/local/lib/docker/cli-plugins/docker-buildx
    chmod +x /usr/local/lib/docker/cli-plugins/docker-buildx
    # 2 GB swap: headroom for a memory spike (the full stack uses ~3.2 GB
    # of a t4g.medium's 4 GB). The running box got this by hand (README).
    dd if=/dev/zero of=/swapfile bs=1M count=2048
    chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
    echo '/swapfile swap swap defaults 0 0' >> /etc/fstab
  EOF

  tags = {
    Project     = var.project_name
    Environment = var.environment
    Name        = "${var.project_name}-${var.environment}-app"
  }

  # The AMI lookup above is `most_recent`, so every new Amazon Linux
  # release changed `ami` and made the next `terraform apply` REPLACE this
  # instance — wiping the deployed app, its .env files and local Redis
  # (found in a read-only plan, 2026-09-27). Patch the OS in place
  # (`sudo dnf upgrade`) instead; to rebuild on a new AMI deliberately,
  # use `terraform apply -replace=aws_instance.app`.
  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

resource "aws_eip" "app" {
  instance = aws_instance.app.id
  domain   = "vpc"

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}
