"""Keyword dynamics around each client phrase: the secondary keywords shoppers type on Google and on Amazon, with volume, change, intent
and clicks. Pure pieces only (no database, no network); the weekly job is app/jobs/keyword_dynamics_refresh.py.

Probed live 2026-10-16 on "dog bed" ($0.23 for both probes, tests/fixtures/keyword_dynamics/):
- Google keyword_suggestions returns Google Ads "close variants" as separate rows with the same figures ("dog bed dog", "dog bed bed",
  "bed dog"): rows with a repeated word are dropped, and rows with the same words in another order, or the same monthly figures, count once.
- Amazon related_keywords drifts to broader searches ("dog", "dog toys"): only keywords containing every word of the phrase are kept.
- Clicks per keyword exist only for search ads. Google's ad_traffic_by_keywords returns ONE total for the whole list; Bing's
  keyword_performance returns each keyword's real clicks and impressions last month, by device and ad position, for one price: that is
  what `clicks` is. No source offers organic or Amazon product clicks.
"""

from __future__ import annotations

KEEP = 15  # secondary keywords kept per phrase and marketplace, biggest volume first


FILLER = frozenset({"for", "with", "a", "an", "the", "to", "of", "in", "on", "and", "my"})  # "dog bed for human" is "dog bed human"


def _stem(word: str) -> str:
    """A rough stem, enough to match one keyword's words with another's: beds/bed, puppies/puppy, elevated/elevate, orthopaedic/orthopedic."""
    w = word.lower().replace("ae", "e")
    if len(w) > 3 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    if len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]
    return w


def stems(text: str) -> frozenset[str]:
    return frozenset(_stem(w) for w in text.split() if w.lower() not in FILLER)


def contains_phrase(keyword: str, phrase: str) -> bool:
    """Every word of the phrase is in the keyword (singular or plural): "dog beds for large dogs" contains "dog bed"."""
    return stems(phrase) <= stems(keyword)


def _tidy(keyword: str) -> str:
    return " ".join(str(keyword).lower().split())


def _dedupe(rows: list[dict], phrase: str) -> list[dict]:
    """One row per set of words and per set of monthly figures, the biggest volume first; on a tie the phrase's own word order wins."""
    rows = sorted(rows, key=lambda r: (-(r["search_volume"] or 0), phrase not in r["keyword"], len(r["keyword"].split()), r["keyword"]))
    seen_words, seen_figures, out = set(), set(), []
    for r in rows:
        figures = (r["search_volume"], tuple(r["monthly"] or ())) if r["monthly"] else None
        if stems(r["keyword"]) in seen_words or (figures and figures in seen_figures):
            continue
        seen_words.add(stems(r["keyword"]))
        if figures:
            seen_figures.add(figures)
        out.append(r)
    return out


def google_keywords(items: list[dict], phrase: str, keep: int = KEEP) -> list[dict]:
    """Rows from a keyword_suggestions result: keyword, search_volume, monthly (oldest first), change_3m_pct, intent, difficulty, cpc."""
    rows = []
    for it in items or []:
        keyword = _tidy(it.get("keyword") or "")
        words = keyword.split()
        if not words or len(set(words)) < len(words) or not contains_phrase(keyword, phrase):
            continue  # a repeated word is a close-variant artefact ("dog bed dog")
        info = it.get("keyword_info") or {}
        months = sorted(info.get("monthly_searches") or [], key=lambda m: (m.get("year") or 0, m.get("month") or 0))
        rows.append({
            "keyword": keyword, "search_volume": info.get("search_volume"),
            "monthly": [m.get("search_volume") for m in months] or None,
            "change_3m_pct": (info.get("search_volume_trend") or {}).get("quarterly"),
            "intent": (it.get("search_intent_info") or {}).get("main_intent"),
            "difficulty": (it.get("keyword_properties") or {}).get("keyword_difficulty"),
            "cpc": info.get("cpc"),
        })
    return _dedupe(rows, phrase)[:keep]


def amazon_keywords(result: dict, phrase: str, keep: int = KEEP) -> list[dict]:
    """Rows from a related_keywords result (the seed plus related searches): keyword and Amazon's monthly search_volume."""
    entries = [result.get("seed_keyword_data") or {}] + [it.get("keyword_data") or {} for it in result.get("items") or []]
    rows = []
    for e in entries:
        keyword = _tidy(e.get("keyword") or "")
        if keyword and contains_phrase(keyword, phrase):
            rows.append({"keyword": keyword, "search_volume": (e.get("keyword_info") or {}).get("search_volume"), "monthly": None,
                         "change_3m_pct": None, "intent": None, "difficulty": None, "cpc": None})
    return _dedupe(rows, phrase)[:keep]


def bing_clicks(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """{keyword: (clicks, impressions)} from a keyword_performance result, summed over devices and ad positions."""
    out: dict[str, tuple[int, int]] = {}
    for r in rows or []:
        keyword = _tidy(r.get("keyword") or "")
        if not keyword:
            continue
        clicks = impressions = 0
        for positions in (r.get("keyword_kpi") or {}).values():
            for p in positions or []:
                clicks += int(p.get("clicks") or 0)
                impressions += int(p.get("impressions") or 0)
        out[keyword] = (clicks, impressions)
    return out
