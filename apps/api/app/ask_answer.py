"""Ask's answers (docs/RAG_PLAN.md, phase 3): POST /ask. One model call at most per question, and none unless the knowledge index
holds every topic word of the question.

1. Search the index (app/ask_search.py) for the question.
2. The question's topic words: what is left without question words ("what is rising in") and buying words ("sasta", "price",
   "under 999": app/intent_rules.py). Similarity alone can't tell a right card from a wrong one (the 12-11 probe: wrong 0.56-0.68,
   right 0.62-0.74), so every topic word must appear in at least one card found, and one card must mention at least half of
   them, else "not_enough_data" with the nearest cards. Hinglish topic words also match their English names (_HINGLISH).
3. The cards that mention a topic word go to the model, numbered; it answers in short sentences, each citing source numbers.
4. A sentence is kept only if it cites a number the server supplied, and only those numbers are kept; nothing citable: "no_answer".

Each organisation may have settings.ask_per_org_per_day questions answered by the model a day (UTC); past that, or when the model
budget (LLM_JOB_SHARES["ask"]) is used up, the client gets the cards without an answer ("limit_reached"). Every question is logged
in ask_logs.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ask_search import search
from app.config import settings
from app.intent_rules import _BUYING
from app.llm import LLMDailyLimitReached, get_embedding_client, get_llm_client, llm_job
from app.models import AskLog

logger = logging.getLogger(__name__)

SOURCES = 8  # cards searched; those that mention a topic word go to the model
SOURCE_CHARS = 2000  # of each card's text sent to the model
MODEL_STATUSES = ("answered", "no_answer", "unavailable")  # what counts against the daily cap: a model call was made
_QUESTION_WORDS = frozenset("""
    a about an and any anything are as at be by can could do does for from give good has have how i in into is it its latest
    me month my new now of on or our right selling sell show some tell than that the their them there these this those to today
    trend trending trends rising popular what whats which who why will with week year you your
    announce announced demand did doing going happening interest more much news people sales selling should stock well
    abhi acha accha achha acche aur bhi hai hain ka kaise kaun kaunsa ke ki kitna kitne ko kya liye me mein sabse wala wale wali
""".split())  # the last two lines from the 12-11 eval (eval/ask_golden_*.json): everyday and Hinglish words no card is about

# Hinglish topic words and what the cards call them (the cards are written in English).
_HINGLISH = {
    "shaadi": ("wedding", "bridal"), "shadi": ("wedding", "bridal"),
    "ladka": ("men", "boys"), "ladke": ("men", "boys"), "ladkon": ("men", "boys"),
    "ladki": ("women", "girls"), "ladkiyon": ("women", "girls"), "ladkiyan": ("women", "girls"),
    "bachche": ("kids", "baby", "children"), "bachchon": ("kids", "baby", "children"), "bacche": ("kids", "baby", "children"),
    "ghar": ("home",),
}


@dataclass(frozen=True)
class Source:
    number: int
    id: uuid.UUID
    source_type: str
    title: str
    snippet: str
    url: str | None
    published_at: datetime | None
    similarity: float


@dataclass(frozen=True)
class Sentence:
    text: str
    sources: list[int]


@dataclass(frozen=True)
class AskResult:
    id: uuid.UUID  # the ask_logs row, for the client's feedback
    status: str  # answered | no_answer | not_enough_data | limit_reached | unavailable
    answer: list[Sentence]
    sources: list[Source]
    asks_left: int


def content_words(question: str) -> list[str]:
    """The question's topic words, lower case, in order, once each."""
    words = re.findall(r"[^\W_]+", _BUYING.sub(" ", question.lower()))
    return list(dict.fromkeys(w for w in words if w not in _QUESTION_WORDS and len(w) > 1 and not w.isdigit()))


def _mentions(word: str, text: str) -> bool:
    # ponytail: a prefix match ("earbud" finds "earbuds", "pet" also finds "petco"); a stemmer if that shows up in the logs.
    for w in (word, *_HINGLISH.get(word, ())):
        stem = w[:-1] if w.endswith("s") and len(w) > 3 else w
        if re.search(rf"\b{re.escape(stem)}", text, re.IGNORECASE):
            return True
    return False


def grounded(words: list[str], cards) -> list:
    """The cards that mention a topic word; none when there are no topic words, when one appears in no card, or when no single
    card mentions at least half of them ("golf club sets" is not answered by a "Sam's Club" story and a "Jogger Sets" trend)."""
    texts = [f"{card.title}\n{card.body}" for card in cards]
    if not words or not all(any(_mentions(w, t) for t in texts) for w in words):
        return []
    if max(sum(_mentions(w, t) for w in words) for t in texts) * 2 < len(words):
        return []
    return [card for card, text in zip(cards, texts) if any(_mentions(w, text) for w in words)]


def cite(sentences: list[tuple[str, list[int]]], count: int) -> list[Sentence]:
    """The sentences citing at least one of sources 1..count, each with only those numbers."""
    kept = []
    for text, numbers in sentences:
        valid = list(dict.fromkeys(n for n in numbers if 1 <= n <= count))
        if text and valid:
            kept.append(Sentence(text, valid))
    return kept


async def _answered_today(db: AsyncSession, organization_id: uuid.UUID) -> int:
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return (await db.execute(select(func.count(AskLog.id)).where(
        AskLog.organization_id == organization_id, AskLog.status.in_(MODEL_STATUSES), AskLog.created_at >= midnight))).scalar_one()


async def ask(db: AsyncSession, question: str, organization_id: uuid.UUID, user_id: uuid.UUID | None) -> AskResult:
    """Answers `question` for the organisation set as tenant on `db` and logs it (flushed, not committed)."""
    started = time.monotonic()
    embedder = await asyncio.to_thread(get_embedding_client)  # the first call loads the model: off the event loop
    cards = await search(db, question, await embedder.embed_query(question), SOURCES)
    shown = grounded(content_words(question), cards)
    used, answer = await _answered_today(db, organization_id), []
    if not shown:
        status, shown = "not_enough_data", cards
    elif used >= settings.ask_per_org_per_day:
        status = "limit_reached"
    else:
        try:
            with llm_job("ask"):
                sentences = await get_llm_client().answer_question(question, [(c.title, c.body[:SOURCE_CHARS]) for c in shown])
            answer = cite(sentences, len(shown))
            status = "answered" if answer else "no_answer"
        except LLMDailyLimitReached:
            status = "limit_reached"
        except Exception as exc:  # noqa: BLE001 — the client still gets the cards; the failure is logged and counted
            logger.warning("Ask: the model failed (%s)", exc)
            status = "unavailable"
    sources = [Source(n, c.id, c.source_type, c.title, c.snippet, c.url, c.published_at, c.similarity) for n, c in enumerate(shown, 1)]
    log = AskLog(organization_id=organization_id, user_id=user_id, question=question, status=status,
                 answer=[{"text": s.text, "sources": s.sources} for s in answer], source_ids=[s.id for s in sources],
                 latency_ms=int((time.monotonic() - started) * 1000))
    db.add(log)
    await db.flush()
    asks_left = max(settings.ask_per_org_per_day - used - (status in MODEL_STATUSES), 0)
    return AskResult(log.id, status, answer, sources, asks_left)
