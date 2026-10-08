"""What buyers say about a kind of product: the counting rules (docs/SENTIMENT_PLAN.md, probe of 2026-10-08).

Only Amazon reviews are read. The probe found comments on TikTok and YouTube to be about the video, not the product: 18 of 30 comments on one
viral video were labelled "negative" for "t shirt" but were jokes about a $780 designer shirt, and a sampled YouTube video had 30 of 30 comments
off topic. A review is written by a buyer about the thing bought, and the model's label agreed with the stars on 17 of 20 (the other 3 were
3-star reviews).

The reading is about "this kind of product" (the best-selling listing of the client's search phrase), never about the client's own product.
The cut-offs below are a choice, not a measurement; the shares are always shown beside the words.
"""

from collections import Counter

MIN_READ = 30  # fewer on-topic reviews than this: no verdict, no percentages
PRAISE_SHARE = 0.70  # at least this share positive: "Mostly positive"
BLAME_SHARE = 0.50  # at least this share negative: "Mostly negative"
NOT_ENOUGH = "Not enough reviews yet"


def star_label(stars: int) -> str:
    """What the stars alone say: 4 and 5 positive, 3 neutral, 1 and 2 negative."""
    return "positive" if stars >= 4 else "negative" if stars <= 2 else "neutral"


def tally(labels: list[str], stars: list[int]) -> dict:
    """Counts of the model's labels for reviews with these star ratings, in the same order, and how well the two agree."""
    assert len(labels) == len(stars)
    counts = Counter(labels)
    on_topic = [(label, s) for label, s in zip(labels, stars) if label != "off_topic"]
    agree = sum(1 for label, s in on_topic if label == star_label(s))
    return {
        "reviews_read": len(labels),
        "positive": counts["positive"], "negative": counts["negative"], "neutral": counts["neutral"], "off_topic": counts["off_topic"],
        "avg_stars": round(sum(stars) / len(stars), 2) if stars else None,
        "star_agreement": round(agree / len(on_topic), 2) if on_topic else None,
    }


def reading(positive: int, negative: int, neutral: int) -> tuple[str, int | None, int | None]:
    """(words, % positive, % negative) over the on-topic reviews. Under MIN_READ of them it gives words only."""
    counted = positive + negative + neutral
    if counted < MIN_READ:
        return NOT_ENOUGH, None, None
    p, n = positive / counted, negative / counted
    words = "Mostly positive" if p >= PRAISE_SHARE else "Mostly negative" if n >= BLAME_SHARE else "Mixed"
    return words, round(100 * p), round(100 * n)
