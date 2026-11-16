"""Local, no-network fallback for CATEGORY_TAXONOMY classification
(app/llm.py) — trends and products both.

classify_trends_task and the product-attribute-extraction call sites
(app/routers/products.py, app/tasks/catalog.py, app/tasks/mapping.py) have
exactly one real path to a category label today: an LLM tool call. When
that call fails (no API key, provider outage, a Cloudflare-level block
like the one hit live on 2026-09-21/22 — see that day's session), category
just stays unset forever, even though every embedding this module needs
is already the local bge-small-en-v1.5 model (app/llm.py's
EmbeddingClient) — no API key, no external network call, nothing that can
"go down" the way an LLM provider can.

This compares a trend's centroid_embedding or a product's
description_embedding against one reference embedding per category, built
from the same representative keyword lists
apps/forecasting-engine/app/category_keywords.py already hand-curated for
its own DataForSEO rollup (hand-copied here, not imported — that module's
own docstring already established "no coupling across services" as this
codebase's convention for exactly this kind of small shared config).

Deliberately CATEGORY_TAXONOMY only, not TREND_TYPE_TAXONOMY: category
labels ("footwear", "tech_accessories") are topical — genuinely close in
embedding space to text that's actually about that topic. TREND_TYPE_
TAXONOMY's labels ("social", "commerce", "search") describe a signal's
SOURCE/nature, not its topic, and don't cluster meaningfully in a
topic-embedding space; forcing them through the same mechanism would
produce a confident-looking number for what's really a coin flip. No
programmatic fallback is attempted for trend_type — it stays unset on an
LLM failure, same as before this module existed.

Confidence here is raw cosine similarity, clamped to [0,1] — NOT the same
measurement as the LLM's self-reported confidence (app/llm.py's classify()
docstring on why that number is itself only a "pragmatic substitute"),
even though both eventually land in the same classification_confidence
column. A real, honestly-computed number, just from a different
instrument — every caller that uses this fallback sets
classification_needs_review=True unconditionally, regardless of the
score, rather than letting a hard-to-compare number decide that on its
own.
"""

from __future__ import annotations

import numpy as np

from app.llm import ClassificationResult, get_embedding_client

# Mirrors apps/forecasting-engine/app/category_keywords.py's
# CATEGORY_KEYWORDS keys exactly (all of CATEGORY_TAXONOMY except "other",
# which stays a similarity-floor fallback rather than a tenth reference
# phrase — "a catch-all category has no representative search theme", that
# module's own words). Joined into one short phrase per category instead
# of kept as a list: one embed_document() call per category, not one per
# keyword.
_CATEGORY_REFERENCE_TEXT: dict[str, str] = {
    "apparel": "women's clothing, men's clothing, t-shirts, activewear, socks, running vest",
    "footwear": "running shoes, sneakers, boots, sandals",
    "fitness_wellness": "yoga mat, resistance bands, home gym equipment, protein powder, cricket bat, badminton racket",
    "beauty_personal_care": "skincare routine, face serum, moisturizer, makeup",
    "home": "home decor, candles, throw blanket, kitchen gadgets",
    "food_beverage": "meal prep, coffee subscription, snack box",
    "accessories": "handbags, sunglasses, jewelry, necklace, earrings, watches, wallets",
    "outdoor": "camping gear, hiking backpack, outdoor jacket",
    "tech_accessories": "phone case, wireless earbuds, laptop sleeve, bluetooth speaker, headphones",
    "pet_supplies": "dog bed, cat toys, pet grooming brush, dog bowl, pet supplies",
}

_category_embeddings: dict[str, list[float]] | None = None


def _cosine(a, b) -> float:
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 0 else 0.0


async def _category_reference_embeddings() -> dict[str, list[float]]:
    """Computed once per process and cached in memory — nine short local
    embed calls, cheap enough that persisting them anywhere would be
    over-engineering."""
    global _category_embeddings
    if _category_embeddings is None:
        client = get_embedding_client()
        _category_embeddings = {
            category: await client.embed_document(text) for category, text in _CATEGORY_REFERENCE_TEXT.items()
        }
    return _category_embeddings


async def classify_category_by_embedding(
    embedding: list[float], max_labels: int = 1, similarity_floor: float = 0.35
) -> ClassificationResult:
    """Nearest-category-by-cosine-similarity against an embedding the
    caller already has (a trend's centroid_embedding, or a product's
    description_embedding) — never embeds the input side itself, only
    the nine fixed reference phrases above.

    Below `similarity_floor` for every category: (["other"], 0.0) — the
    floor default, not a real match, same honesty as the demand-signal
    pipeline's neutral_prior tier (flag it, don't silently guess).
    """
    references = await _category_reference_embeddings()
    scored = sorted(
        ((category, _cosine(embedding, ref)) for category, ref in references.items()),
        key=lambda pair: pair[1],
        reverse=True,
    )
    top_category, top_score = scored[0]
    if top_score < similarity_floor:
        return ClassificationResult(labels=["other"], confidence=0.0)
    labels = [category for category, score in scored[:max_labels] if score >= similarity_floor]
    return ClassificationResult(labels=labels or [top_category], confidence=max(0.0, min(1.0, top_score)))
