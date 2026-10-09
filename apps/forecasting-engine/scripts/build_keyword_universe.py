"""Builds the keyword list for the search-demand growth model. Spends DataForSEO money.

    python scripts/build_keyword_universe.py --cap 12 [--categories pet_supplies,footwear]

Per (seed, volume band) one `keyword_suggestions` call (app/keyword_universe.py has the request,
filters and prices). Stops before a call that could take the run over `--cap` dollars, counting
each response's own `cost`, and checks the account balance (free call) before and after.
Resumable: progress is saved after every call to --data-dir/progress.json and the cap counts the
total across runs. Every raw response goes to S3 through app.raw_archive when RAW_ARCHIVE_BUCKET
is set. Off unless DATAFORSEO_CONNECTOR_ENABLED is on, like every DataForSEO call here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.keyword_universe import BANDS, SEEDS, Spend, keep, merge, request_body, unambiguous  # noqa: E402
from app.raw_archive import archive  # noqa: E402

BASE = "https://api.dataforseo.com/v3"
SOURCE = "dataforseo_keyword_suggestions"


async def balance(client: httpx.AsyncClient) -> float:
    body = (await client.get(f"{BASE}/appendix/user_data")).json()
    return float(body["tasks"][0]["result"][0]["money"]["balance"])


def save(path: Path, state: dict) -> None:
    """Write-then-rename, retried: a paid response must not be lost to a transient Windows file error."""
    tmp = path.with_suffix(".tmp")
    for attempt in range(6):
        try:
            tmp.write_text(json.dumps(state))
            os.replace(tmp, path)
            return
        except OSError:
            if attempt == 5:
                raise
            time.sleep(0.5 * (attempt + 1))


async def main(cap: float, categories: list[str], data_dir: Path) -> None:
    if not settings.dataforseo_connector_enabled or not settings.dataforseo_login or not settings.dataforseo_password:
        raise SystemExit("DataForSEO is off or has no credentials (DATAFORSEO_CONNECTOR_ENABLED / LOGIN / PASSWORD).")
    data_dir.mkdir(parents=True, exist_ok=True)
    progress_file = data_dir / "progress.json"
    state = json.loads(progress_file.read_text()) if progress_file.exists() else {"done": [], "universe": {}, "spent": 0.0}
    spend = Spend(cap)
    spend.spent = state["spent"]

    async with httpx.AsyncClient(auth=(settings.dataforseo_login, settings.dataforseo_password), timeout=120.0) as client:
        before = await balance(client)
        print(f"balance before ${before:.4f}; already spent by earlier runs ${spend.spent:.4f}; cap ${cap:.2f}")
        run_start = spend.spent
        stopped = False
        for category in categories:
            for seed in SEEDS[category]:
                for i, (low, high, rows) in enumerate(BANDS):
                    job = f"{category}|{seed}|{i}"
                    if job in state["done"]:
                        continue
                    if not spend.allows(rows):
                        stopped = True
                        break
                    response = await client.post(f"{BASE}/dataforseo_labs/google/keyword_suggestions/live", json=[request_body(seed, low, high, rows)])
                    body = response.json()
                    await archive("api", SOURCE, body, category=category, seed=seed, band=i)
                    task = (body.get("tasks") or [{}])[0]
                    spend.add(float(task.get("cost") or 0))
                    if task.get("status_code") != 20000:
                        print(f"  FAILED {job}: {task.get('status_code')} {task.get('status_message')}")
                    else:
                        result = (task.get("result") or [{}])[0]
                        kept = [r for r in (keep(it) for it in result.get("items") or []) if r]
                        new = merge(state["universe"], category, seed, kept)
                        state["done"].append(job)
                        print(f"  {job}: {result.get('items_count')} rows, {len(kept)} kept, {new} new  (spent ${spend.spent:.4f})")
                    state["spent"] = spend.spent
                    save(progress_file, state)
                if stopped:
                    break
            if stopped:
                break
        after = await balance(client)

    rows = unambiguous(state["universe"])
    out = data_dir / "universe.json"
    out.write_text(json.dumps(rows))
    key = await archive("keyword-universe", "list", rows)
    per_category: dict[str, int] = {}
    for r in rows:
        per_category[r["category"]] = per_category.get(r["category"], 0) + 1
    print(f"\n{'STOPPED at the cap' if stopped else 'finished'}; {len(rows)} keywords {per_category}")
    print(f"spent this run ${spend.spent - run_start:.4f} by the responses; balance change ${before - after:.4f}; total ${spend.spent:.4f}")
    print(f"saved {out}" + (f" and s3 key {key}" if key else " (no S3 archive)"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap", type=float, required=True, help="most dollars to spend in total across runs")
    parser.add_argument("--categories", default=",".join(SEEDS), help="comma-separated; default all")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "trend-intel-data" / "keyword-universe")
    args = parser.parse_args()
    asyncio.run(main(args.cap, args.categories.split(","), args.data_dir))
