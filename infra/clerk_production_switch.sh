#!/usr/bin/env bash
# Switch sign-in from the Clerk development instance to the production one (docs/PILOT_RELEASE_CHECKLIST.md section 2).
# Run from your own machine once the owner has created the production instance and Clerk shows its DNS verified:
#
#   CLERK_PK=pk_live_... CLERK_SK=sk_live_... CLERK_ISSUER=https://clerk.trendintel.org VERCEL_TOKEN=... \
#     bash infra/clerk_production_switch.sh
#
# It sets CLERK_SECRET_KEY and CLERK_ISSUER in apps/api/.env (US) and apps/api/.env.in (India) on the server, keeping each old
# file as <file>.before-clerk-live, runs infra/deploy.sh, sets NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY and CLERK_SECRET_KEY for
# Production in both Vercel projects, redeploys them, and checks what can be checked without signing in.
# Needs: aws CLI (SSM on the instance), curl, python3; VERCEL_TEAM_ID too when the projects belong to a team.
# Keys are never printed. The server step passes CLERK_SK through an SSM command, so it is kept in that command's
# history in this AWS account (visible only to its IAM users) for 30 days.
# Rollback: on the server copy each <file>.before-clerk-live back and deploy; in Vercel put the development keys back
# (keep them at hand: apps/web/.env.local) and redeploy.
set -euo pipefail

: "${CLERK_PK:?pk_live_ key}" "${CLERK_SK:?sk_live_ key}" "${CLERK_ISSUER:?production issuer URL}" "${VERCEL_TOKEN:?Vercel token}"
[[ $CLERK_PK == pk_live_* && $CLERK_SK == sk_live_* && $CLERK_ISSUER == https://* ]] || { echo "need pk_live_..., sk_live_... and an https:// issuer"; exit 1; }
CLERK_ISSUER="${CLERK_ISSUER%/}"
PY=python3; $PY -c "" 2>/dev/null || PY=python  # Windows has a python3 stub that only opens the Store
IID="${IID:-i-077f31760dd0f9a4a}"; R="${R:-us-east-2}"
VERCEL_PROJECTS="${VERCEL_PROJECTS:-trend-intelligence-platform-5bvx trend-intelligence-platform-mkbi}"  # US, India
TEAM="${VERCEL_TEAM_ID:+teamId=$VERCEL_TEAM_ID}"
WEB_URLS="${WEB_URLS:-https://app.trendintel.org https://in.trendintel.org}"
API_URLS="${API_URLS:-https://api.trendintel.org https://api-in.trendintel.org}"

echo "== 1. the issuer publishes its signing keys"
curl -fsS "$CLERK_ISSUER/.well-known/jwks.json" | $PY -c 'import json,sys; assert json.load(sys.stdin)["keys"]' && echo ok

ssm() {  # runs a shell command on the server and prints its output
  local params cid status
  # in the current folder, not /tmp: a Windows python or aws.exe (Git Bash) cannot open /tmp/... paths
  params="$(mktemp ./clerk-ssm.XXXXXX)"; trap 'rm -f "$params"' RETURN
  $PY -c 'import json,sys; json.dump({"commands": [sys.argv[1]]}, open(sys.argv[2], "w"))' "$1" "$params"
  cid="$(aws ssm send-command --region "$R" --instance-ids "$IID" --document-name AWS-RunShellScript \
    --parameters "file://$params" --query Command.CommandId --output text)"
  for _ in $(seq 60); do
    sleep 3
    status="$(aws ssm get-command-invocation --region "$R" --command-id "$cid" --instance-id "$IID" --query Status --output text 2>/dev/null || true)"
    [[ $status == Success || $status == Failed || $status == Cancelled || $status == TimedOut ]] && break
  done
  aws ssm get-command-invocation --region "$R" --command-id "$cid" --instance-id "$IID" --query StandardOutputContent --output text
  [[ $status == Success ]]
}

echo "== 2. server settings (US .env and India .env.in)"
ssm "set -e; cd /home/ec2-user/app/apps/api
for f in .env .env.in; do [ -f \$f ] || continue
  cp -p \$f \$f.before-clerk-live
  for kv in 'CLERK_SECRET_KEY=$CLERK_SK' 'CLERK_ISSUER=$CLERK_ISSUER'; do k=\${kv%%=*}
    if grep -q \"^\$k=\" \$f; then sed -i \"s|^\$k=.*|\$kv|\" \$f; else echo \"\$kv\" >> \$f; fi
  done
  echo \"\$f: \$(grep -c '^CLERK_SECRET_KEY=sk_live_' \$f) live key, issuer \$(grep '^CLERK_ISSUER=' \$f | cut -d= -f2)\"
done"

echo "== 3. deploy (recreates the containers so they read the new settings)"
ssm 'systemd-run --unit=deploy-$(date +%s) bash -c "bash /home/ec2-user/app/infra/deploy.sh > /tmp/deploy.log 2>&1"' >/dev/null
for _ in $(seq 60); do
  sleep 20
  log="$(ssm 'tail -3 /tmp/deploy.log')"
  grep -q '== done' <<<"$log" && break
  grep -qE 'FAILED|RESTARTING OR DOWN' <<<"$log" && { ssm 'tail -40 /tmp/deploy.log'; echo "deploy failed: see above (old settings: apps/api/*.before-clerk-live)"; exit 1; }
done
grep -q '== done' <<<"$log" || { echo "deploy still running after 20 minutes: read /tmp/deploy.log"; exit 1; }
echo ok

vercel() {  # method path [json body]
  curl -fsS -X "$1" "https://api.vercel.com$2${TEAM:+$([[ $2 == *\?* ]] && echo '&' || echo '?')$TEAM}" \
    -H "Authorization: Bearer $VERCEL_TOKEN" -H "Content-Type: application/json" ${3:+--data "$3"}
}
json() { $PY -c 'import json,sys; print(json.dumps(dict(zip(sys.argv[1::2], sys.argv[2::2]))))' "$@"; }

echo "== 4. Vercel: Production keys, then redeploy"
for project in $VERCEL_PROJECTS; do
  for kv in "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY plain $CLERK_PK" "CLERK_SECRET_KEY encrypted $CLERK_SK"; do
    read -r key type value <<<"$kv"
    body="$($PY -c 'import json,sys; print(json.dumps({"key": sys.argv[1], "type": sys.argv[2], "value": sys.argv[3], "target": ["production"]}))' "$key" "$type" "$value")"
    vercel POST "/v10/projects/$project/env?upsert=true" "$body" >/dev/null
  done
  latest="$(vercel GET "/v6/deployments?projectId=$project&target=production&limit=1" | $PY -c 'import json,sys; print(json.load(sys.stdin)["deployments"][0]["uid"])')"
  vercel POST "/v13/deployments?forceNew=1" "$(json name "$project" deploymentId "$latest" target production)" >/dev/null
  echo "$project: keys set, redeploy started"
done

echo "== 5. checks (wait for the Vercel builds, about 3 minutes)"
sleep 200
for api in $API_URLS; do
  code="$(curl -s -o /dev/null -w '%{http_code}' "$api/health")"; echo "$api/health: $code"
done
for web in $WEB_URLS; do
  if curl -fsS "$web/login" | grep -q 'pk_live_'; then echo "$web: serves the live key"; else echo "$web: live key NOT found yet (build still running?)"; fi
done
cat <<'EOF'
Now by hand, in a private window, on both web addresses: the sign-in box no longer says "Development mode"; sign up, sign in
with email and with Google, and see your workspace load (the API accepted the production token). Then make the platform
admin accounts again on production (sign-in identities do not carry over), US and India, on the server in infra/:
  docker-compose -f docker-compose.aws.yml exec api python -m scripts.create_platform_admin you@example.com
  docker-compose -f docker-compose.aws.yml -f docker-compose.india.yml exec api-in python -m scripts.create_platform_admin you@example.com
EOF
