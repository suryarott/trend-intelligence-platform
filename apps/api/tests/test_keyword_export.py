"""The day's search phrases as a CSV for the product scraper (app/tasks/keyword_export.py): clients' phrases first (products, then
rank-tracker phrases), then rising searches, live trends and chart products; each phrase once; the scraper's Watchlist columns; a dated copy and latest."""

import csv
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.tasks.keyword_export import export_keywords


async def test_the_export_lists_client_then_trending_phrases_once_each(admin_conn, make_trend, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "keyword_export_dir", str(tmp_path))
    monkeypatch.setattr(settings, "keyword_export_limit", 100_000)  # other tests' rows must not push ours out
    old = datetime.now(timezone.utc) - timedelta(days=10)
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ('kx dog bed', -2), ('kx cricket bat', -1)")
    await admin_conn.execute("INSERT INTO collector_rank_phrases (phrase, rank) VALUES ('kx memory foam dog bed', 1), ('kx dog bed', 2)")
    await admin_conn.execute(
        "INSERT INTO keyword_market_trends (keyword, status, score, direction, fetched_at) VALUES "
        "('kx Cricket Bat', 'ok', 80, 'rising', now()), ('kx headlamp', 'ok', 70, 'rising', now()), "
        "('kx falling', 'ok', 20, 'falling', now()), ('kx stale rising', 'ok', 90, 'rising', $1)", old - timedelta(days=10))
    await make_trend("kx Pour-Over Coffee", status="validated", lifecycle_stage="EMERGING")
    await make_trend("kx Hiking Gear Demand", status="unvalidated")  # searched without the filler word
    await make_trend("kx dog bed", status="validated")  # already a client phrase: listed once, as the client's
    await make_trend("kx portable speakers are the go-to gift this season", status="validated")  # a sentence, not a phrase
    await make_trend("kx Declining", status="validated", lifecycle_stage="DECLINING")
    await make_trend("kx Merged", status="merged")
    await make_trend("kx Old Trend", status="validated", updated_at=old)
    await admin_conn.execute(
        "INSERT INTO market_product_phrases (asin, phrase, last_seen_on) VALUES ('KX1', 'kx  wireless   earbuds', current_date), "
        "('KX2', 'kx old chart', current_date - 30)")
    try:
        result = await export_keywords()
        dated = tmp_path / f"output/keywords/dt={datetime.now(timezone.utc):%Y-%m-%d}/keywords_{settings.market.lower()}.csv"
        latest = tmp_path / f"output/keywords/latest_{settings.market.lower()}.csv"
        assert dated.read_text() == latest.read_text()
        rows = list(csv.DictReader(latest.open()))
        assert list(rows[0]) == ["kind", "value", "market", "origin", "rank"]
        ours = [(r["value"], r["origin"]) for r in rows if r["value"].lower().startswith("kx")]
        assert ours == [("kx dog bed", "client"), ("kx cricket bat", "client"), ("kx memory foam dog bed", "rank"), ("kx headlamp", "rising"),
                        ("kx pour-over coffee", "trend"), ("kx hiking gear", "trend"), ("kx wireless earbuds", "chart")]
        assert {r["kind"] for r in rows} == {"keyword"} and {r["market"] for r in rows} == {settings.market.lower()}
        assert [int(r["rank"]) for r in rows] == list(range(1, len(rows) + 1)) and result["keywords"] == len(rows)
    finally:
        await admin_conn.execute("DELETE FROM collector_seed_keywords WHERE keyword LIKE 'kx %'")
        await admin_conn.execute("DELETE FROM collector_rank_phrases WHERE phrase LIKE 'kx %'")
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword LIKE 'kx %'")
        await admin_conn.execute("DELETE FROM market_product_phrases WHERE asin LIKE 'KX%'")


async def test_nothing_is_written_without_a_bucket_or_a_folder(monkeypatch):
    monkeypatch.setattr(settings, "keyword_export_dir", "")
    monkeypatch.setattr(settings, "raw_archive_bucket", "")
    assert (await export_keywords())["skipped_disabled"] is True
