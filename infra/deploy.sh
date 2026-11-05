#!/usr/bin/env bash
# Deploy the latest main on the app server. Run ON the server, detached (a build takes minutes and an
# SSM command times out), see infra/DEPLOY.md for the one-line trigger from your own machine.
#
#   1. pull        fast-forward only, so a deploy can never create a merge on the server
#   2. check       the compose file parses before anything is touched
#   3. build + up  recreates only what changed; the migrate service runs the migrations first
#   4. verify      migrations exited 0, then the API reports healthy (docker health check)
#   5. clean up    removes the images and build cache this deploy made obsolete. Without this the
#                  30 GB disk fills in weeks (each deploy leaves ~1 GB; seen: 8 GB of unused images).
#
# Exits non-zero (and says so) on a failed migration or an unhealthy API. It never rolls back by
# itself: a half-applied migration is not something to guess about. The previous commit is printed
# so a code rollback is `git checkout <that commit>` and run this script again.
set -euo pipefail

APP_DIR="${APP_DIR:-/home/ec2-user/app}"
COMPOSE="${COMPOSE:-docker-compose}"
PROJECT="${PROJECT:-trend-intelligence-platform-aws}"
FILES=(-f docker-compose.aws.yml)
COPIES=("")  # container-name suffixes to check: "" = the US copy
# The India copy (docs/INDIA_DEPLOY.md) joins the deploy once its settings files exist on the server.
if [ -f "$APP_DIR/apps/api/.env.in" ]; then
  FILES+=(-f docker-compose.india.yml)
  COPIES+=("-in")
fi

cd "$APP_DIR/infra"

before="$(sudo -u ec2-user git -C "$APP_DIR" rev-parse --short HEAD)"
echo "== pull (currently at $before)"
sudo -u ec2-user git -C "$APP_DIR" pull --ff-only
after="$(sudo -u ec2-user git -C "$APP_DIR" rev-parse --short HEAD)"
echo "now at $after"

echo "== log retention (4 days)"
if ! cmp -s journald-retention.conf /etc/systemd/journald.conf.d/retention.conf; then
  install -D -m 644 journald-retention.conf /etc/systemd/journald.conf.d/retention.conf
  systemctl restart systemd-journald
fi
journalctl --vacuum-time=4d 2>&1 | tail -1

echo "== check the compose file"
$COMPOSE "${FILES[@]}" --profile tls config -q

echo "== build and start"
$COMPOSE "${FILES[@]}" --profile tls up -d --build

for copy in "${COPIES[@]}"; do
  echo "== migrations${copy:+ (India)}"
  code="$(docker inspect -f '{{.State.ExitCode}}' "$PROJECT-migrate$copy-1")"
  if [ "$code" != "0" ]; then
    echo "MIGRATION FAILED (exit $code). The API was not started. Logs:"
    docker logs --tail 40 "$PROJECT-migrate$copy-1" || true
    echo "Previous commit was $before."
    exit 1
  fi
  echo "ok"

  echo "== wait for the API${copy:+ (India)} to be healthy (up to 3 minutes)"
  status="unknown"
  for _ in $(seq 1 36); do
    status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$PROJECT-api$copy-1")"
    [ "$status" = "healthy" ] && break
    sleep 5
  done
  if [ "$status" != "healthy" ]; then
    echo "API${copy:+ (India)} is '$status' after 3 minutes. Last logs:"
    docker logs --tail 40 "$PROJECT-api$copy-1" || true
    echo "Previous commit was $before."
    exit 1
  fi
  echo "healthy"
done

echo "== clean up old images and build cache"
docker image prune -f | tail -1
# Keep at most 3 GB of build cache. A full rebuild of the three images adds ~2.3 GB of cache, so an age-based
# rule (the first version kept 3 days) let it reach 7 GB, and 60% of the disk, within one day of deploys.
docker buildx prune --keep-storage 3gb -f | tail -1 || docker builder prune -f --filter "until=24h" | tail -1

echo "== done: $before -> $after"
docker ps --format 'table {{.Names}}\t{{.Status}}'
df -h / | tail -1
