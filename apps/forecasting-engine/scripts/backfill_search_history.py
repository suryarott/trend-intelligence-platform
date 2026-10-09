"""Downloads monthly search history for the keyword list. Spends DataForSEO money.

    python scripts/backfill_search_history.py --cap 8 [--limit 1400]

Reads universe.json written by build_keyword_universe.py, asks for 700 keywords per call, and appends one
line per keyword to --data-dir/history.jsonl (the working copy the training script reads). Each raw response
also goes to S3 through app.raw_archive when RAW_ARCHIVE_BUCKET is set: that is the record of what was paid
for. Resumable: keywords already in history.jsonl are skipped, so a crash costs at most one call. Stops
before a call that could take the run over `--cap` dollars; checks the balance (free) before and after.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.keyword_universe import COST_PER_CALL, COST_PER_ROW, LANGUAGE_CODE, LOCATION_CODE, Spend  # noqa: E402
from app.raw_archive import archive  # noqa: E402
from app.search_history import SOURCE, batches, parse_items  # noqa: E402

BASE = "https://api.dataforseo.com/v3"


def append(path: Path, lines: list[str]) -> None:
    """Appended, retried: a paid response must not be lost to a transient Windows file error."""
    for attempt in range(6):
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write("".join(line + "\n" for line in lines))
            return
        except OSError:
            if attempt == 5:
                raise
            time.sleep(0.5 * (attempt + 1))


async def balance(client: httpx.AsyncClient) -> float:
    body = (await client.get(f"{BASE}/appendix/user_data")).json()
    return float(body["tasks"][0]["result"][0]["money"]["balance"])


async def main(cap: float, limit: int | None, data_dir: Path) -> None:
    if not settings.dataforseo_connector_enabled or not settings.dataforseo_login or not settings.dataforseo_password:
        raise SystemExit("DataForSEO is off or has no credentials (DATAFORSEO_CONNECTOR_ENABLED / LOGIN / PASSWORD).")
    universe = json.loads((data_dir / "universe.json").read_text())
    history = data_dir / "history.jsonl"
    done = {json.loads(line)["keyword"] for line in history.read_text(encoding="utf-8").splitlines() if line} if history.exists() else set()
    todo = [r["keyword"] for r in universe if r["keyword"] not in done]
    if limit is not None:
        todo = todo[:limit]
    meta = {r["keyword"]: r for r in universe}
    spend = Spend(cap)

    async with httpx.AsyncClient(auth=(settings.dataforseo_login, settings.dataforseo_password), timeout=180.0) as client:
        before = await balance(client)
        print(f"{len(done)} keywords already downloaded, {len(todo)} to go in {len(batches(todo))} calls; balance ${before:.4f}; cap ${cap:.2f}")
        stopped = False
        for n, batch in enumerate(batches(todo), 1):
            if not spend.allows(len(batch)):
                stopped = True
                break
            body = (await client.post(f"{BASE}/dataforseo_labs/google/historical_search_volume/live",
                                      json=[{"keywords": batch, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE}])).json()
            await archive("api", SOURCE, body, batch=n)
            task = (body.get("tasks") or [{}])[0]
            spend.add(float(task.get("cost") or 0))
            if task.get("status_code") != 20000:
                print(f"  FAILED call {n}: {task.get('status_code')} {task.get('status_message')}")
                continue
            records = parse_items(batch, body)
            for r in records:
                r["category"] = meta[r["keyword"]]["category"]
            append(history, [json.dumps(r) for r in records])
            got = sum(1 for r in records if r["months"])
            print(f"  call {n}: {got}/{len(batch)} keywords had history (spent ${spend.spent:.4f})")
        after = await balance(client)

    print(f"\n{'STOPPED at the cap' if stopped else 'finished'}; spent ${spend.spent:.4f} by the responses; balance change ${before - after:.4f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap", type=float, required=True, help="most dollars to spend in this run")
    parser.add_argument("--limit", type=int, default=None, help="only this many keywords (a trial run)")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "trend-intel-data" / "keyword-universe")
    args = parser.parse_args()
    asyncio.run(main(args.cap, args.limit, args.data_dir))
