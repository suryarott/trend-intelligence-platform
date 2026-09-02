"""Real, live verification of the Google Trends connector — unlike Reddit
(which needs credentials this environment doesn't have), pytrends needs
no account/key at all, so this is a genuine end-to-end test against the
real trends.google.com backend, not a mock.

Requires GOOGLE_TRENDS_CONNECTOR_ENABLED=true in the environment this
runs in — 404s/skips honestly otherwise (see app/connectors/google_trends.py),
same as every other "disabled by default" integration in this codebase.

Run inside the compose stack, with the flag turned on for this one run:

    docker compose exec -e GOOGLE_TRENDS_CONNECTOR_ENABLED=true api python -m scripts.google_trends_ingestion_smoke_test
"""

import asyncio

from sqlalchemy import select

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.ingestion.google_trends import SOURCE_NAME, ingest_google_trends
from app.models import RawSignal, TrendSource


async def main() -> None:
    if not settings.google_trends_connector_enabled:
        print(
            "SKIP: GOOGLE_TRENDS_CONNECTOR_ENABLED is not set for this run — this is a "
            "real-network test, not something to run by accident. See this script's own "
            "docstring for the exact command."
        )
        return

    async with fresh_worker_session() as db:
        before = await db.scalar(select(TrendSource).where(TrendSource.name == SOURCE_NAME))
        assert before is not None, "FAIL: google_trends row not seeded — check migration 0013"

    async with fresh_worker_session() as db:
        result = await ingest_google_trends(db)

    assert not result.get("skipped_disabled"), f"FAIL: reported disabled despite the flag being on — {result}"
    print(f"PASS: ingest_google_trends ran against the real trends.google.com backend — {result}")

    if result["failed_keywords"]:
        print(f"NOTE: {len(result['failed_keywords'])} keyword(s) failed this run (network/rate-limit — see connector docstring): {result['failed_keywords']}")

    assert result["inserted"] > 0 or result["skipped_existing"] > 0, (
        f"FAIL: neither inserted nor skipped_existing — every keyword failed. {result}"
    )
    print(f"PASS: at least one real signal reached raw_signals (inserted={result['inserted']}, already-seen={result['skipped_existing']})")

    async with fresh_worker_session() as db:
        rows = (
            (await db.execute(select(RawSignal).where(RawSignal.source == SOURCE_NAME).limit(5)))
            .scalars()
            .all()
        )
        for row in rows:
            print(f"  · {row.raw_text!r} (engagement={row.engagement}, language={row.language}, spam={row.is_spam})")

        source = await db.scalar(select(TrendSource).where(TrendSource.name == SOURCE_NAME))
        # At least one keyword succeeded (asserted above), so _record_run()
        # should have marked this a real success, not a failure streak.
        assert source.status == "UP", f"FAIL: expected trend_sources.status='UP' after a successful run, got {source.status!r}"
        print(f"PASS: trend_sources row updated — status={source.status!r}, last_success_at={source.last_success_at}")

    print("\nGoogle Trends is live: real search-interest data is reaching raw_signals.")
    print("Run the seed_list-style ingestion pipeline (run_ingestion_pipeline) next to let it flow into trend detection.")


if __name__ == "__main__":
    asyncio.run(main())
