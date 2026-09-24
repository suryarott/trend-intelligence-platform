terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.0"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.0"
    }
  }

  # Local state to start — this is the very first piece of real
  # infrastructure this project has (see docs/PILOT_RUNBOOK.md's own
  # "no deployment target exists at all" gap). Move to an S3 backend
  # (with DynamoDB state locking) before more than one person ever runs
  # `terraform apply` against this, or state gets clobbered.
  #
  # backend "s3" {
  #   bucket         = "nexsys-terraform-state"
  #   key            = "rds/terraform.tfstate"
  #   region         = "us-east-2"
  #   dynamodb_table = "nexsys-terraform-locks"
  #   encrypt        = true
  # }
}

provider "aws" {
  region = var.aws_region
}
