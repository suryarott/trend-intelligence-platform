# Deploying to the app server

One server (EC2) runs every container; the database is RDS. A deploy is: push to `main` (CI must be
green), then run `infra/deploy.sh` on the server. The web app deploys itself on Vercel when `main` is pushed.

## Run it from your own machine

The script runs a build that takes a few minutes, longer than an SSM command may run, so it is started
detached and its log is read afterwards. Instance id and region come from `terraform output`.

```bash
IID=<instance id>; R=us-east-2
aws ssm send-command --region $R --instance-ids $IID --document-name AWS-RunShellScript \
  --parameters 'commands=["systemd-run --unit=deploy-$(date +%s) -p StandardOutput=file:/tmp/deploy.log -p StandardError=file:/tmp/deploy.log bash /home/ec2-user/app/infra/deploy.sh"]'
# then read the log (repeat until it ends with "== done" or "FAILED"):
aws ssm send-command --region $R --instance-ids $IID --document-name AWS-RunShellScript \
  --parameters 'commands=["tail -25 /tmp/deploy.log"]'
```

## What the script checks

- the compose file parses, then `up -d --build` (the `migrate` service runs migrations before the API starts);
- migrations exited 0, otherwise it stops and prints the migration log and the previous commit;
- the API container reports healthy (Docker health check on `/health`);
- old images are removed (`docker image prune`) and the build cache is capped at 3 GB (`docker buildx prune --keep-storage 3gb`); a full rebuild adds about 2.3 GB of cache, so an age-based rule filled the disk.

It never rolls back by itself. To go back: `git checkout <previous commit>` on the server (the script
prints it) and run the script again. A migration that already ran is not undone automatically: use
`alembic downgrade` deliberately, after reading what that migration does.

## Settings that need a container recreate

`docker restart` does not re-read `apps/*/.env`. After editing an env file run the script (or
`docker-compose -f docker-compose.aws.yml --profile tls up -d --force-recreate <service>`).

## Logs and disk

Every container keeps at most 30 MB of logs (3 files of 10 MB). Logs are lost when a container is
recreated, so read them before redeploying if you are chasing something.

## Scraping service

Moved out of this project on 2026-10-15 (now `all-three-products/scraping-service`, its own repository); its container no longer runs on this server and its two proxy servers were destroyed. The ingestion engine's own collectors (Apify, DataForSEO) are unaffected.

