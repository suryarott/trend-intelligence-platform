"""Which of a client's other products are like a new one, so a planner has a sense check while it has too few weeks of
its own sales: "products like this sell about 55 a week".

This is a reference, not a forecast. A look-alike *forecast* (borrowing another product's launch curve) needs to know
when that product actually launched, and a sales file cannot say: an established product's first uploaded week is not its
launch week. So the numbers here are only shown beside the product's own early read and never feed a quantity.

Pure functions on plain values (no database), tested in tests/test_lookalikes.py. Same-organization products only: a
client's products are never compared with another client's data (BR-009/BR-010).
"""

from __future__ import annotations

import math

MIN_SIMILARITY = 0.6
MIN_EMBEDDING_COSINE = 0.7  # without the same category, the descriptions must be this close
MAX_LOOKALIKES = 3
WEIGHTS = {"category": 0.4, "embedding": 0.4, "price": 0.2}


def _cosine(a: list[float], b: list[float]) -> float | None:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return None if na == 0 or nb == 0 else dot / (na * nb)


def similarity(a: dict, b: dict) -> tuple[float | None, bool]:
    """(0..1 or None, whether it is the same category or close in meaning). Each product is
    {category, embedding (list of floats or None), price (or None)}. A component is used only when both have it."""
    parts: dict[str, float] = {}
    category = False
    ca, cb = (a.get("category") or "").strip().lower(), (b.get("category") or "").strip().lower()
    if ca and cb:
        parts["category"] = 1.0 if ca == cb else 0.0
        category = ca == cb
    cosine = None
    if a.get("embedding") is not None and b.get("embedding") is not None:
        cosine = _cosine(list(a["embedding"]), list(b["embedding"]))
        if cosine is not None:
            parts["embedding"] = max(0.0, cosine)
    if not parts:
        return None, False  # nothing to compare on but price: not enough to call two products alike
    pa, pb = a.get("price"), b.get("price")
    if pa and pb and float(pa) > 0 and float(pb) > 0:
        parts["price"] = 1 - min(1.0, abs(math.log(float(pa) / float(pb))))
    total = sum(WEIGHTS[k] for k in parts)
    score = sum(WEIGHTS[k] * v for k, v in parts.items()) / total
    return round(score, 3), category or (cosine is not None and cosine >= MIN_EMBEDDING_COSINE)


def pick_lookalikes(target: dict, candidates: dict, limit: int = MAX_LOOKALIKES) -> list[tuple[object, float]]:
    """[(candidate id, similarity)] best first. `candidates` maps id -> product dict; the target is never its own look-alike."""
    scored = []
    for key, meta in candidates.items():
        score, alike = similarity(target, meta)
        if score is not None and alike and score >= MIN_SIMILARITY:
            scored.append((key, score))
    scored.sort(key=lambda kv: (-kv[1], str(kv[0])))
    return scored[:limit]
