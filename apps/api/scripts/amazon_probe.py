"""One-off probe (docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md). Run INSIDE the api container: docker exec -i <api> python - '["yoga mat"]' 50 < apps/api/scripts/amazon_probe.py
(credentials come from its environment, never printed; about $0.003 a phrase).
Amazon US search results for the given phrases through DataForSEO's Merchant API (task_post, then task_get). Prints one JSON object:
{"cost": total, "searches": {phrase: {"cost", "n", "items": [compact listing, ...]}}, "keys": [field names seen on a listing]}."""
import asyncio, json, sys

import httpx

sys.path.insert(0, "/app")
from app.config import settings  # noqa: E402

BASE = "https://api.dataforseo.com/v3/merchant/amazon/products"
PHRASES = json.loads(sys.argv[1])
DEPTH = int(sys.argv[2]) if len(sys.argv) > 2 else 50


async def main():
    auth = (settings.dataforseo_login, settings.dataforseo_password)
    out = {"cost": 0.0, "searches": {}, "keys": set()}
    async with httpx.AsyncClient(auth=auth, timeout=60.0) as c:
        post = await c.post(f"{BASE}/task_post", json=[{"keyword": p, "location_code": 2840, "language_code": "en_US", "depth": DEPTH, "priority": 2} for p in PHRASES])
        body = post.json()
        ids = {}
        for task, phrase in zip(body.get("tasks") or [], PHRASES):
            out["cost"] += float(task.get("cost") or 0)
            if task.get("status_code") == 20100:
                ids[phrase] = task["id"]
            else:
                out["searches"][phrase] = {"error": f"{task.get('status_code')} {task.get('status_message')}"}
        pending = dict(ids)
        for _ in range(40):  # up to ~4 minutes
            if not pending:
                break
            await asyncio.sleep(6)
            for phrase, tid in list(pending.items()):
                r = (await c.get(f"{BASE}/task_get/advanced/{tid}")).json()
                task = (r.get("tasks") or [{}])[0]
                if task.get("status_code") in (40601, 40602):
                    continue
                pending.pop(phrase)
                if task.get("status_code") != 20000:
                    out["searches"][phrase] = {"error": f"{task.get('status_code')} {task.get('status_message')}"}
                    continue
                result = (task.get("result") or [{}])[0]
                items = []
                for it in result.get("items") or []:
                    out["keys"].update(it.keys())
                    items.append({
                        "type": it.get("type"), "rank": it.get("rank_absolute"), "title": (it.get("title") or "")[:90], "price": it.get("price_from"),
                        "rating": (it.get("rating") or {}).get("value"), "votes": (it.get("rating") or {}).get("votes_count"),
                        "bought": it.get("bought_past_month"), "best_seller": it.get("is_best_seller"), "choice": it.get("is_amazon_choice"), "asin": it.get("data_asin"),
                    })
                out["searches"][phrase] = {"n": len(items), "items": items, "check_url": (result.get("check_url") or "")[:80]}
        for phrase in pending:
            out["searches"][phrase] = {"error": "still queued after 4 minutes"}
    out["keys"] = sorted(out["keys"])
    out["cost"] = round(out["cost"], 4)
    print(json.dumps(out))


asyncio.run(main())
