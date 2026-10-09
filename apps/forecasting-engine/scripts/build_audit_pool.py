"""A second keyword list, chosen WITHOUT looking at how keywords performed. Spends DataForSEO money.

    python scripts/build_audit_pool.py --cap 3

Why: build_keyword_universe.py takes each seed's biggest keywords by CURRENT volume, so a keyword that exploded in
the last year is always in the list and one that stayed small or died mostly is not. A model trained and tested on
that list can learn the selection ("small and noisy -> will explode") instead of search behaviour; the first test
scored a suspicious 98% (docs/SEARCH_DEMAND_MODEL_REPORT.md). Here every seed gives two windows of 40 keywords at
a random place in DataForSEO's ALPHABETICAL order, which has nothing to do with growth, so it can test whatever the
first list trained.

Output: --data-dir/universe.json in the same format, ready for backfill_search_history.py --data-dir <same>.
Keywords already in the main list are skipped. Hard cap and balance check as in build_keyword_universe.py.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import random
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.keyword_universe import MIN_VOLUME, SEEDS, Spend, keep, merge, request_body, unambiguous  # noqa: E402
from app.raw_archive import archive  # noqa: E402

BASE = "https://api.dataforseo.com/v3"
SOURCE = "dataforseo_keyword_suggestions_audit"
WINDOWS, ROWS = 2, 40


def totals(raw_dir: Path) -> dict[str, int]:
    """seed -> how many keywords match (all volume bands added up), from the responses the main list archived."""
    per_band: dict[tuple[str, str], int] = {}
    for path in sorted(raw_dir.rglob("*.json.gz")):  # sorted by time: a re-run of the same call overwrites the earlier one
        doc = json.loads(gzip.decompress(path.read_bytes()))
        result = ((doc["data"].get("tasks") or [{}])[0].get("result") or [{}])[0]
        if "seed" in doc and result.get("total_count") is not None:
            per_band[(doc["seed"], str(doc["band"]))] = int(result["total_count"])
    out: dict[str, int] = {}
    for (seed, _), count in per_band.items():
        out[seed] = out.get(seed, 0) + count
    return out


async def balance(client: httpx.AsyncClient) -> float:
    body = (await client.get(f"{BASE}/appendix/user_data")).json()
    return float(body["tasks"][0]["result"][0]["money"]["balance"])


async def main(cap: float, data_dir: Path, raw_dir: Path, main_dir: Path) -> None:
    if not settings.dataforseo_connector_enabled or not settings.dataforseo_login or not settings.dataforseo_password:
        raise SystemExit("DataForSEO is off or has no credentials (DATAFORSEO_CONNECTOR_ENABLED / LOGIN / PASSWORD).")
    data_dir.mkdir(parents=True, exist_ok=True)
    matching = totals(raw_dir)
    main_list = {r["keyword"] for r in json.loads((main_dir / "universe.json").read_text())}
    spend, universe = Spend(cap), {}
    async with httpx.AsyncClient(auth=(settings.dataforseo_login, settings.dataforseo_password), timeout=120.0) as client:
        before = await balance(client)
        print(f"balance before ${before:.4f}; cap ${cap:.2f}")
        for category, seeds in SEEDS.items():
            for seed in seeds:
                rng = random.Random(f"audit-{seed}")
                for w in range(WINDOWS):
                    if not spend.allows(ROWS):
                        raise SystemExit(f"cap reached at {category}/{seed}")
                    body = request_body(seed, MIN_VOLUME, None, ROWS)
                    body.update(order_by=["keyword,asc"], offset=rng.randint(0, max(0, matching[seed] - ROWS)))
                    task = ((await client.post(f"{BASE}/dataforseo_labs/google/keyword_suggestions/live", json=[body])).json().get("tasks") or [{}])[0]
                    await archive("api", SOURCE, task, category=category, seed=seed, window=w)
                    spend.add(float(task.get("cost") or 0))
                    if task.get("status_code") != 20000:
                        print(f"  FAILED {seed} window {w}: {task.get('status_code')} {task.get('status_message')}")
                        continue
                    items = ((task.get("result") or [{}])[0]).get("items") or []
                    rows = [r for r in (keep(it) for it in items) if r and r["keyword"] not in main_list]
                    merge(universe, category, seed, rows)
        after = await balance(client)
    rows = unambiguous(universe)
    (data_dir / "universe.json").write_text(json.dumps(rows))
    print(f"{len(rows)} keywords; spent ${spend.spent:.4f} by the responses; balance change ${before - after:.4f}; saved {data_dir / 'universe.json'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap", type=float, required=True)
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "trend-intel-data" / "audit-pool")
    parser.add_argument("--raw-dir", type=Path, default=Path.home() / "trend-intel-data" / "raw-suggestions")
    parser.add_argument("--main-dir", type=Path, default=Path.home() / "trend-intel-data" / "keyword-universe")
    args = parser.parse_args()
    asyncio.run(main(args.cap, args.data_dir, args.raw_dir, args.main_dir))
