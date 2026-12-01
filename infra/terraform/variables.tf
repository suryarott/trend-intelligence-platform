variable "aws_region" {
  description = "AWS region — matches the account's console region (Ohio) seen when this was set up."
  type        = string
  default     = "us-east-2"
}

variable "project_name" {
  description = "Prefix for every resource name/tag this module creates."
  type        = string
  default     = "nexsys"
}

variable "environment" {
  description = "Short environment tag (pilot/staging/prod) — kept separate from project_name so multiple environments can share one AWS account without name collisions."
  type        = string
  default     = "pilot"
}

# --- Engine ------------------------------------------------------------------

variable "postgres_engine_version" {
  description = <<-EOT
    RDS PostgreSQL engine version. Must be 15.4+ for pgvector support
    (this app's own postgres image is pgvector/pgvector:pg16 — see
    infra/docker-compose.yml). Verify this version is still offered
    before applying:
      aws rds describe-db-engine-versions --engine postgres \
        --query "DBEngineVersions[].EngineVersion" --output table
    AWS deprecates old minor versions on its own schedule — this default
    is a point-in-time pick, not something to trust blindly months later.
  EOT
  type        = string
  default     = "16.15"
}

variable "instance_class" {
  description = "db.t4g.micro (ARM Graviton, cheapest general-purpose class) — sized for pilot-scale load, not the NFR load test's 5,000-trend target (README's own §37 NFR pass note: waived pending a real deployment). Resize once real usage data exists."
  type        = string
  default     = "db.t4g.micro"
}

variable "allocated_storage_gb" {
  description = "Initial storage in GB. gp3 storage autoscales up to max_allocated_storage_gb, so this only needs to cover day-one data, not a guess at year-one volume."
  type        = number
  default     = 20
}

variable "max_allocated_storage_gb" {
  description = "RDS storage autoscaling ceiling — prevents a runaway query/import from silently costing far more than expected, while not requiring a manual resize for normal growth."
  type        = number
  default     = 100
}

variable "multi_az" {
  description = "False by default — doubles cost for a standby replica this pilot-stage deployment doesn't need yet (docs/PILOT_RUNBOOK.md's own 99.5% availability target is explicitly waived pending a real deployment). Flip to true before a real paying pilot depends on uptime."
  type        = bool
  default     = false
}

variable "backup_retention_days" {
  description = "Automated backup retention — this closes the 'no daily backup/PITR' gap flagged in docs/PILOT_RUNBOOK.md's Known Gaps. 7 days is a reasonable pilot default; 0 would disable backups entirely."
  type        = number
  default     = 7
}

# --- Networking / access -------------------------------------------------------

variable "admin_cidr_blocks" {
  description = <<-EOT
    CIDR blocks allowed to reach Postgres (5432) directly, IN ADDITION to
    the default VPC's own CIDR (so anything deployed inside the VPC —
    the eventual app compute layer — always has access regardless of
    this list). Empty by default: the database starts reachable only
    from inside the VPC, nothing from the public internet.

    Set this to your own IP (e.g. ["203.0.113.4/32"]) ONLY for the
    one-time bootstrap step of running `alembic upgrade head` against
    this database from your laptop, then remove it and re-apply — this
    is meant to be temporary access, not a standing hole in the security
    group. Find your IP with `curl -s https://checkip.amazonaws.com`.
  EOT
  type        = list(string)
  default     = []
}

variable "ec2_instance_type" {
  description = <<-EOT
    Instance size for the single-box "just the API" testing deployment
    (ec2.tf) — api+worker+beat+redis all run here via Docker Compose.
    t4g.small (2GB RAM, ARM Graviton) chosen over t4g.micro (1GB): the
    Celery worker alone loads the local sentence-transformers embedding
    model, which measured ~2.8GB resident on its own during local
    testing (2026-09-22 session) — 1GB would OOM before the app even
    finishes starting up. Not sized for real production load, only for
    getting a real reachable deployment up during end-to-end testing.
    2026-09-28: t4g.medium (4GB, ~+$12/month) so the ingestion and
    forecasting engines run on the same box. Measured locally: worker
    ~2.0GB, api ~0.4GB, beat ~0.35GB, each engine ~0.2GB, ~3.2GB total.
    2026-10-28: t4g.large (8GB, ~+$25/month) for the India copy beside the US
    one (docker-compose.india.yml): the server used 2.8 of 3.8GB, and a
    second worker loads its own embedding model (docs/INDIA_DEPLOY.md).
    Changing this stops and starts the instance (a few minutes of
    downtime); the Elastic IP and disk are kept.
  EOT
  type        = string
  default     = "t4g.large"
}

variable "publicly_accessible" {
  description = "Whether RDS gets a public IP at all. Must be true for admin_cidr_blocks to matter (the security group alone doesn't grant a public IP) — same temporary-bootstrap-only caveat applies. False once the app's own compute layer lives in this VPC."
  type        = bool
  default     = false
}

# --- Hardening (2026-09-27, project review) ------------------------------------

variable "rds_deletion_protection" {
  description = "Blocks deleting the RDS instance (console, CLI or terraform destroy) until this is set false and applied. On by default; set false only for a throwaway test environment."
  type        = bool
  default     = true
}

variable "rds_skip_final_snapshot" {
  description = "false (default) = RDS takes a final snapshot named <project>-<env>-final if the instance is ever deleted. true only for throwaway test environments."
  type        = bool
  default     = false
}

variable "enable_tls" {
  description = "Open ports 80/443 for the Caddy TLS proxy (docker-compose.aws.yml profile 'tls'). Needs a DNS A record for API_DOMAIN pointing at the app server's Elastic IP before Caddy can get a certificate."
  type        = bool
  default     = false
}

variable "api_port_cidr_blocks" {
  description = "Who may reach the plain-HTTP API port 8000. Defaults to everyone so the current testing endpoint keeps working; set [] once enable_tls is on and HTTPS works."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "github_repo" {
  description = "owner/name of the GitHub repository whose main branch may deploy (github_deploy.tf)."
  type        = string
  default     = "suryarott/trend-intelligence-platform"
}
