# One forward proxy for the scraping service (apps/scraping-service): Squid on a t4g.nano with its own Elastic IP, so the service's
# requests leave from this address and not the app server's. Reachable only from the app server on 3128 and only with the password.
# Cost per proxy: about $8 a month (instance $3, public IPv4 $3.65, disk) plus $0.09 per GB it sends out.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

variable "name" {
  type = string
}

variable "allowed_cidr" {
  description = "The only address allowed to use the proxy: the app server's Elastic IP, as a /32."
  type        = string
}

variable "username" {
  type    = string
  default = "scraper"
}

variable "password" {
  type      = string
  sensitive = true
}

variable "tags" {
  type    = map(string)
  default = {}
}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# The same image family as the app server (ec2.tf): Amazon Linux 2023, arm64 for the t4g type, not the ECS variant.
data "aws_ami" "amazon_linux" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-arm64"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_security_group" "proxy" {
  name_prefix = "${var.name}-"
  description = "Scraping proxy: Squid on 3128 from the app server only"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "the app server"
    from_port   = 3128
    to_port     = 3128
    protocol    = "tcp"
    cidr_blocks = [var.allowed_cidr]
  }

  egress {
    description = "the sites being fetched"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = merge(var.tags, { Name = var.name })

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_instance" "proxy" {
  ami                         = data.aws_ami.amazon_linux.id
  instance_type               = "t4g.nano"
  subnet_id                   = data.aws_subnets.default.ids[0]
  vpc_security_group_ids      = [aws_security_group.proxy.id]
  associate_public_ip_address = true

  # The proxy never needs the metadata service: tokens required and one hop, so nothing behind it can reach credentials.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type = "gp3"
    encrypted   = true
  }

  # Squid with basic auth. It only fetches http and https, never the metadata address or a private network, and passes no client
  # address on. Nothing is logged: the proxy keeps no record of what was fetched.
  user_data = <<-EOF
    #!/bin/bash
    set -e
    # A t4g.nano has 0.5 GB: dnf's package metadata alone got the install killed (found 2026-10-13), so swap comes first.
    dd if=/dev/zero of=/swapfile bs=1M count=1024
    chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
    echo '/swapfile swap swap defaults 0 0' >> /etc/fstab
    dnf install -y squid httpd-tools
    htpasswd -bc /etc/squid/passwd '${var.username}' '${var.password}'
    chown root:squid /etc/squid/passwd && chmod 640 /etc/squid/passwd
    HELPER=$(ls /usr/lib*/squid/basic_ncsa_auth | head -1)
    cat > /etc/squid/squid.conf <<CONF
    http_port 3128
    auth_param basic program $HELPER /etc/squid/passwd
    auth_param basic realm scraping-proxy
    auth_param basic children 5
    acl authed proxy_auth REQUIRED
    acl web_ports port 80 443
    acl tls_port port 443
    acl tunnel method CONNECT
    acl metadata dst 169.254.0.0/16
    acl private dst 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8
    http_access deny !web_ports
    http_access deny tunnel !tls_port
    http_access deny metadata
    http_access deny private
    http_access allow authed
    http_access deny all
    forwarded_for delete
    via off
    cache deny all
    access_log none
    dns_v4_first on
    CONF
    systemctl enable --now squid
  EOF

  tags = merge(var.tags, { Name = var.name })

  # A newer Amazon Linux image must not replace a running proxy (same reason as the app server in ec2.tf).
  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

resource "aws_eip" "proxy" {
  instance = aws_instance.proxy.id
  domain   = "vpc"
  tags     = merge(var.tags, { Name = var.name })
}

output "public_ip" {
  value = aws_eip.proxy.public_ip
}
