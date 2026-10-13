"""Production held two trends with 99.7% of all signals, built before signals were embedded from their topic words
(app/signal_text.py). That change only fixes NEW signals; the regroup brings the stored ones up to date, retires the
trends that were only a pile of unrelated signals and takes them off every client's screen."""

import uuid

from app.tasks import trend_cleanup

TENT, OLD = 1, 0


def _vec(hot: int) -> str:
    v = [0.0] * 384
    v[hot] = 1.0
    return "[" + ",".join(str(x) for x in v) + "]"


class TopicEmbedder:
    """Every camping-tent text lands on one vector; any other text gets a vector of its own."""

    def __init__(self):
        self.seen: list[str] = []
        self.own: dict[str, int] = {}

    async def embed_document(self, text):
        self.seen.append(text)
        if "tent" in text:
            hot = TENT
        else:
            hot = self.own.setdefault(text, 10 + len(self.own) % 370)
        vector = [0.0] * 384
        vector[hot] = 1.0
        return vector


async def _scene(admin_conn, make_org, make_trend):
    tag = f"rg{uuid.uuid4().hex[:8]}"
    org_id = await make_org()
    product = await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Tent', 'manual', 'active') RETURNING id", org_id)
    kept = await make_trend(f"{tag} kept", status="validated", signal_count=5)
    junk = await make_trend(f"{tag} junk", status="validated", signal_count=6)
    junk_b = await make_trend(f"{tag} junk b", status="validated", signal_count=5)  # the client already acted on this one

    async def signal(i, text, trend_id, spam=False):
        await admin_conn.execute(
            "INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, trend_id, embedding) VALUES ('google_trends', $1, $2, 'en', $3, $4, $5::vector)",
            f"{tag}-{i}", text, spam, trend_id, _vec(OLD))  # every stored vector is the OLD space: one shared direction

    for i in range(5):
        await signal(i, f"TikTok: camping tent review {i} tent", kept)
    for i in range(6):
        await signal(10 + i, f"TikTok: unrelated topic number {i} {tag}", junk)
    for i in range(5):
        await signal(30 + i, f"TikTok: other unrelated topic {i} {tag}", junk_b)
    await signal(20, "TikTok: another loose topic", None)  # not in any trend
    await signal(21, "TikTok: spam tent", None, spam=True)

    async def opportunity(trend_id, status="active"):
        score = await admin_conn.fetchval(
            "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, scoring_rules_version, computed_at) "
            "VALUES ($1, $2, 60, 70, 65, 'v1', now()) RETURNING id", trend_id, org_id)
        await admin_conn.execute(
            "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
            "SELECT $1, $2, $3, 0.8, 0.8, 0, 1 WHERE NOT EXISTS (SELECT 1 FROM trend_product_mapping WHERE trend_id = $1 AND product_id = $2)", trend_id, product, org_id)
        return await admin_conn.fetchval(
            "INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action, status) VALUES ($1, $2, $3, 'TEST', $4) RETURNING id", score, org_id, trend_id, status)

    opps = {"kept": await opportunity(kept), "junk": await opportunity(junk), "junk_acted": await opportunity(junk_b, status="acted")}
    return tag, org_id, kept, junk, opps


async def _cleanup(admin_conn, tag):
    await admin_conn.execute("UPDATE raw_signals SET trend_id = NULL WHERE external_id LIKE $1", f"{tag}-%")
    await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")


async def test_a_dry_run_reports_each_trend_and_writes_nothing(admin_conn, make_org, make_trend, monkeypatch):
    tag, _org, _kept, junk, opps = await _scene(admin_conn, make_org, make_trend)
    embedder = TopicEmbedder()
    monkeypatch.setattr(trend_cleanup, "get_embedding_client", lambda: embedder)
    try:
        result = await trend_cleanup.regroup_incoherent_trends()
        mine = {r["trend"]: r for r in result["trends"] if r["trend"].startswith(tag)}
        assert mine[f"{tag} kept"] == {"trend": f"{tag} kept", "signals": 5, "on_topic_share": 1.0, "retire": False}
        assert mine[f"{tag} junk"] == {"trend": f"{tag} junk", "signals": 6, "on_topic_share": 0.0, "retire": True}
        assert result["apply"] is False and "mappings_removed" not in result
        assert all(not text.startswith("TikTok:") for text in embedder.seen)  # read as topic words, without the platform label

        assert await admin_conn.fetchval("SELECT status FROM trends WHERE id = $1", junk) == "validated"
        assert await admin_conn.fetchval("SELECT count(*) FROM raw_signals WHERE trend_id = $1", junk) == 6
        assert await admin_conn.fetchval("SELECT count(*) FROM raw_signals WHERE external_id LIKE $1 AND embedding = $2::vector", f"{tag}-%", _vec(OLD)) == 18
        assert await admin_conn.fetchval("SELECT count(*) FROM trend_product_mapping WHERE trend_id = $1", junk) == 1
        assert await admin_conn.fetchval("SELECT status FROM opportunities WHERE id = $1", opps["junk"]) == "active"
    finally:
        await _cleanup(admin_conn, tag)


async def test_applying_retires_the_pile_keeps_the_topic_and_takes_the_pile_off_the_clients_screens(admin_conn, make_org, make_trend, monkeypatch):
    tag, _org, kept, junk, opps = await _scene(admin_conn, make_org, make_trend)
    monkeypatch.setattr(trend_cleanup, "get_embedding_client", lambda: TopicEmbedder())
    try:
        result = await trend_cleanup.regroup_incoherent_trends(apply=True)
        assert result["trends_retired"] >= 1 and result["signals_released"] >= 6 and result["mappings_removed"] >= 1 and result["opportunities_expired"] >= 1

        retired = await admin_conn.fetchrow("SELECT status, signal_count, source_count, centroid_embedding IS NULL AS no_centre, attributes FROM trends WHERE id = $1", junk)
        assert retired["status"] == "merged" and retired["signal_count"] == 0 and retired["no_centre"] and "regroup" in str(retired["attributes"])
        assert await admin_conn.fetchval("SELECT count(*) FROM raw_signals WHERE external_id LIKE $1 AND trend_id IS NULL", f"{tag}-1_") == 6  # released, to be grouped again

        live = await admin_conn.fetchrow("SELECT status, signal_count, centroid_embedding::text AS centre FROM trends WHERE id = $1", kept)
        assert live["status"] == "validated" and live["signal_count"] == 5
        centre = [float(x) for x in live["centre"].strip("[]").split(",")]
        assert abs(centre[TENT] - 1.0) < 1e-6 and abs(centre[OLD]) < 1e-6  # the centre moved to the new space

        assert await admin_conn.fetchval("SELECT count(*) FROM raw_signals WHERE external_id LIKE $1 AND embedding = $2::vector", f"{tag}-%", _vec(OLD)) == 1  # only the spam signal keeps its old vector
        assert await admin_conn.fetchval("SELECT count(*) FROM trend_product_mapping WHERE trend_id = $1", junk) == 0
        assert await admin_conn.fetchval("SELECT count(*) FROM trend_product_mapping WHERE trend_id = $1", kept) == 1
        statuses = {r["id"]: r["status"] for r in await admin_conn.fetch("SELECT id, status FROM opportunities WHERE id = ANY($1)", list(opps.values()))}
        assert statuses == {opps["kept"]: "active", opps["junk"]: "expired", opps["junk_acted"]: "acted"}  # the client's own decision stays

        again = await trend_cleanup.regroup_incoherent_trends(apply=True)
        assert [r["trend"] for r in again["trends"] if r["trend"].startswith(tag)] == [f"{tag} kept"]
        assert again["mappings_removed"] == 0 and again["opportunities_expired"] == 0
    finally:
        await _cleanup(admin_conn, tag)
