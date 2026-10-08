"""Celery task: label_review_sentiment — read the Amazon reviews the ingestion engine queued, count what buyers say, keep only the counts.

The engine (app/connectors/amazon_reviews.py in apps/ingestion-engine, off until an admin switches `amazon_reviews` on) writes up to 40 recent
reviews of a phrase's best-selling listing into `amazon_review_samples`. This hourly task sends each phrase's reviews to the LLM in one call,
stores the counts, the top praise and the top complaints in `phrase_sentiment` (rules in app/sentiment.py), and DELETES the review text.
Reviews are third-party text: they are held only until they are counted, and anything older than STALE_DAYS (labelling kept failing) is dropped
unread. With nothing queued it makes no LLM call.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.db import fresh_worker_session
from app.jobs import track_job
from app.llm import get_llm_client
from app.models import AmazonReviewSample, PhraseSentiment
from app.sentiment import tally
from app.worker import celery_app

BATCH = 40  # reviews sent in one call
STALE_DAYS = 3


@celery_app.task(name="app.tasks.sentiment.label_review_sentiment_task")
def label_review_sentiment_task() -> dict:
    return asyncio.run(_label())


@track_job("label_review_sentiment")
async def _label() -> dict:
    async with fresh_worker_session() as db:
        stale = (await db.execute(delete(AmazonReviewSample).where(AmazonReviewSample.collected_at < datetime.now(timezone.utc) - timedelta(days=STALE_DAYS)))).rowcount
        await db.commit()
        queued = (await db.execute(select(AmazonReviewSample.phrase, AmazonReviewSample.asin).distinct().order_by(AmazonReviewSample.phrase))).all()
        labelled = failed = 0
        for phrase, asin in queued:
            if failed >= 3 and not labelled:  # nothing is working (key missing, provider down): stop, retry next hour
                break
            rows = (
                await db.execute(
                    select(AmazonReviewSample)
                    .where(AmazonReviewSample.phrase == phrase, AmazonReviewSample.asin == asin)
                    .order_by(AmazonReviewSample.reviewed_on.desc().nulls_last(), AmazonReviewSample.review_id)
                    .limit(BATCH)
                )
            ).scalars().all()
            texts = [f"{r.title}. {r.body}" if r.title else r.body for r in rows]
            try:
                result = await get_llm_client().label_comments(phrase, texts, kind="Amazon reviews")
            except Exception:  # noqa: BLE001 — one phrase's failure must not stop the others; its reviews stay queued for the next run
                failed += 1
                continue
            counts = tally(result.labels, [r.rating for r in rows])
            values = {**counts, "phrase": phrase, "asin": asin, "measured_on": date.today(), "praise": result.praise, "complaints": result.complaints}
            await db.execute(
                insert(PhraseSentiment).values(**values).on_conflict_do_update(
                    constraint="uq_phrase_sentiment_phrase_day", set_={k: v for k, v in values.items() if k not in ("phrase", "measured_on")}
                )
            )
            await db.execute(delete(AmazonReviewSample).where(AmazonReviewSample.id.in_([r.id for r in rows])))
            await db.commit()  # the counts and the deletion land together
            labelled += 1
        return {"labelled_phrases": labelled, "failed": failed, "dropped_stale_reviews": stale, "waiting": len(queued) - labelled - failed}
