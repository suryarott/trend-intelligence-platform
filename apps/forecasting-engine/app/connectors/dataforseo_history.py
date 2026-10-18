"""DataForSEO Labs `historical_search_volume` — up to 94 months of monthly searches per keyword, for the seasonal outlook
(app/seasonal_outlook.py). $0.012 a call plus $0.00012 a keyword returned, up to 700 keywords a call (docs/DATAFORSEO_TRAINING_DATA_PLAN.md).
The clickstream connector next door gives only 12 months, too few to see what the same stretch did in the last two years.

Same switches as every DataForSEO call here: off unless DATAFORSEO_CONNECTOR_ENABLED, a daily keyword budget in Redis, each raw response
archived to S3, the real `cost` of each response counted. Months come back NEWEST first; app/search_history.py puts them oldest first.
"""

from __future__ import annotations

import httpx

from app.config import MARKET, settings
from app.quota import try_reserve
from app.raw_archive import archive
from app.search_history import SOURCE, batches, parse_items

API_URL = "https://api.dataforseo.com/v3/dataforseo_labs/google/historical_search_volume/live"
LOCATION_CODE = MARKET.location_code
LANGUAGE_CODE = "en"


class DataForSeoHistoryConnector:
    def __init__(self) -> None:
        if not settings.dataforseo_connector_enabled:
            raise RuntimeError("DataForSEO connector is disabled (dataforseo_connector_enabled=False).")
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise RuntimeError("dataforseo_connector_enabled=True but dataforseo_login and/or dataforseo_password is not set.")
        self.cost_usd = 0.0

    async def fetch(self, keywords: list[str]) -> tuple[list[dict], list[str]]:
        """([{keyword, cpc, competition, months}], errors): one record per keyword asked for, with empty months when Google has nothing
        for it. A batch that fails is skipped and reported; the others still run."""
        records: list[dict] = []
        errors: list[str] = []
        auth = (settings.dataforseo_login, settings.dataforseo_password)
        for chunk in batches(keywords):
            if not await try_reserve("dataforseo_history", settings.dataforseo_daily_keyword_budget, period="day", cost=len(chunk)):
                errors.append(f"daily keyword budget exhausted before a {len(chunk)}-keyword batch could run")
                break
            payload = [{"keywords": chunk, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE}]
            try:
                async with httpx.AsyncClient(auth=auth, timeout=60.0) as client:
                    body = (await client.post(API_URL, json=payload)).json()
            except Exception as exc:  # noqa: BLE001 — one batch's network or parse failure must not lose the others
                errors.append(str(exc))
                continue
            await archive("api", SOURCE, body)
            task = (body.get("tasks") or [{}])[0]
            self.cost_usd += float(task.get("cost") or 0)
            if task.get("status_code") != 20000:
                errors.append(f"DataForSEO task error {task.get('status_code')}: {task.get('status_message')}")
                continue
            records.extend(parse_items(chunk, body))
        return records, errors
