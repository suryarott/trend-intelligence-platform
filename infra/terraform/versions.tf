terraform {
  required_version = ">= 1.11"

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

  # State lives locally until the tfstate bucket (s3.tf) exists. Then
  # uncomment this block and run `terraform init -migrate-state` once
  # (README.md, "Moving state to S3"). use_lockfile is S3's own locking
  # (Terraform >= 1.11), so no DynamoDB table is needed. Backend blocks
  # can't use variables, hence the literal names.
  #
  # backend "s3" {
  #   bucket       = "nexsys-pilot-tfstate-875699231251"
  #   key          = "nexsys-pilot/terraform.tfstate"
  #   region       = "us-east-2"
  #   encrypt      = true
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.aws_region
}
