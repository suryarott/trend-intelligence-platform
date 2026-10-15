"""Virality of a search phrase (app/phrase_virality.py, app/tasks/phrase_virality.py): the trend-strength formula's six inputs worked out
from the phrase's own signals, the score, and the daily task that stores it (AI answers kept, novelty kept 30 days, stale phrases dropped)."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app import phrase_virality as pv
from app.llm import ClassificationResult
from app.tasks import phrase_virality as task

NOW = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)
WEIGHTS = {"velocity": 0.30, "persistence": 0.20, "source_confirmation": 0.20, "commercial_intent": 0.15, "novelty": 0.10, "volatility_penalty": -0.15}


def days_ago(*days):
    return [NOW - timedelta(days=d) for d in days]


def test_velocity_is_the_fastest_weekly_growth_the_platforms_count_with_ten_percent_full_strength():
    assert pv.velocity({"TikTok hashtag posts": 4.0, "Google weekly interest": 1.0}) == (0.4, "TikTok hashtag posts +4.0% a week")
    assert pv.velocity({"Google weekly interest": 25.0}) == (1.0, "Google weekly interest +25.0% a week")  # capped
    assert pv.velocity({"Instagram hashtag posts": -3.0}) == (0.0, "Instagram hashtag posts -3.0% a week")  # shrinking: no velocity
    assert pv.velocity({}) == (0.0, "no platform count yet")


def test_persistence_is_days_since_the_first_signal_over_ninety():
    assert pv.persistence(days_ago(45, 3), NOW, 90) == 0.5
    assert pv.persistence(days_ago(200), NOW, 90) == 1.0 and pv.persistence([], NOW, 90) == 0.0


def test_source_confirmation_counts_the_ingestion_trio():
    assert pv.source_confirmation(["apify_tiktok", "apify_youtube", "apify_reddit"]) == pytest.approx(1 / 3)  # one family
    assert pv.source_confirmation(["google_trends", "dataforseo_keywords", "apify_tiktok", "seed_list"]) == 1.0
    assert pv.source_confirmation([]) == 0.0


def test_volatility_is_how_much_googles_weekly_interest_swings_over_eight_weeks():
    assert pv.volatility([10, 99, 99] + [50] * 8)[0] == 0.0  # only the last 8 weeks count: flat
    value, basis = pv.volatility([40, 60] * 4)
    assert value == pytest.approx(0.2) and basis == "Google weekly interest over 8 weeks swings 20% around its average"
    assert pv.volatility([0, 0, 90, 0, 0, 0, 0, 0])[0] == 1.0  # one spike: capped
    assert pv.volatility([50]) == (0.0, "no Google weekly interest yet") and pv.volatility([])[0] == 0.0


def test_the_score_is_the_weighted_sum_scaled_so_full_strength_is_100_and_never_below_zero():
    inputs = {"velocity": 0.4, "persistence": 0.5, "source_confirmation": 2 / 3, "commercial_intent": 0.25, "novelty": 0.6, "volatility_penalty": 0.2}
    assert pv.score(inputs, WEIGHTS) == round(100 * (0.12 + 0.10 + 0.4 / 3 + 0.0375 + 0.06 - 0.03) / 0.95, 1)  # scaled by the positive weights
    assert pv.score({k: 1.0 for k in inputs} | {"volatility_penalty": 0.0}, WEIGHTS) == 100.0  # full strength reaches 100, not 95
    assert pv.score({k: 0.0 for k in inputs} | {"volatility_penalty": 1.0}, WEIGHTS) == 0.0


class FakeLLM:
    def __init__(self):
        self.classified, self.novelty_asked = [], []

    async def classify(self, text, taxonomy, multi_label=True, max_labels=None):
        self.classified.append(text)
        return ClassificationResult(["purchase_intent"] if "buy" in text else ["other"], 0.9)

    async def score_novelty(self, name):
        self.novelty_asked.append(name)
        return 0.7


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(task, "get_llm_client", lambda: fake)
    return fake


async def test_the_task_stores_every_client_phrase_keeps_ai_answers_and_drops_phrases_nobody_searches(admin_conn, llm):
    tag = uuid.uuid4().hex[:6]
    phrase, quiet = f"dog bed {tag}", f"quiet thing {tag}"
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ($1, 0), ($2, 1)", phrase, quiet)
    await admin_conn.execute(
        "INSERT INTO phrase_virality (phrase, signals, velocity, persistence, source_confirmation, commercial_intent, novelty, volatility_penalty, score) "
        "VALUES ($1, 1, 0, 0, 0, 0, 0, 0, 0)", f"gone {tag}")
    for i, (source, text, days) in enumerate([("google_trends", "where to buy a dog bed", 1), ("apify_tiktok", "my dog loves it", 2),
                                              ("dataforseo_keywords", "dog bed", 40), ("apify_youtube", "buy this bed", 3)]):
        await admin_conn.execute(
            "INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, query, observed_at) VALUES ($1, $2, $3, 'en', false, $4, now() - make_interval(days => $5))",
            source, f"pv-{tag}-{i}", text, phrase, days)
    await admin_conn.execute("INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, query) VALUES ('apify_x', $1, 'buy buy spam', 'en', true, $2)",
                             f"pv-{tag}-spam", phrase)
    try:
        out = await task.compute_phrase_virality()
        assert out["computed"] == 2 and out["failed"] == 0
        row = await admin_conn.fetchrow("SELECT * FROM phrase_virality WHERE phrase = $1", phrase)
        assert row["signals"] == 4  # the spam signal is not one
        assert row["source_confirmation"] == 1.0 and row["commercial_intent"] == 0.5  # 2 of 4 with buying language
        assert row["velocity"] == 0.0 and row["persistence"] == pytest.approx(40 / 90, abs=0.02)  # no platform count for it: no velocity
        assert json.loads(row["basis"]) == {"velocity": "no platform count yet", "volatility": "no Google weekly interest yet"}
        assert row["novelty"] == 0.7 and row["novelty_scored_at"] is not None and 0 < row["score"] <= 100
        assert await admin_conn.fetchval("SELECT count(*) FROM raw_signals WHERE external_id LIKE $1 AND has_purchase_intent IS NOT NULL", f"pv-{tag}-%") == 4
        quiet_row = await admin_conn.fetchrow("SELECT signals, commercial_intent FROM phrase_virality WHERE phrase = $1", quiet)
        assert tuple(quiet_row) == (0, 0.5)  # no signals: stored, neutral intent
        assert await admin_conn.fetchval("SELECT count(*) FROM phrase_virality WHERE phrase = $1", f"gone {tag}") == 0

        llm.classified.clear(), llm.novelty_asked.clear()
        await task.compute_phrase_virality()
        assert llm.classified == [] and llm.novelty_asked == []  # answers kept: nothing asked twice
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"pv-{tag}-%")
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase LIKE $1", f"%{tag}")
        await admin_conn.execute("DELETE FROM collector_seed_keywords")


async def test_novelty_is_asked_again_after_thirty_days_and_a_failed_answer_stays_neutral(admin_conn, llm, monkeypatch):
    phrase = f"lamp {uuid.uuid4().hex[:6]}"
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ($1, 0)", phrase)
    await admin_conn.execute(
        "INSERT INTO phrase_virality (phrase, signals, velocity, persistence, source_confirmation, commercial_intent, novelty, novelty_scored_at, volatility_penalty, score) "
        "VALUES ($1, 0, 0, 0, 0, 0.5, 0.2, now() - interval '31 days', 0, 0)", phrase)
    try:
        await task.compute_phrase_virality()
        assert llm.novelty_asked == [phrase] and await admin_conn.fetchval("SELECT novelty FROM phrase_virality WHERE phrase = $1", phrase) == 0.7

        async def broken(name):
            raise RuntimeError("model down")

        await admin_conn.execute("UPDATE phrase_virality SET novelty_scored_at = now() - interval '40 days' WHERE phrase = $1", phrase)
        monkeypatch.setattr(llm, "score_novelty", broken)
        await task.compute_phrase_virality()
        row = await admin_conn.fetchrow("SELECT novelty, novelty_scored_at FROM phrase_virality WHERE phrase = $1", phrase)
        assert (row["novelty"], row["novelty_scored_at"]) == (0.5, None)  # neutral, and asked again next run
    finally:
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase = $1", phrase)
        await admin_conn.execute("DELETE FROM collector_seed_keywords")


async def test_intent_stays_neutral_when_the_ai_answers_for_no_signal(admin_conn, llm, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    phrase = f"rug {tag}"

    async def broken(*_a, **_k):
        raise RuntimeError("model down")

    monkeypatch.setattr(llm, "classify", broken)
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ($1, 0)", phrase)
    await admin_conn.execute("INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam, query) VALUES ('google_trends', $1, 'buy a rug', 'en', false, $2)",
                             f"pv-{tag}-0", phrase)
    try:
        await task.compute_phrase_virality()
        row = await admin_conn.fetchrow("SELECT signals, commercial_intent FROM phrase_virality WHERE phrase = $1", phrase)
        assert tuple(row) == (1, 0.5)  # unknown, not "no buying intent"
        assert await admin_conn.fetchval("SELECT has_purchase_intent FROM raw_signals WHERE external_id = $1", f"pv-{tag}-0") is None  # asked again next run
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"pv-{tag}-%")
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase = $1", phrase)
        await admin_conn.execute("DELETE FROM collector_seed_keywords")



async def test_velocity_and_volatility_come_from_hashtag_counts_and_googles_weekly_interest(admin_conn, llm):
    tag = uuid.uuid4().hex[:6]
    phrase = f"cat tree {tag}"
    hashtag = phrase.replace(" ", "")
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ($1, 0)", phrase)
    for platform, days, posts in [("tiktok", 7, 1000), ("tiktok", 0, 1060), ("instagram", 7, 1000), ("instagram", 0, 1010)]:
        await admin_conn.execute("INSERT INTO social_hashtag_counters (platform, hashtag, posts_total, captured_on) VALUES ($1, $2, $3, current_date - $4::int)",
                                 platform, hashtag, posts, days)
    series = [["2026-08-01", v] for v in [10, 10, 40, 60, 40, 60, 40, 60, 40, 60]]
    await admin_conn.execute("INSERT INTO keyword_market_trends (keyword, status, source, score, metrics, series) VALUES ($1, 'ok', 'dataforseo', 55, $2::jsonb, $3::jsonb)",
                             phrase, json.dumps({"momentum_4w": 0.08}), json.dumps(series))
    try:
        await task.compute_phrase_virality()
        row = await admin_conn.fetchrow("SELECT velocity, volatility_penalty, basis FROM phrase_virality WHERE phrase = $1", phrase)
        assert row["velocity"] == pytest.approx(0.6)  # TikTok +6% a week beats Instagram +1% and Google +2%
        assert row["volatility_penalty"] == pytest.approx(0.2)  # the last 8 weeks of Google interest: 40/60 swings
        basis = json.loads(row["basis"])
        assert basis["velocity"] == "TikTok hashtag posts +6.0% a week" and basis["volatility"].startswith("Google weekly interest over 8 weeks")
    finally:
        await admin_conn.execute("DELETE FROM social_hashtag_counters WHERE hashtag = $1", hashtag)
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", phrase)
        await admin_conn.execute("DELETE FROM phrase_virality WHERE phrase = $1", phrase)
        await admin_conn.execute("DELETE FROM collector_seed_keywords")
