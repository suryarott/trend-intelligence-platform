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

## Scraping service and its proxies

`deploy.sh` also starts the scraping service (`scraping-engine`, compose profile `scraping`). It fetches pages only through the
two proxy servers in `infra/terraform/proxies.tf` (Squid on a `t4g.nano` each, in us-east-2 and us-west-2, reachable only from the
app server and only with a password; about $8 a month each). `SCRAPING_REQUIRE_PROXY` is `true` in the compose file, so with no proxy
the item fails instead of leaving from the server's own address.

- Settings live in two gitignored files on the server: `apps/scraping-service/.env` (`SCRAPING_API_TOKEN`, `SCRAPING_PROXIES`) and
  `SCRAPING_ENGINE_TOKEN` in `apps/api/.env`, which must be the same value as the first.
- New proxy list: `terraform output -raw scraping_proxies` puts it in `SCRAPING_PROXIES`; then recreate `scraping-engine`.
- Walmart and Target are read through Apify, not the proxies: `SCRAPING_APIFY_TOKEN` in the same file (copy the value of `APIFY_API_TOKEN` from
  `apps/ingestion-engine/.env`; one account, one monthly limit). Without it a paid job is refused when it is made. Cost and limits: `apps/scraping-service/README.md`.
- A proxy needs 1 GB of swap before `dnf` runs (a 0.5 GB instance is killed otherwise): it is in the module's `user_data`. `user_data`
  changes do not touch a running proxy; replace one with `terraform apply -replace=module.scraping_proxy_east.aws_instance.proxy`
  (its Elastic IP stays the same).
- Remove them: `terraform destroy -target=module.scraping_proxy_east -target=module.scraping_proxy_west`.
