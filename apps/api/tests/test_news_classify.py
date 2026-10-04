"""classify_news: tags articles with product categories using the LLM classifier (faked here),
never guesses when a call fails, and leaves already-tagged articles alone."""

import uuid

from app.llm import ClassificationResult
from app.tasks import news as news_task


class FakeLLM:
    def __init__(self, answers: dict[str, ClassificationResult | Exception]):
        self.answers, self.calls = answers, []

    async def classify(self, text, taxonomy, *, multi_label=True, max_labels=None):
        self.calls.append(text)
        for needle, answer in self.answers.items():
            if needle in text:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return ClassificationResult(labels=["other"], confidence=1.0)


async def _article(admin_conn, source, title, minutes_old, categories=None):
    await admin_conn.execute(
        "INSERT INTO news_articles (source, title, url, summary, published_at, categories) "
        "VALUES ($1, $2, $3, 'excerpt', now() - make_interval(mins => $4), $5)",
        source, title, f"https://e.com/{uuid.uuid4().hex}", minutes_old, categories)


async def _categories(admin_conn, source):
    rows = await admin_conn.fetch("SELECT title, categories FROM news_articles WHERE source = $1", source)
    return {r["title"]: r["categories"] for r in rows}


async def test_labels_are_stored_other_is_dropped_unsure_is_empty_and_a_failure_stays_untagged(admin_conn, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    source = f"Tag {tag}"
    fake = FakeLLM({
        f"Nike {tag}": ClassificationResult(["apparel", "footwear"], 0.95),
        f"Kroger {tag}": ClassificationResult(["other", "food_beverage"], 0.95),
        f"Confidence {tag}": ClassificationResult(["other"], 1.0),
        f"Vague {tag}": ClassificationResult(["home"], 0.40),
        f"Broken {tag}": RuntimeError("provider down"),
        f"Made up {tag}": ClassificationResult(["spaceships", "pet_supplies"], 0.9),
    })
    monkeypatch.setattr(news_task, "get_llm_client", lambda: fake)
    for i, title in enumerate([f"Nike {tag}", f"Kroger {tag}", f"Confidence {tag}", f"Vague {tag}", f"Broken {tag}", f"Made up {tag}"]):
        await _article(admin_conn, source, title, i)
    await _article(admin_conn, source, f"Already tagged {tag}", 10, categories=["home"])
    await _article(admin_conn, source, f"Too old {tag}", 60 * 24 * 60)  # 60 days: past the 45-day window, never retried
    try:
        result = await news_task._classify_news()
        assert await _categories(admin_conn, source) == {
            f"Nike {tag}": ["apparel", "footwear"],
            f"Kroger {tag}": ["food_beverage"],  # 'other' dropped
            f"Confidence {tag}": [],  # about no product category
            f"Vague {tag}": [],  # below the confidence bar: not shown as a category
            f"Broken {tag}": None,  # failed call: untagged, retried next run
            f"Made up {tag}": ["pet_supplies"],  # a label outside the taxonomy is ignored
            f"Already tagged {tag}": ["home"],
            f"Too old {tag}": None,
        }
        assert not any("Already tagged" in call or "Too old" in call for call in fake.calls)
        assert result["failed"] == 1

        fake.answers[f"Broken {tag}"] = ClassificationResult(["outdoor"], 0.9)  # provider back: only the failed one is retried
        calls_before = len(fake.calls)
        await news_task._classify_news()
        assert (await _categories(admin_conn, source))[f"Broken {tag}"] == ["outdoor"]
        assert len(fake.calls) - calls_before == 1
    finally:
        await admin_conn.execute("DELETE FROM news_articles WHERE source = $1", source)


async def test_it_gives_up_early_when_nothing_works(admin_conn, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    source = f"Down {tag}"
    fake = FakeLLM({"": RuntimeError("no key")})  # every call fails
    monkeypatch.setattr(news_task, "get_llm_client", lambda: fake)
    await admin_conn.execute("UPDATE news_articles SET categories = '{}' WHERE categories IS NULL")  # only this test's rows are untagged
    for i in range(8):
        await _article(admin_conn, source, f"Story {i} {tag}", i)
    try:
        result = await news_task._classify_news()
        assert len(fake.calls) == 3 and result["classified"] == 0 and result["failed"] == 3
        assert set((await _categories(admin_conn, source)).values()) == {None}
    finally:
        await admin_conn.execute("DELETE FROM news_articles WHERE source = $1", source)
