#!/usr/bin/env bash
# Deploy the latest main on the app server, or go back to an earlier commit: deploy.sh [commit]. Run ON the server, detached (a build takes minutes and an
# SSM command times out), see infra/DEPLOY.md for the one-line trigger from your own machine.
#
#   1. pull        fast-forward only, so a deploy can never create a merge on the server
#   2. check       the compose file parses before anything is touched
#   3. build + up  recreates only what changed; the migrate service runs the migrations first
#   4. verify      migrations exited 0, the API reports healthy (docker health check), and no container
#                  restarts or stops in the next 60 seconds (catches crash-looping workers)
#   5. clean up    removes the images and build cache this deploy made obsolete. Without this the
#                  30 GB disk fills in weeks (each deploy leaves ~1 GB; seen: 8 GB of unused images).
#
# Exits non-zero (and says so) on a failed migration, an unhealthy API or a restarting container. It never rolls back by
# itself: a half-applied migration is not something to guess about. The previous commit is printed,
# so a code rollback is `deploy.sh <that commit>`. It stays on the main branch, so the next plain run
# goes forward to the newest main again. Going back past a migration is refused: the older code does not
# know the database's version, so its migrate step would fail and leave the API down. Downgrade the
# database first (infra/DEPLOY.md), then run it with MIGRATIONS_DOWNGRADED=1.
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
target="${1:-}"
if [ -z "$target" ]; then
  echo "== pull (currently at $before)"
  sudo -u ec2-user git -C "$APP_DIR" pull --ff-only
else
  echo "== go back to $target (currently at $before)"
  sudo -u ec2-user git -C "$APP_DIR" fetch origin
  if ! sudo -u ec2-user git -C "$APP_DIR" merge-base --is-ancestor "$target" origin/main; then
    echo "$target is not a commit on main. Nothing was changed."
    exit 1
  fi
  newer="$(sudo -u ec2-user git -C "$APP_DIR" diff --name-only --diff-filter=A "$target" HEAD -- apps/api/migrations/versions)"
  if [ -n "$newer" ] && [ "${MIGRATIONS_DOWNGRADED:-}" != "1" ]; then
    echo "These migrations are newer than $target:"
    echo "$newer"
    echo "Downgrade the database first, then run this again with MIGRATIONS_DOWNGRADED=1. Nothing was changed."
    exit 1
  fi
  sudo -u ec2-user git -C "$APP_DIR" checkout -q -B main "$target"
fi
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

# Workers have no health endpoint, so a crash loop only shows as restarts: on 2026-11-05 a new kombu release
# crashed every Celery worker while the API stayed healthy and the deploy reported success.
echo "== check every container stays up (60 seconds)"
snapshot() {
  docker ps -a --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}' | grep -v -- '-migrate' | sort |
    xargs docker inspect -f '{{.Name}} {{.State.Status}} restarts={{.RestartCount}}'
}
first="$(snapshot)"
sleep 60
second="$(snapshot)"
bad="$( { diff <(echo "$first") <(echo "$second") | grep '^>' | cut -c3-; echo "$second" | grep -v ' running '; } | sort -u || true)"
if [ -n "$bad" ]; then
  echo "CONTAINERS RESTARTING OR DOWN:"
  echo "$bad"
  for name in $(echo "$bad" | awk '{print $1}' | tr -d /); do
    echo "-- $name"; docker logs --tail 20 "$name" 2>&1 || true
  done
  echo "Previous commit was $before."
  exit 1
fi
echo "all $(echo "$second" | wc -l) containers running, no restarts"

echo "== clean up old images and build cache"
docker image prune -f | tail -1
# Keep at most 3 GB of build cache. A full rebuild of the three images adds ~2.3 GB of cache, so an age-based
# rule (the first version kept 3 days) let it reach 7 GB, and 60% of the disk, within one day of deploys.
docker buildx prune --keep-storage 3gb -f | tail -1 || docker builder prune -f --filter "until=24h" | tail -1

echo "== done: $before -> $after"
docker ps --format 'table {{.Names}}\t{{.Status}}'
df -h / | tail -1
