#!/usr/bin/env bash
# Run by .github/workflows/deploy.yml on a GitHub runner: starts infra/deploy.sh on the app server through SSM, detached (a build
# outlasts one SSM command), as infra/DEPLOY.md does by hand; waits for it to finish, prints its log and exits with its exit code.
# Needs AWS credentials (the workflow's OIDC role, terraform/github_deploy.tf), AWS_REGION and APP_INSTANCE_ID.
set -euo pipefail

: "${AWS_REGION:?AWS_REGION is not set}"
: "${APP_INSTANCE_ID:?APP_INSTANCE_ID is not set: add it under Settings -> Secrets and variables -> Actions -> Variables}"
MAX_WAIT_SECONDS="${MAX_WAIT_SECONDS:-1800}"
POLL_SECONDS="${POLL_SECONDS:-20}"
EXIT_FILE=/tmp/deploy.exit
LOG_FILE=/tmp/deploy.log

# Run one shell command on the app server and print its output. Fails when the command fails there.
remote() {
  local id
  id="$(aws ssm send-command --region "$AWS_REGION" --instance-ids "$APP_INSTANCE_ID" --document-name AWS-RunShellScript \
    --parameters "$(jq -cn --arg c "$1" '{commands: [$c]}')" --query Command.CommandId --output text)"
  aws ssm wait command-executed --region "$AWS_REGION" --instance-id "$APP_INSTANCE_ID" --command-id "$id"
  aws ssm get-command-invocation --region "$AWS_REGION" --instance-id "$APP_INSTANCE_ID" --command-id "$id" \
    --query StandardOutputContent --output text
}

# Start deploy.sh detached; it writes its exit code to EXIT_FILE when it ends.
start_deploy() {
  local unit="deploy-gh-${GITHUB_RUN_ID:-$(date +%s)}"
  remote "rm -f $EXIT_FILE && systemd-run --unit=$unit bash -c 'bash /home/ec2-user/app/infra/deploy.sh > $LOG_FILE 2>&1; echo \$? > $EXIT_FILE'"
  echo "started $unit on $APP_INSTANCE_ID"
}

# Print the deploy's exit code once it has finished; fail after MAX_WAIT_SECONDS.
wait_for_exit_code() {
  local waited=0 code
  while [ "$waited" -lt "$MAX_WAIT_SECONDS" ]; do
    sleep "$POLL_SECONDS"
    waited=$((waited + POLL_SECONDS))
    code="$(remote "cat $EXIT_FILE 2>/dev/null || true" | tr -d '[:space:]')"
    if [ -n "$code" ]; then
      echo "$code"
      return 0
    fi
    echo "still deploying (${waited}s)" >&2
  done
  echo "deploy did not finish within ${MAX_WAIT_SECONDS}s" >&2
  return 1
}

start_deploy
code="$(wait_for_exit_code)" || code=124
echo "== server log ($LOG_FILE, last 150 lines)"
remote "tail -150 $LOG_FILE"
echo "deploy.sh exit code: $code"
exit "$code"
