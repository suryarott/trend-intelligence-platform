# Deploying to the app server

One server (EC2) runs every container for both markets, the US and India (`docs/INDIA_DEPLOY.md`); the databases are on RDS.
A deploy is: push to `main` (CI must be green), then run `infra/deploy.sh` on the server, which deploys both copies. The web
apps deploy themselves on Vercel when `main` is pushed (project 5bvx for the US, mkbi for India).

## Automatic deploys (GitHub Actions)

When CI passes on a push to `main`, `.github/workflows/deploy.yml` runs `infra/github_deploy.sh`, which starts the same detached
`deploy.sh` through SSM, waits for it, prints its log and fails the run if the deploy failed. GitHub signs in to AWS with OIDC (no
AWS keys in GitHub); the role (`terraform/github_deploy.tf`) can only send shell commands to the app server and read their output.
One deploy runs at a time. Until the variables below exist, the workflow is skipped.

One-time setup:

1. `cd infra/terraform && terraform plan` (expect 3 to add: the GitHub OIDC provider, the role and its policy), then `terraform apply`.
   If the account already has a GitHub OIDC provider, import it first:
   `terraform import aws_iam_openid_connect_provider.github arn:aws:iam::<account id>:oidc-provider/token.actions.githubusercontent.com`.
2. GitHub -> Settings -> Secrets and variables -> Actions -> Variables: `AWS_DEPLOY_ROLE_ARN` = `terraform output -raw
   github_deploy_role_arn`, `APP_INSTANCE_ID` = `terraform output -raw app_instance_id`.
3. Actions -> Deploy -> Run workflow (on `main`) to try it once.

## Run it from your own machine

The script runs a build that takes a few minutes, longer than an SSM command may run, so it is started
detached and its log is read afterwards. Instance id and region come from `terraform output`.

```bash
IID=<instance id>; R=us-east-2
aws ssm send-command --region $R --instance-ids $IID --document-name AWS-RunShellScript \
  --parameters 'commands=["systemd-run --unit=deploy-$(date +%s) bash -c \"bash /home/ec2-user/app/infra/deploy.sh > /tmp/deploy.log 2>&1\""]'
# then read the log (repeat until it ends with "== done", "FAILED" or "CONTAINERS RESTARTING OR DOWN"):
aws ssm send-command --region $R --instance-ids $IID --document-name AWS-RunShellScript \
  --parameters 'commands=["tail -25 /tmp/deploy.log"]'
```

The shell redirect (`>`) starts `/tmp/deploy.log` empty on every run, so the log holds only this deploy. Do not use systemd's
`-p StandardOutput=file:/tmp/deploy.log` instead: it writes from the start of the existing file without emptying it, so a
shorter run leaves the end of the previous deploy's log below its own and `tail` shows stale lines.

## What the script checks

- the compose file parses, then `up -d --build` (the `migrate` service runs migrations before the API starts);
- migrations exited 0, otherwise it stops and prints the migration log and the previous commit;
- each API (US, and India when `apps/api/.env.in` exists) reports healthy (Docker health check on `/health`), within 3 minutes;
- every container stays up for 60 seconds: it lists all the project's containers (except the one-off `migrate` ones) with their
  state and restart count, waits 60 seconds and lists them again. A container that is not `running`, or whose restart count went up,
  fails the deploy: the script prints `CONTAINERS RESTARTING OR DOWN`, the last 20 log lines of each, and the previous commit.
  Workers have no health endpoint, so this is what catches a crash-looping worker (2026-11-05: a kombu release crashed every
  Celery worker while the API stayed healthy);
- old images are removed (`docker image prune`) and the build cache is capped at 3 GB (`docker buildx prune --keep-storage 3gb`); a full rebuild adds about 2.3 GB of cache, so an age-based rule filled the disk.

It never rolls back by itself. To go back: `git checkout <previous commit>` on the server (the script
prints it) and run the script again. A migration that already ran is not undone automatically: use
`alembic downgrade` deliberately, after reading what that migration does.

## Settings that need a container recreate

`docker restart` does not re-read `apps/*/.env`. After editing an env file run the script (or
`docker-compose -f docker-compose.aws.yml --profile tls up -d --force-recreate <service>`).

## Two markets on one server

The server runs the US and India side by side (since 2026-10-28). Each market has its own settings files (`apps/*/.env` for the
US, `apps/*/.env.in` with `MARKET=IN` for India), its own database (`trend_intel`, `trend_intel_in`), its own Redis indexes (US 0-2,
India 3-5) and its own containers (India's end in `-in`: `api-in`, `worker-in`, `beat-in`, ...). `deploy.sh` adds
`docker-compose.india.yml` whenever `apps/api/.env.in` exists, so one run deploys, migrates and checks both. The daily budgets
(the LLM call limit, Apify, DataForSEO) are counted per market. Setup and rollback of the India copy: `docs/INDIA_DEPLOY.md`.
In India TikTok is not collected and the Amazon Best Sellers charts are skipped.

## Logs and disk

Every container keeps at most 30 MB of logs (3 files of 10 MB). Logs are lost when a container is
recreated, so read them before redeploying if you are chasing something.

## Scraping service

Moved out of this project on 2026-10-15 (now `all-three-products/scraping-service`, its own repository); its container no longer runs on this server and its two proxy servers were destroyed. The ingestion engine's own collectors (Apify, DataForSEO) are unaffected.

