#!/usr/bin/env bash
# Creates the India copy's settings files (apps/*/.env.in) from the US ones (apps/*/.env), on the server. Run once, before the first India
# deploy (docs/INDIA_DEPLOY.md). Same keys and accounts (DataForSEO, Apify, the AI providers), with the India settings on top. Refuses to
# overwrite an existing .env.in unless --force, so later hand edits are kept.
#
#   sudo bash infra/india/make_env.sh https://in.trendintel.org
set -euo pipefail

APP_DIR="${APP_DIR:-/home/ec2-user/app}"
WEB_URL="${1:?the India web app address, e.g. https://in.trendintel.org}"
FORCE="${2:-}"

set_key() {  # set_key FILE KEY VALUE: replace the key's line, or add it
  local file="$1" key="$2" value="$3"
  if grep -q "^${key}=" "$file"; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$file"
  else
    printf '%s=%s\n' "$key" "$value" >> "$file"
  fi
}

make() {  # make APP KEY=VALUE...
  local app="$1"; shift
  local src="$APP_DIR/apps/$app/.env" dst="$APP_DIR/apps/$app/.env.in"
  if [ -f "$dst" ] && [ "$FORCE" != "--force" ]; then
    echo "$dst exists: kept (pass --force as the second argument to rebuild it)"
    return
  fi
  cp -p "$src" "$dst"
  printf '\n# India copy (infra/india/make_env.sh, %s)\n' "$(date +%Y-%m-%d)" >> "$dst"
  for kv in "$@"; do set_key "$dst" "${kv%%=*}" "${kv#*=}"; done
  echo "wrote $dst ($(grep -c . "$dst") lines)"
}

make api MARKET=IN COMPETITOR_PRICING_MARKETS=IN WEB_APP_URL="$WEB_URL"
# The ingestion engine uses Firecrawl only as Flipkart's fallback for a refused page, and only when FIRECRAWL_API_KEY is set (it shares
# the US account's credits). The Apify Best Sellers charts are amazon.com only; India's charts come from the product scraper. Flipkart category listings and creator tracking (the 26 approved YouTube wholesale channels) are on.
make ingestion-engine MARKET=IN INGESTION_QUERY_CATEGORIES=india_generic FLIPKART_COLLECTOR_ENABLED=true \
  AMAZON_BESTSELLERS_ENABLED=false CREATOR_TRACKING_ENABLED=true
make forecasting-engine MARKET=IN
