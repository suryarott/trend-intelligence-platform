"""Celery task: classify_news — tag each news article with the product categories it is
about, so the News page can show a client the stories that cover what they sell.

Uses the LLM classifier (CATEGORY_TAXONOMY, up to 2 labels), not the embedding one:
tried on 80 real headlines, the embedding scores for every article sat between 0.43 and
0.67 and right and wrong labels overlapped ("Puma taps Maersk" scored pet_supplies above
the correct "Hoka's marathon bid" footwear), while the LLM tagged the same headlines
correctly. There is deliberately no embedding fallback: a call that fails leaves the
article untagged (NULL) and the next run retries it, rather than guessing.

Hourly and cheap: with nothing untagged it makes no LLM call.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import settings
from app.db import fresh_worker_session
from app.jobs import track_job
from app.llm import CATEGORY_TAXONOMY, get_llm_client
from app.models import NewsArticle
from app.worker import celery_app

MAX_PER_RUN = 60  # roughly 90 seconds of calls; a bigger backlog is worked off over a few runs
MAX_LABELS = 2
WINDOW_DAYS = 45  # the page shows 45 days (routers/news.py), so an article that keeps failing stops being retried after that


@celery_app.task(name="app.tasks.news.classify_news_task")
def classify_news_task() -> dict:
    return asyncio.run(_classify_news())


@track_job("classify_news")
async def _classify_news() -> dict:
    async with fresh_worker_session() as db:
        articles = (
            await db.execute(
                select(NewsArticle)
                .where(
                    NewsArticle.categories.is_(None),
                    NewsArticle.published_at >= datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS),
                )
                .order_by(NewsArticle.published_at.desc())
                .limit(MAX_PER_RUN)
            )
        ).scalars().all()
        classified = failed = 0
        for article in articles:
            if failed >= 3 and not classified:  # nothing is working (key missing, provider down): stop, retry next hour
                break
            try:
                result = await get_llm_client().classify(
                    f"{article.title}. {article.summary or ''}".strip(), CATEGORY_TAXONOMY, multi_label=True, max_labels=MAX_LABELS
                )
            except Exception:  # noqa: BLE001 — one article's failure must not stop the others
                failed += 1
                continue
            unsure = result.confidence < settings.trend_classification_confidence_review_threshold
            article.categories = [] if unsure else [c for c in result.labels if c in CATEGORY_TAXONOMY and c != "other"]
            classified += 1
        await db.commit()
        return {"classified": classified, "failed": failed, "waiting": len(articles) - classified - failed}
