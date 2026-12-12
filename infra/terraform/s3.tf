# Raw data archive (2026-09-28). Every API response the app fetches is
# written here untouched (apps/*/app/raw_archive.py); RDS keeps client
# data, derived results and a short working copy of signals. New buckets
# are encrypted (SSE-S3) and have ACLs disabled by default, so neither is
# repeated here.

data "aws_caller_identity" "current" {}

resource "aws_s3_bucket" "raw" {
  # Account id suffix: bucket names are global across all AWS accounts.
  bucket = "${var.project_name}-${var.environment}-raw-${data.aws_caller_identity.current.account_id}"

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

resource "aws_s3_bucket_public_access_block" "raw" {
  bucket                  = aws_s3_bucket.raw.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Guards against accidental overwrite/delete; old versions are dropped
# after 30 days so this doesn't quietly double storage.
resource "aws_s3_bucket_versioning" "raw" {
  bucket = aws_s3_bucket.raw.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "raw" {
  bucket = aws_s3_bucket.raw.id

  rule {
    id     = "cheaper-after-90-days"
    status = "Enabled"
    # Standard-IA bills small objects as 128 KB, so only move bigger ones.
    filter {
      object_size_greater_than = 131072
    }
    transition {
      days          = 90
      storage_class = "STANDARD_IA"
    }
  }

  # The product scraper's nightly SQLite backup (scrape/_backup/dt=<day>/scraper.db.gz, about 60 MB each): keep 30 days.
  # Restore checked 2026-12-12 (integrity ok, 482,112 readings).
  rule {
    id     = "expire-scraper-backups"
    status = "Enabled"
    filter {
      prefix = "scrape/_backup/"
    }
    expiration {
      days = 30
    }
  }

  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

# The app server's identity. It can add objects to this bucket and do
# nothing else: no reads, no deletes, no other AWS service. Containers
# reach it through the instance metadata service (IMDSv2, hop limit 2).
resource "aws_iam_role" "app" {
  name = "${var.project_name}-${var.environment}-app"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "app_raw_archive_write" {
  name = "raw-archive-write"
  role = aws_iam_role.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "s3:PutObject"
      Resource = "${aws_s3_bucket.raw.arn}/*"
    }]
  })
}

# The one read the app server does: the product scraper's daily feed under scrape/ (apps/ingestion-engine
# app/connectors/scrape_feed.py). Read-only and only that prefix: the rest of the bucket stays write-only for
# the app. ListBucket (limited to scrape/) makes a missing day answer "not found" instead of "access denied".
resource "aws_iam_role_policy" "app_scrape_feed_read" {
  name = "scrape-feed-read"
  role = aws_iam_role.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.raw.arn}/scrape/*"
      },
      {
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.raw.arn
        Condition = { StringLike = { "s3:prefix" = ["scrape/*"] } }
      },
    ]
  })
}

resource "aws_iam_instance_profile" "app" {
  name = "${var.project_name}-${var.environment}-app"
  role = aws_iam_role.app.name
}

# Terraform's own state (the backend block in versions.tf). Separate from
# the raw bucket on purpose: the app server can write to that one, and
# state holds secrets (the server's SSH key, DB details). Versioned so a
# bad apply can be rolled back to the previous state file.
resource "aws_s3_bucket" "tfstate" {
  bucket = "${var.project_name}-${var.environment}-tfstate-${data.aws_caller_identity.current.account_id}"

  # Deleting this would lose track of every resource here.
  lifecycle {
    prevent_destroy = true
  }

  tags = {
    Project     = var.project_name
    Environment = var.environment
  }
}

resource "aws_s3_bucket_public_access_block" "tfstate" {
  bucket                  = aws_s3_bucket.tfstate.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id
  versioning_configuration {
    status = "Enabled"
  }
}

# Lets the migrate container read the CURRENT RDS master password at run
# time (apps/api/app/config.py::migration_database_url). RDS rotates it
# every 7 days, and a copy in infra/.env broke migrations on 2026-09-30.
# This replaces that copy, so the password no longer sits on disk or in
# the api container's environment. This one secret only.
resource "aws_iam_role_policy" "app_master_secret_read" {
  name = "rds-master-secret-read"
  role = aws_iam_role.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "secretsmanager:GetSecretValue"
      Resource = aws_db_instance.postgres.master_user_secret[0].secret_arn
    }]
  })
}

# Session Manager: a shell on the server through AWS, with no SSH, no key
# file and no IP allow-list. A rotating VPN address locked us out of SSH
# repeatedly. Once it works, admin_cidr_blocks goes empty and port 22 closes.
resource "aws_iam_role_policy_attachment" "app_ssm" {
  role       = aws_iam_role.app.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
