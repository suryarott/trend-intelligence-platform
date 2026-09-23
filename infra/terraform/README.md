# RDS PostgreSQL — Terraform

Provisions the first piece of real (non-docker-compose) infrastructure
for this project: an RDS PostgreSQL instance with pgvector support,
sized and networked for a pilot-stage deployment (see each variable's
own comment in `variables.tf` for the reasoning behind every default).

Reuses the AWS account's default VPC/subnets rather than creating a
dedicated one (see `network.tf`'s own comment on why) — this is meant to
be simple to stand up today, not a complete production network design.

## Before you run this

Nothing here can be applied without AWS credentials Terraform can use
locally — the AWS Console session in your browser doesn't give Terraform
(or Claude) any access to your account.

1. **Install the AWS CLI and Terraform** (Windows, via winget):
   ```powershell
   winget install Amazon.AWSCLI
   winget install Hashicorp.Terraform
   ```

2. **Create an IAM user for Terraform** (don't use root credentials):
   - AWS Console → IAM → Users → Create user → e.g. `terraform-cli`
   - Attach a policy scoped to what this module needs: `AmazonRDSFullAccess`,
     `AmazonVPCReadOnlyAccess`, and `SecretsManagerReadWrite` cover it for
     now — tighten to a custom least-privilege policy once this is more
     than a one-off setup.
   - Security credentials tab → Create access key → "Command Line
     Interface (CLI)" use case → save the Access Key ID and Secret Access
     Key (shown once).

3. **Configure the CLI with that key**:
   ```powershell
   aws configure
   # AWS Access Key ID: <paste>
   # AWS Secret Access Key: <paste>
   # Default region name: us-east-2
   # Default output format: json
   ```
   This writes to `~/.aws/credentials` on your machine, not into this
   repo — never commit an access key.

## Running it

```powershell
cd infra/terraform
terraform init
terraform plan    # review what it would create — this is the moment to catch a mistake, before anything is billed
terraform apply
```

`apply` creates a real, billed RDS instance (db.t4g.micro, single-AZ,
~$12-15/month — small against your $100 free-tier credit, but real).
Nothing here should be applied without you having reviewed the plan
output first.

## After it's up

1. **Retrieve the master password** (RDS generated it; nobody typed one):
   ```powershell
   aws secretsmanager get-secret-value `
     --secret-id $(terraform output -raw master_user_secret_arn) `
     --query SecretString --output text
   ```
   This returns JSON like `{"username":"postgres","password":"..."}`.

2. **Temporarily open access** to run migrations from your laptop — edit
   `terraform.tfvars`:
   ```hcl
   publicly_accessible = true
   admin_cidr_blocks    = ["YOUR_IP/32"]
   ```
   then `terraform apply` again. Find your IP with
   `curl -s https://checkip.amazonaws.com`.

3. **Run this repo's own migrations** against the new endpoint — they
   already create the `vector` extension, every table, RLS policy, and
   the four app-level DB roles (`app_user`/`app_admin`/`app_ingestion`/
   `app_forecasting`):
   ```powershell
   $env:DATABASE_URL_ADMIN = "postgresql+asyncpg://postgres:<password>@$(terraform output -raw db_endpoint)/trend_intel"
   cd ../../apps/api
   python -m alembic upgrade head
   ```

4. **Rotate the 4 app-level role passwords before this holds any real
   client data.** Migrations `0001_initial.py`, `0013_admin.py`,
   `0017_ingestion_engine.py`, and `0024_forecasting_engine.py` each
   hardcode a role's password (`app_user_local_pw`, etc. — every one
   explicitly commented "local-dev-only"). Fixed via a follow-up
   migration (`0032_rotate_role_passwords.py`) rather than editing those
   in place (applied migrations are immutable in this codebase, same
   convention as `scoring_rules`/BR-018). It's a no-op unless you set
   the matching environment variable before running `alembic upgrade
   head` against a real database:

   ```powershell
   $env:APP_USER_DB_PASSWORD = "<generate a real secret>"
   $env:APP_ADMIN_DB_PASSWORD = "<generate a real secret>"
   $env:APP_INGESTION_DB_PASSWORD = "<generate a real secret>"
   $env:APP_FORECASTING_DB_PASSWORD = "<generate a real secret>"
   python -m alembic upgrade head
   ```

   Whichever of these you set, you MUST also update that role's
   connection string (step 6 below) to match — this migration only
   changes the password in Postgres, it can't also update every
   service's own `DATABASE_URL`. One-time rotation, not an ongoing
   mechanism: see the migration's own docstring.

5. **Lock it back down** — remove `publicly_accessible`/
   `admin_cidr_blocks` from `terraform.tfvars` and `terraform apply`
   again once migrations have run. The database should go back to being
   reachable only from inside the VPC, exactly like before step 2.

6. **Point the app at it** — update each service's `.env` (`apps/api`,
   `apps/ingestion-engine`, `apps/forecasting-engine`) with connection
   strings using the appropriate role's credentials (the real passwords
   set in step 4, not the local-dev ones, and not the master user) and
   the new `db_endpoint`.
