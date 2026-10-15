"""Celery task: compute_phrase_virality — the virality formula (app/phrase_virality.py) for every client search phrase
(collector_seed_keywords), daily. Buying-language labels are asked of the AI for at most INTENT_PER_PHRASE new signals a phrase a run
(each answer is kept on the signal, as the trend score does), and novelty once every 30 days."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import phrase_virality as pv
from app.db import fresh_worker_session
from app.jobs import track_job
from app.llm import PURCHASE_INTENT_TAXONOMY, get_llm_client
from app.insights import _counters_for, hashtag_candidates
from app.models import CollectorSeedKeyword, KeywordMarketTrend, MarketProductPhrase, PhraseVirality, RawSignal, ScoringRule, SocialHashtagCounter
from app.virality import growth_by_platform
from app.scoring_calibration import calibration_value
from app.worker import celery_app

logger = logging.getLogger(__name__)
INTENT_PER_PHRASE = 40
INTENT_CONCURRENCY = 6


@celery_app.task(name="app.tasks.phrase_virality.compute_phrase_virality_task")
def compute_phrase_virality_task() -> dict:
    return asyncio.run(compute_phrase_virality())


async def _intent(signals: list[RawSignal]) -> float:
    """Share of signals with buying language; unlabelled ones (newest first, up to INTENT_PER_PHRASE) are labelled now. 0.5 when none are."""
    unknown = sorted((s for s in signals if s.has_purchase_intent is None), key=lambda s: s.ingested_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    gate = asyncio.Semaphore(INTENT_CONCURRENCY)

    async def label(signal: RawSignal) -> None:
        async with gate:
            try:
                result = await get_llm_client().classify(signal.raw_text, PURCHASE_INTENT_TAXONOMY, multi_label=False, max_labels=1)
                signal.has_purchase_intent = "purchase_intent" in result.labels
            except Exception:  # noqa: BLE001 — left unknown, out of the share
                pass

    await asyncio.gather(*(label(s) for s in unknown[:INTENT_PER_PHRASE]))
    known = [s.has_purchase_intent for s in signals if s.has_purchase_intent is not None]
    return sum(known) / len(known) if known else 0.5


async def phrase_row(db, phrase: str, weights: dict, calibration: dict | None, now: datetime) -> dict:
    signals = (await db.execute(select(RawSignal).where(RawSignal.query == phrase, RawSignal.is_spam.is_(False)))).scalars().all()
    seen = [s.observed_at or s.ingested_at for s in signals if (s.observed_at or s.ingested_at)]
    previous = await db.get(PhraseVirality, phrase)
    if previous is not None and pv.novelty_is_fresh(previous.novelty_scored_at, now):
        novelty, novelty_at = previous.novelty, previous.novelty_scored_at
    else:
        try:
            novelty, novelty_at = pv.clamp01(await get_llm_client().score_novelty(phrase)), now
        except Exception:  # noqa: BLE001 — neutral, asked again next run
            novelty, novelty_at = 0.5, None
    google = await db.scalar(select(KeywordMarketTrend).where(KeywordMarketTrend.keyword == phrase, KeywordMarketTrend.status.in_(("ok", "broader"))))
    velocity, velocity_basis = pv.velocity(await _platform_growth(db, phrase, google))
    volatility, volatility_basis = pv.volatility([point[1] for point in (google.series or [])] if google else [])
    inputs = {
        "velocity": velocity,
        "persistence": pv.persistence(seen, now, calibration_value(calibration, "persistence_days")),
        "source_confirmation": pv.source_confirmation([s.source for s in signals]),
        "commercial_intent": await _intent(signals) if signals else 0.5,
        "novelty": novelty,
        "volatility_penalty": volatility,
    }
    return {"phrase": phrase, "signals": len(signals), **inputs, "novelty_scored_at": novelty_at, "score": pv.score(inputs, weights), "computed_at": now,
            "basis": {"velocity": velocity_basis, "volatility": volatility_basis}}


PLATFORM_NAME = {"tiktok": "TikTok hashtag posts", "instagram": "Instagram hashtag posts"}


async def _platform_growth(db, phrase: str, google: KeywordMarketTrend | None) -> dict[str, float]:
    """{count: % a week} the platforms themselves report for the phrase: its hashtags' post counts (the biggest tag counted per platform,
    two counts 5+ days apart) and Google's weekly interest (its 4-week change spread over 4 weeks)."""
    out: dict[str, float] = {}
    tags = hashtag_candidates(phrase)
    if tags:
        by_tag: dict[str, list[dict]] = {}
        for c in (await db.execute(select(SocialHashtagCounter).where(SocialHashtagCounter.hashtag.in_(tags)))).scalars().all():
            by_tag.setdefault(c.hashtag, []).append({"platform": c.platform, "captured_on": c.captured_on, "posts_total": c.posts_total})
        for platform, pct in growth_by_platform(_counters_for(tags, by_tag)).items():  # the tag the Analysis table reads, too
            out[PLATFORM_NAME.get(platform, platform)] = pct
    momentum = (google.metrics or {}).get("momentum_4w") if google else None
    if momentum is not None:
        out["Google weekly interest"] = round(float(momentum) * 100 / 4, 2)
    return out


@track_job("compute_phrase_virality")
async def compute_phrase_virality() -> dict:
    now = datetime.now(timezone.utc)
    async with fresh_worker_session() as db:
        rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        if rule is None:
            raise RuntimeError("No active scoring_rules version â€” BR-018 requires one at all times")
        weights, calibration = rule.params_json["trend_strength"], rule.params_json.get("calibration")
        phrases = list((await db.execute(select(CollectorSeedKeyword.keyword).order_by(CollectorSeedKeyword.rank))).scalars().all())
        phrases += [p for p in (await db.execute(select(MarketProductPhrase.phrase).distinct())).scalars().all() if p not in phrases]  # chart products
    done, failed = 0, 0
    for phrase in phrases:
        try:
            async with fresh_worker_session() as db:
                row = await phrase_row(db, phrase, weights, calibration, now)
                stmt = pg_insert(PhraseVirality).values(**row)
                await db.execute(stmt.on_conflict_do_update(index_elements=["phrase"], set_={k: stmt.excluded[k] for k in row if k != "phrase"}))
                await db.commit()  # also keeps the intent labels set on the signals
                done += 1
        except Exception:  # noqa: BLE001 â€” one phrase's failure does not stop the others
            logger.exception("phrase virality failed for %r", phrase)
            failed += 1
    async with fresh_worker_session() as db:  # phrases no client searches any more
        await db.execute(PhraseVirality.__table__.delete().where(PhraseVirality.phrase.not_in(phrases)))
        await db.commit()
        kept = await db.scalar(select(func.count()).select_from(PhraseVirality))
    return {"phrases": len(phrases), "computed": done, "failed": failed, "kept": kept}
