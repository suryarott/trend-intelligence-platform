# AWS infrastructure — Terraform

Provisions the first real (non-docker-compose) infrastructure for this
project: an RDS PostgreSQL instance with pgvector support (`rds.tf`) and
a single EC2 app server (`ec2.tf`) running `api`+`worker`+`beat`+`redis`
via Docker Compose. This is a **testing-phase deployment**, not a
production architecture — see each file's own module docstring for the
cost/scope reasoning (no ALB/ECR/ElastiCache/NAT Gateway, deliberately).

Reuses the AWS account's default VPC/subnets rather than creating a
dedicated one (see `network.tf`'s own comment on why).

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
   - Attach policies scoped to what this module needs: `AmazonRDSFullAccess`,
     `AmazonVPCReadOnlyAccess`, `SecretsManagerReadWrite`, and
     `AmazonEC2FullAccess` (the last one specifically for `ec2.tf` — a
     read-only VPC policy isn't enough to create security groups/
     instances, hit for real provisioning this the first time). Tighten
     to a custom least-privilege policy once this is more than a one-off
     setup.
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

`apply` creates real, billed resources: an RDS instance (`db.t4g.micro`,
single-AZ, ~$12-15/month) and an EC2 app server (`t4g.small`, ~$12-15/month)
— together a fraction of a $100 free-tier credit, but real ongoing cost.
Nothing here should be applied without reviewing the plan output first.

Two account-specific errors to expect on a fresh AWS account (both
already fixed in this module's defaults, documented here in case a
different account/region hits variants):
- **Free-tier accounts cap `backup_retention_days` below 7** —
  `FreeTierRestrictionError` on `apply` if you raise it; the default (1)
  already accounts for this.
- **`postgres_engine_version`'s default goes stale** — AWS deprecates
  old minor versions on its own schedule. If `apply` fails with
  `Cannot find version X for postgres`, run
  `aws rds describe-db-engine-versions --engine postgres --region us-east-2 --query "DBEngineVersions[].EngineVersion"`
  and set `terraform.tfvars`'s `postgres_engine_version` to whatever's
  actually current.

## Setting up the database (after `apply`)

1. **Retrieve the master password** (RDS generated it; nobody typed one):
   ```powershell
   aws secretsmanager get-secret-value `
     --secret-id $(terraform output -raw master_user_secret_arn) `
     --query SecretString --output text
   ```
   This returns JSON like `{"username":"postgres","password":"..."}`.
   The password can contain characters (`@`, `/`, etc.) that break a
   connection string if pasted in raw — URL-encode it first wherever it
   goes into a `postgresql://` URL (Python: `urllib.parse.quote(pw, safe="")`).

2. **Temporarily open access** to run migrations from your laptop — edit
   `terraform.tfvars`:
   ```hcl
   publicly_accessible = true
   admin_cidr_blocks    = ["YOUR_IP/32"]
   ```
   then `terraform apply` again. Find your IP with
   `curl -s https://checkip.amazonaws.com` — and re-check it before every
   later `apply` too if your ISP uses dynamic/CGNAT addressing (this one
   rotated mid-session more than once; SSH/psql just time out silently
   when the allowlisted IP is stale, nothing announces it).

3. **Rotate the 4 app-level role passwords while migrating** — migrations
   `0001_initial.py`, `0013_admin.py`, `0017_ingestion_engine.py`, and
   `0024_forecasting_engine.py` each hardcode a role's password
   (`app_user_local_pw`, etc. — every one explicitly commented
   "local-dev-only"). `0032_rotate_role_passwords.py` fixes this via
   `ALTER ROLE` (rather than editing those in place — applied migrations
   are immutable in this codebase, same convention as
   `scoring_rules`/BR-018), but it's a **no-op unless the matching
   environment variable is set before that migration runs**:

   ```powershell
   $env:DATABASE_URL_ADMIN = "postgresql+asyncpg://postgres:<url-encoded password>@$(terraform output -raw db_endpoint)/trend_intel"
   $env:APP_USER_DB_PASSWORD = "<generate a real secret>"
   $env:APP_ADMIN_DB_PASSWORD = "<generate a real secret>"
   $env:APP_INGESTION_DB_PASSWORD = "<generate a real secret>"
   $env:APP_FORECASTING_DB_PASSWORD = "<generate a real secret>"
   cd ../../apps/api
   python -m alembic upgrade head
   ```

   **If migrations already ran without these set** (0032 already applied
   as a no-op — this is what actually happened setting up `nexsys-pilot`,
   since the gap was found only after the first migration run), alembic
   won't re-run 0032 just because the env vars showed up later. Rotate
   directly instead — connect with the master user and run `ALTER ROLE
   <role> PASSWORD '<new password>'` for each of the 4 roles. A quick way
   to do this via the api container's own asyncpg dependency (avoids
   needing `psql` installed anywhere):
   ```python
   # one-liner per role, or loop over all 4 — see git history
   # (2026-09-22 session) for the exact script used, which also
   # URL-encodes the master password and avoids ever printing a
   # password to stdout/a shell history.
   await conn.execute(f"ALTER ROLE app_user PASSWORD '{new_password}'")
   ```
   Save whatever you generate somewhere durable and gitignored — this
   repo's own convention is `infra/terraform/rds-role-passwords.local.env`
   (covered by `.gitignore`'s `*.local.env` pattern), never committed.

4. **Lock it back down** — remove `publicly_accessible`/
   `admin_cidr_blocks` from `terraform.tfvars` and `terraform apply`
   again once migrations/rotation are done. The database should go back
   to being reachable only from inside the VPC.

## Deploying the app (`ec2.tf`)

The EC2 app server needs the repo's code and two sets of secrets: the
app's own `.env` (LLM provider keys, DataForSEO, etc. — same file as
local dev) and the database connection details. Neither is baked into
`user_data` — both go on over SSH, after boot, so they can be
updated/iterated on without replacing the instance.

1. **Get code onto the box.** The repo is private, so the instance needs
   its own credential — not your personal one (never put a personal SSH
   key or PAT on a shared/cloud box; it would grant that box everything
   your account can reach, not just this repo). Generate a
   repo-scoped deploy key ON the instance itself:
   ```bash
   ssh -i nexsys-pilot-ec2.pem ec2-user@$(terraform output -raw app_server_public_ip) \
     "ssh-keygen -t ed25519 -f ~/.ssh/deploy_key -N '' -C 'nexsys-pilot-deploy' -q; cat ~/.ssh/deploy_key.pub"
   ```
   Add the printed public key at
   `https://github.com/<org>/<repo>/settings/keys` → **Add deploy key**
   (read-only, no write access needed). Then, back on the instance:
   ```bash
   ssh-keyscan -t ed25519 github.com >> ~/.ssh/known_hosts
   cat > ~/.ssh/config <<'EOF'
   Host github.com
     HostName github.com
     User git
     IdentityFile ~/.ssh/deploy_key
     IdentitiesOnly yes
   EOF
   chmod 600 ~/.ssh/config
   git clone git@github.com:<org>/<repo>.git ~/app
   ```

2. **Copy each service's own `.env`** (LLM provider config, DataForSEO,
   Apify, etc. — exactly what local dev uses). Compose refuses to start if
   any of the three is missing:
   ```bash
   scp -i nexsys-pilot-ec2.pem apps/api/.env ec2-user@<ip>:~/app/apps/api/.env
   scp -i nexsys-pilot-ec2.pem apps/ingestion-engine/.env ec2-user@<ip>:~/app/apps/ingestion-engine/.env
   scp -i nexsys-pilot-ec2.pem apps/forecasting-engine/.env ec2-user@<ip>:~/app/apps/forecasting-engine/.env
   ```

3. **Write the DB connection env file** (`infra/.env` on the instance —
   `docker-compose.aws.yml` auto-loads a file literally named `.env` in
   its own directory). All passwords URL-encoded where needed:
   ```
   DB_HOST=<terraform output -raw db_address>
   APP_USER_DB_PASSWORD=<from rds-role-passwords.local.env>
   APP_ADMIN_DB_PASSWORD=<from rds-role-passwords.local.env>
   APP_INGESTION_DB_PASSWORD=<from rds-role-passwords.local.env>
   APP_FORECASTING_DB_PASSWORD=<from rds-role-passwords.local.env>
   MASTER_DB_SECRET_ARN=<terraform output -raw master_user_secret_arn>
   RAW_ARCHIVE_BUCKET=<terraform output -raw raw_archive_bucket>
   ```
   Never put the master password itself here. RDS rotates it every 7 days
   (the RDS event log shows "Reset master credentials"), so a copy goes
   stale: on 2026-09-30 one did, `migrate` failed with a misleading
   "no pg_hba.conf entry … no encryption" (asyncpg's non-SSL retry after
   the real auth failure), and the api never started. The `migrate`
   service reads the current password from Secrets Manager through the
   server's role (`aws_iam_role_policy.app_master_secret_read`). Only
   migrations use the master user; the running app never does.

4. **Build and run**:
   ```bash
   cd ~/app/infra && sudo docker-compose -f docker-compose.aws.yml up -d --build
   ```
   First build installs `torch`/`sentence-transformers` from scratch —
   several minutes on a `t4g.small`. Two AMI-specific gotchas already
   fixed in `ec2.tf`'s `user_data` (documented here in case a different
   base image hits variants): the AL2023 `docker` package ships without
   the `buildx` plugin (`compose build` fails outright without it, and
   there's no `docker-buildx-plugin` dnf package on this AMI — installed
   manually), and `docker-compose-linux-x86_64` silently "works" (wrong
   binary present, no error) until the first time it actually runs,
   failing with `Exec format error` on an arm64 (Graviton) instance —
   needs the `-aarch64` build.

5. **Verify**:
   ```bash
   curl http://<app_server_public_ip>:8000/docs   # should be 200
   ```
   `/auth/dev-login` correctly 404s here (`ENVIRONMENT=production` is set
   in `docker-compose.aws.yml` — same `environment=="local"`-gated
   pattern this codebase already uses everywhere else, not a bug).

**To redeploy after a code change**: `git pull` on the instance, then
re-run step 4's `up -d --build` — Compose only rebuilds layers that
actually changed.
Migrations run in the one-shot `migrate` service before `api`, `worker`
and `beat` start (they wait for it to exit successfully). If a migration
fails, `up` stops with "service \"migrate\" didn't complete successfully"
and doesn't start the new api/worker/beat. Read why with
`sudo docker-compose -f docker-compose.aws.yml logs migrate`.

## Batch jobs and the raw data archive (2026-09-28)

Before this, AWS ran only api/worker/beat: none of the collectors or the
weekly forecasting jobs had ever run there. This change adds both engines
to `docker-compose.aws.yml`, resizes the box to `t4g.medium`, saves every
API response to a private S3 bucket (`s3.tf`), and moves Terraform state
to its own S3 bucket. RDS keeps client data and derived results.

One-time go-live, in this order:

1. **Give `terraform-cli` the new permissions** (AWS console → IAM → Users
   → terraform-cli → Add permissions → Create inline policy → JSON). It
   can't create S3 buckets or IAM roles today. Scoped to this project's
   names only:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {"Effect": "Allow", "Action": "s3:*",
        "Resource": ["arn:aws:s3:::nexsys-pilot-raw-*", "arn:aws:s3:::nexsys-pilot-raw-*/*",
                     "arn:aws:s3:::nexsys-pilot-tfstate-*", "arn:aws:s3:::nexsys-pilot-tfstate-*/*"]},
       {"Effect": "Allow", "Action": "iam:*",
        "Resource": ["arn:aws:iam::875699231251:role/nexsys-pilot-app",
                     "arn:aws:iam::875699231251:instance-profile/nexsys-pilot-app"]},
       {"Effect": "Allow",
        "Action": ["ec2:AssociateIamInstanceProfile", "ec2:DescribeIamInstanceProfileAssociations"],
        "Resource": "*"}
     ]
   }
   ```
2. **Edit `terraform.tfvars`:** add your current IP to `admin_cidr_blocks`
   (`curl -s https://checkip.amazonaws.com`, then append `/32`; SSH is
   refused from anywhere else), and set `enable_tls = true` once the
   `api` DNS record exists ("Web app on Vercel, API on HTTPS" below).
3. **`terraform apply`.** Expected plan: 10 to add (both buckets and their
   settings, role, policy, instance profile; 12 with `enable_tls`, for the
   ports 80/443 rules), 3 to change in place (RDS
   deletion protection + final snapshot, the instance type and role, the
   API port rule's address), 0 to destroy. The resize stops and starts the
   box for a few minutes. Elastic IP and disk stay. Local Redis restarts
   empty, which also resets that day's API budget counters.
4. **Move Terraform state to S3.** Uncomment the `backend "s3"` block in
   `versions.tf`, then:
   ```bash
   terraform init -migrate-state   # answer "yes" to copy the local state up
   terraform plan                  # should report no changes
   ```
   Keep the local `terraform.tfstate*` files as a backup until the next
   apply works, then delete them. From here on, anyone with the same
   permissions can run Terraform without clobbering each other's state.
5. **Add a 2 GB swap file** (once; new boxes get it from `user_data`):
   ```bash
   sudo dd if=/dev/zero of=/swapfile bs=1M count=2048 && sudo chmod 600 /swapfile
   sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile swap swap defaults 0 0' | sudo tee -a /etc/fstab
   ```
6. **Redeploy** ("Deploying the app", steps 2–4: the two engine `.env`
   files and the new `infra/.env` values are required). The `migrate`
   service brings RDS up to the latest migration first.
7. **Turn sources on.** Each needs its switch in its service's `.env` AND
   must be enabled in Admin → Sources on this deployment (every source
   starts disabled):
   - DataForSEO: `DATAFORSEO_CONNECTOR_ENABLED=true` in both engine `.env`
     files (plus login/password).
   - Google Trends: `GOOGLE_TRENDS_CONNECTOR_ENABLED` (no key needed).
   - Apify: `APIFY_CONNECTOR_ENABLED=true` + `APIFY_API_TOKEN`. At the
     defaults (9 platforms, 500 items/day) spend can reach ~$29/month, past
     the free plan's $5 credit in about a week. Set `APIFY_PLATFORMS` and
     `APIFY_DAILY_ITEM_BUDGET` to match the budget you've chosen.
8. **Check S3 writes work** (prints the new object's key, or `None` if
   anything is wrong):
   ```bash
   cd ~/app/infra && sudo docker-compose -f docker-compose.aws.yml exec forecasting-engine \
     python -c "import asyncio; from app.raw_archive import archive; print(asyncio.run(archive('test', 'deploy-check', {'ok': True})))"
   ```

What lands in S3, under `<kind>/<source>/dt=<UTC date>/`:
- `api/…`: untouched response bodies from DataForSEO (keywords,
  clickstream, Merchant).
- `staged-signals/…`, `staged-products/…`: every row handed to RDS
  staging, for every source. For Apify and the scraper this is the only
  copy: a ~200-character snippet plus metrics and links, never full post
  text (`docs/DATA_ACQUISITION_TIERS.md` rules 2 and 5).
- Not archived: Shopify orders and sales uploads (client data with
  shoppers' personal details; `sales_history` in RDS is the record) and LLM
  calls (derived).

The server's role can only add objects. Read the bucket from the AWS
console, or with an admin user.

Schedules (UTC): collectors run daily or every few hours from the moment
they're enabled; the weekly forecasting jobs run Mondays 01:30–03:00.

## Reaching the server: Session Manager (2026-10-03)

SSH needs your current IP in `admin_cidr_blocks`, and a rotating VPN
address locked us out four times in four days. Session Manager reaches the
server through AWS instead: no open port, no key file, any network.

One-time setup, in this order:

1. **Let `terraform-cli` run commands through SSM** (IAM → Users →
   terraform-cli → Add permissions → Create inline policy → JSON; name it
   `nexsys-pilot-terraform-ssm`). This is what lets Claude run read-only
   checks. It's root on that one server, the same power the SSH key has:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {"Effect": "Allow", "Action": "ssm:SendCommand",
        "Resource": ["arn:aws:ec2:us-east-2:875699231251:instance/i-077f31760dd0f9a4a",
                     "arn:aws:ssm:us-east-2::document/AWS-RunShellScript"]},
       {"Effect": "Allow",
        "Action": ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations", "ssm:DescribeInstanceInformation"],
        "Resource": "*"}
     ]
   }
   ```
2. **`terraform apply`** (expected: 1 to add, the policy that lets the
   server register with Session Manager).
3. **Wait up to 10 minutes**, then check the server shows as `Online`:
   ```bash
   aws ssm describe-instance-information --region us-east-2 \
     --query "InstanceInformationList[].[InstanceId,PingStatus]" --output text
   ```
   Still empty after 10 minutes: reboot the server once from the EC2
   console so the agent picks up its new role. (The AWS console opens in
   N. Virginia by default; this server is in **Ohio, us-east-2**. That's
   where it was needed on 2026-10-03: one reboot, then `Online` within
   15 seconds.)
4. **Close SSH.** In `terraform.tfvars` set `admin_cidr_blocks = []` and
   `terraform apply` (removes the port 22 rule and the old database
   bootstrap rule). Only do this after step 3 shows `Online`.

Using it:
- **You:** AWS console → Systems Manager → Session Manager → Start session →
  pick the server → a terminal opens in the browser. Run `sudo -i`, then
  `cd /home/ec2-user/app/infra`. Docker commands are
  `docker-compose -f docker-compose.aws.yml …` as before.
- **Claude (read-only checks):**
  ```bash
  id=$(aws ssm send-command --region us-east-2 --instance-ids i-077f31760dd0f9a4a \
    --document-name AWS-RunShellScript --parameters 'commands=["docker ps"]' \
    --query Command.CommandId --output text)
  aws ssm get-command-invocation --region us-east-2 --command-id $id \
    --instance-id i-077f31760dd0f9a4a --query "[Status,StandardOutputContent,StandardErrorContent]" --output text
  ```

## Container logs and weekly disk snapshot (2026-10-25, `ops.tf`, not applied yet)

`ops.tf` adds a CloudWatch log group `/nexsys/pilot/containers` (30 days) with a write-only policy on the server's role, and a Data
Lifecycle Manager policy that snapshots the server's disk every Sunday 04:00 UTC and keeps 4 (readiness report H4, H6). The compose
file's awslogs driver (PR #15) depends on the log group and the policy: **apply this before deploying that compose change**, or the
containers fail to start. The first apply was refused (`terraform-cli` may not create IAM roles or log groups). Add this inline policy
to `terraform-cli` (name it `nexsys-pilot-terraform-ops`), then `terraform plan` (expect 5 to add, 0 to change, 0 to destroy) and
`terraform apply`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "DlmServiceRole", "Effect": "Allow",
     "Action": ["iam:CreateRole", "iam:GetRole", "iam:DeleteRole", "iam:TagRole", "iam:ListRolePolicies",
                "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole", "iam:AttachRolePolicy",
                "iam:DetachRolePolicy", "iam:PassRole"],
     "Resource": "arn:aws:iam::875699231251:role/nexsys-pilot-dlm"},
    {"Sid": "AppRoleInlinePolicy", "Effect": "Allow",
     "Action": ["iam:PutRolePolicy", "iam:GetRolePolicy", "iam:DeleteRolePolicy"],
     "Resource": "arn:aws:iam::875699231251:role/nexsys-pilot-app"},
    {"Sid": "LifecyclePolicy", "Effect": "Allow",
     "Action": ["dlm:CreateLifecyclePolicy", "dlm:GetLifecyclePolicy", "dlm:GetLifecyclePolicies", "dlm:UpdateLifecyclePolicy",
                "dlm:DeleteLifecyclePolicy", "dlm:TagResource", "dlm:ListTagsForResource"],
     "Resource": "*"},
    {"Sid": "ContainerLogGroup", "Effect": "Allow",
     "Action": ["logs:CreateLogGroup", "logs:DeleteLogGroup", "logs:PutRetentionPolicy", "logs:TagResource", "logs:TagLogGroup",
                "logs:ListTagsForResource", "logs:ListTagsLogGroup"],
     "Resource": "arn:aws:logs:us-east-2:875699231251:log-group:/nexsys/pilot/containers*"},
    {"Sid": "DescribeLogGroups", "Effect": "Allow", "Action": "logs:DescribeLogGroups", "Resource": "*"}
  ]
}
```

## Alarms and 7-day backups (2026-10-06)

> **Status 2026-10-25:** applied; the topic exists, all 7 alarms are OK and the email subscription is confirmed. The permission note
> below is history.

`alarms.tf` adds 7 CloudWatch alarms, an SNS topic (`nexsys-alerts`) and an email subscription; `backup_retention_days = 7`
in `terraform.tfvars` raises database backups from 1 to 7 days (it takes effect in the Sunday 08:30 UTC maintenance window, or
at once with `aws rds modify-db-instance ... --apply-immediately`).

**`terraform-cli` cannot create SNS topics today.** The first apply on 2026-10-06 raised the backup retention, then failed
creating the topic with `not authorized to perform: SNS:CreateTopic`; the 7 alarms and the subscription depend on the topic,
so none were created. CloudWatch alarm permissions are already fine. Before applying, add this inline policy (IAM → Users →
terraform-cli → Add permissions → Create inline policy → JSON; name it `nexsys-pilot-terraform-alerts`). It covers only
topics whose name starts with `nexsys-`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "AlertTopicForAlarms", "Effect": "Allow",
     "Action": ["sns:CreateTopic", "sns:DeleteTopic", "sns:GetTopicAttributes", "sns:SetTopicAttributes",
                "sns:TagResource", "sns:UntagResource", "sns:ListTagsForResource",
                "sns:Subscribe", "sns:Unsubscribe", "sns:GetSubscriptionAttributes",
                "sns:SetSubscriptionAttributes", "sns:ListSubscriptionsByTopic"],
     "Resource": "arn:aws:sns:us-east-2:875699231251:nexsys-*"}
  ]
}
```

Then `terraform plan` (expect 9 to add, 0 to change once the backups are already at 7), `terraform apply`, and click the
confirmation link AWS emails to `alarm_email`; until then the alarms notify no one.

## Hardening (2026-09-27)

What's already on by default:

- **RDS deletion protection and a final snapshot.** `rds_deletion_protection`
  and `rds_skip_final_snapshot`. To tear down a throwaway environment on
  purpose, set `rds_deletion_protection = false` and
  `rds_skip_final_snapshot = true` in `terraform.tfvars`, apply, then destroy.
- **The app server is never replaced by accident.** `aws_instance.app` ignores
  AMI and user_data drift. Before this, any `terraform apply` after a new
  Amazon Linux release would have replaced the box and wiped the deployed
  app. Rebuild deliberately with `terraform apply -replace=aws_instance.app`.

### Turning on HTTPS (free, no load balancer)

1. Pick a hostname, e.g. `api.trendintel.org`, and create a DNS **A record**
   pointing at `terraform output -raw app_server_public_ip`.
2. In `terraform.tfvars` set `enable_tls = true`, then `terraform apply`.
   This opens ports 80 and 443.
3. On the box, add `API_DOMAIN=api.trendintel.org` to `infra/.env`, then start
   the stack with the proxy:
   ```bash
   cd ~/app/infra && sudo docker-compose -f docker-compose.aws.yml --profile tls up -d --build
   ```
   Caddy gets the Let's Encrypt certificate on first request and renews it.
4. Check it: `curl -I https://api.trendintel.org/docs` should return 200.
5. Close plain HTTP:
   - In `terraform.tfvars` set `api_port_cidr_blocks = []`, then apply.
   - In `infra/.env` set `API_BIND_ADDRESS=127.0.0.1` and
     `FORWARDED_ALLOW_IPS=*`, then re-run step 3. The second setting lets
     rate limiting see real client IPs through Caddy. Only set it together
     with the first, or clients could spoof their IP.
   - Point the frontend's `NEXT_PUBLIC_API_URL` at the https URL.
   - Add the frontend's origin to `CORS_ALLOWED_ORIGINS`.

### Web app on Vercel, API on HTTPS (2026-09-28)

Decided: the web app runs on Vercel's free plan, for admin use only
(managing sources and the pilot). Vercel's free plan is for non-commercial
use, so move to Pro ($20/month) before any client logs in. GoDaddy keeps
the DNS (`domaincontrol.com` nameservers); `trendintel.org` itself stays on
GitHub Pages. GoDaddy's web hosting can't run this app: it has
server-rendered pages and Clerk middleware, which need a Node server.

A browser blocks an HTTPS page from calling a plain-HTTP API, so the API
goes on HTTPS first. Do steps 1–2 together with the go-live above.

1. **GoDaddy → DNS → Add record:** type `A`, name `api`, value
   `18.217.85.229` (`terraform output -raw app_server_public_ip`; the
   Elastic IP survives the resize), TTL 1 hour.
2. **`enable_tls = true`** in `terraform.tfvars`, applied in the same
   `terraform apply` as go-live step 3.
3. **On the box:** in `infra/.env` add `API_DOMAIN=api.trendintel.org` and
   `CORS_ALLOWED_ORIGINS=https://app.trendintel.org`; in `apps/api/.env`
   set `SHOPIFY_APP_REDIRECT_URL=https://app.trendintel.org/integrations/shopify/callback`.
   Start the stack with `--profile tls` ("Turning on HTTPS", step 3), then
   `curl -I https://api.trendintel.org/docs` should return 200.
4. **Vercel:** sign up with GitHub (free plan) → Add New → Project → import
   `suryarott/trend-intelligence-platform` → Root Directory `apps/web` →
   Environment Variables:
   - `NEXT_PUBLIC_API_URL=https://api.trendintel.org`
   - `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY`: the same
     development keys as `apps/web/.env.local`
   
   → Deploy. Every push to `main` redeploys it from then on.
5. **Vercel → the project → Settings → Domains → add `app.trendintel.org`.**
   Vercel shows a CNAME value; in GoDaddy add type `CNAME`, name `app`,
   that value. Vercel issues the certificate itself.
6. **Sign in** at https://app.trendintel.org as a platform admin → Admin →
   Sources → enable the sources you chose (go-live step 7).
7. **Close plain HTTP** ("Turning on HTTPS", step 5).
8. **Shopify:** add
   `https://app.trendintel.org/integrations/shopify/callback` as an allowed
   redirect URL in the Shopify Dev Dashboard app.

Sign-in stays on Clerk's development instance for now (a "development
mode" badge shows). Before clients sign up: create the Clerk production
instance, add the DNS records Clerk lists in GoDaddy, and replace the keys
in Vercel and in `apps/api/.env` (`CLERK_SECRET_KEY`, `CLERK_ISSUER`).

### Restore drill (do once before real client data, then quarterly)

A backup is only proven by a restore. This drill costs roughly one
`db.t4g.micro`-hour. It restores into a **new** instance and never touches
the live one.

```bash
# 1. Restore the latest restorable time into a temporary instance.
aws rds restore-db-instance-to-point-in-time \
  --source-db-instance-identifier nexsys-pilot \
  --target-db-instance-identifier nexsys-pilot-restore-drill \
  --use-latest-restorable-time \
  --db-instance-class db.t4g.micro \
  --no-publicly-accessible \
  --vpc-security-group-ids "$(terraform output -raw security_group_id)" \
  --db-subnet-group-name nexsys-pilot-db-subnets
aws rds wait db-instance-available --db-instance-identifier nexsys-pilot-restore-drill

# 2. From the app server (inside the VPC), compare row counts.
#    <restore-endpoint> comes from:
#    aws rds describe-db-instances --db-instance-identifier nexsys-pilot-restore-drill \
#      --query 'DBInstances[0].Endpoint.Address' --output text
for host in <live-endpoint> <restore-endpoint>; do
  PGPASSWORD=... psql -h "$host" -U postgres -d trend_intel -Atc \
    "select 'orgs', count(*) from organizations union all
     select 'products', count(*) from products union all
     select 'raw_signals', count(*) from raw_signals union all
     select 'alembic', version_num from alembic_version"
done

# 3. Delete the drill instance. It was never protected, and needs no snapshot.
aws rds delete-db-instance --db-instance-identifier nexsys-pilot-restore-drill \
  --skip-final-snapshot --delete-automated-backups
```

Record the date, the restore time taken and the counts in
`docs/PILOT_RUNBOOK.md`.

### Still open (needs a decision or money)

- **RDS keeps every raw signal.** S3 now has the full record, but pruning
  isn't safe as a blanket rule: opportunity, relevance, detection and
  lifecycle all read every signal a trend has, so deleting old ones would
  quietly change scores of long-running trends. Decide what to keep per
  live trend before building it. Nothing is 90 days old before January 2027.
