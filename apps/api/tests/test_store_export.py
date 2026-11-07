"""The approved competitor stores as JSON for the product scraper (app/tasks/store_export.py): approved stores only, a dropped one
flagged blocked, the fields the scraper reads, a dated copy and latest."""

import json
from datetime import datetime, timezone

from app.config import settings
from app.tasks.store_export import export_store_targets


async def test_the_export_lists_approved_stores_with_what_the_scraper_needs(admin_conn, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "store_export_dir", str(tmp_path))
    await admin_conn.execute(
        "INSERT INTO collector_scrape_targets (domain, source, status, kind, use_llm, consecutive_failures, blocked_at) VALUES "
        "('zxshop.com', 'admin', 'approved', 'shopify', false, 0, NULL), ('zxgone.com', 'admin', 'approved', 'generic', true, 3, now()), "
        "('zxpending.com', 'client', 'pending', 'unknown', false, 0, NULL)")
    try:
        result = await export_store_targets()
        market = settings.market.lower()
        dated = tmp_path / f"output/stores/dt={datetime.now(timezone.utc):%Y-%m-%d}/stores_{market}.json"
        latest = tmp_path / f"output/stores/latest_{market}.json"
        assert dated.read_text() == latest.read_text()
        doc = json.loads(latest.read_text())
        ours = {s["domain"]: s for s in doc["stores"] if s["domain"].startswith("zx")}
        assert doc["market"] == market and set(ours) == {"zxshop.com", "zxgone.com"}  # a pending store is not read
        assert ours["zxshop.com"]["kind"] == "shopify" and ours["zxshop.com"]["blocked"] is False
        assert ours["zxgone.com"]["blocked"] is True and ours["zxgone.com"]["consecutive_failures"] == 3 and ours["zxgone.com"]["use_llm"]
        assert set(ours["zxshop.com"]) == {"domain", "kind", "allow_stealth", "use_llm", "product_url_pattern", "locale_path",
                                           "consecutive_failures", "catalogue_complete", "blocked"}
        assert result["stores"] == len(doc["stores"])
    finally:
        await admin_conn.execute("DELETE FROM collector_scrape_targets WHERE domain LIKE 'zx%'")


async def test_nothing_is_written_without_a_bucket_or_a_folder(monkeypatch):
    monkeypatch.setattr(settings, "store_export_dir", "")
    monkeypatch.setattr(settings, "raw_archive_bucket", "")
    assert (await export_store_targets())["skipped_disabled"] is True
