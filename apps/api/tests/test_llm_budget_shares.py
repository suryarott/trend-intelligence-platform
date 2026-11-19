"""The daily model budget split by job (app/llm.py::LLM_JOB_SHARES) and the scheduled scoring that no longer asks the model again
about what has not changed. On 2026-11-18/19 India's relevance and brand-launch checks spent the whole 2,000 calls by 00:35 UTC and
the US explanations spent theirs by noon, so client uploads, news tagging and listing copy were refused for the rest of the day."""

import contextvars
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import llm
from app.config import settings
from app.tasks import opportunity, relevance
from app.worker import _name_the_llm_job


@pytest.fixture
def counter(monkeypatch):
    """A fake Redis count with the same keys as app/llm.py::_count_call; limit 100."""
    state = {"keys": {}, "recorded": [], "made": 0}

    async def count(job, delta=1):
        keys = ["total", job] + ([] if job in llm.CLIENT_LLM_JOBS else ["background"])
        for key in keys:
            state["keys"][key] = state["keys"].get(key, 0) + delta
        values = [state["keys"][k] for k in keys]
        return values[0], values[1], values[2] if len(values) > 2 else None

    async def record(limit):
        state["recorded"].append(limit)

    async def archive(*args, **kwargs):
        return None

    monkeypatch.setattr(settings, "llm_daily_call_limit", 100)
    monkeypatch.setattr(llm, "_refused_on", {})
    monkeypatch.setattr(llm, "_count_call", count)
    monkeypatch.setattr(llm, "_record_limit_reached", record)
    monkeypatch.setattr(llm, "archive", archive)
    return state


async def _calls(state, job, attempts):
    class Client:
        _model = "m"

        @llm._archived("gemini")
        async def _tool_call(self, name, description, parameters, prompt, max_tokens):
            state["made"] += 1
            return {}

    made = 0
    with llm.llm_job(job):
        for _ in range(attempts):
            try:
                await Client()._tool_call("t", "", {}, "p", 10)
                made += 1
            except llm.LLMDailyLimitReached:
                pass
    return made


async def test_each_job_stops_at_its_share_and_only_client_work_may_use_the_reserve(counter):
    assert await _calls(counter, "score_trend_relevance", 80) == 50  # half the day at most
    assert await _calls(counter, "classify_news", 30) == 15  # news tagging still gets its own share
    assert await _calls(counter, "score_opportunities", 30) == 15  # background work together stops at 80: the client reserve
    assert await _calls(counter, "parse_catalog_csv", 30) == 20  # a client's upload uses the reserve, up to the limit
    assert await _calls(counter, None, 3) == 0  # the whole limit is spent: API requests are refused too
    assert counter["made"] == 100 and counter["recorded"] == [100]
    assert counter["keys"]["total"] == 101  # calls refused by a share are not counted; the one over the limit is (as before)
    assert counter["keys"]["score_trend_relevance"] == 50 and counter["keys"]["background"] == 80


async def test_explanations_have_their_own_share_and_are_client_work(counter):
    assert await _calls(counter, "score_trend_relevance", 60) == 50
    assert await _calls(counter, "classify_news", 60) == 15
    assert await _calls(counter, "explanations", 60) == 30  # its own share, not stopped by the background ceiling


def test_a_celery_task_names_the_job_its_model_calls_count_against():
    def run():
        _name_the_llm_job(task=SimpleNamespace(name="app.tasks.relevance.score_trend_relevance_task"))
        first = llm._llm_job.get()
        _name_the_llm_job(task=SimpleNamespace(name="app.tasks.catalog.parse_catalog_csv"))
        return first, llm._llm_job.get()

    assert contextvars.copy_context().run(run) == ("score_trend_relevance", "parse_catalog_csv")
    assert llm._llm_job.get() is None  # outside a task (the API): client work


class FakeLLM:
    def __init__(self):
        self.asked = []

    async def classify(self, text, taxonomy, multi_label=False, max_labels=None):
        self.asked.append(("classify", taxonomy[0]))
        return llm.ClassificationResult(labels=[taxonomy[0]], confidence=0.9)

    async def score_novelty(self, text):
        self.asked.append(("novelty", text))
        return 0.5

    async def generate_explanation(self, evidence):
        self.asked.append(("explanation", llm._llm_job.get()))
        return llm.ExplanationText(why_matched="why", risks=["risk"], suggested_next_step="next")


@pytest.fixture
async def scored_world(admin_conn, make_org, make_trend, monkeypatch):
    org = await make_org()
    trend_id = await make_trend("Budget share test trend", lifecycle_stage="EMERGING", source_count=2)
    product = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, category) VALUES ($1, 'Mat', 'manual', 'active', 'home') RETURNING id", org)
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
        "VALUES ($1, $2, $3, 0.8, 0.8, 0, 1)", trend_id, product, org)
    await _signal(admin_conn, trend_id)
    rule = await admin_conn.fetchrow("SELECT version, params_json FROM scoring_rules WHERE active")
    params = rule["params_json"] if isinstance(rule["params_json"], dict) else json.loads(rule["params_json"])
    fake = FakeLLM()
    monkeypatch.setattr(relevance, "get_llm_client", lambda: fake)
    monkeypatch.setattr(opportunity, "get_llm_client", lambda: fake)
    yield SimpleNamespace(org=str(org), trend=trend_id, version=rule["version"], params=params, llm=fake)
    await admin_conn.execute("DELETE FROM recommendations WHERE organization_id = $1", org)
    await admin_conn.execute("DELETE FROM raw_signals WHERE trend_id = $1", trend_id)


async def _signal(admin_conn, trend_id):
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, trend_id, ingested_at) VALUES ('test', $1, 'buy a mat', $2, $3)",
        f"share-{uuid.uuid4()}", trend_id, datetime.now(timezone.utc))


async def test_the_scheduled_relevance_run_skips_a_trend_already_scored_today_until_it_changes(scored_world, admin_conn):
    w = scored_world
    first = await relevance._score_org(w.org, w.version, w.params, skip_unchanged=True)
    assert (first["scored"], first["unchanged"]) == (1, 0) and w.llm.asked
    w.llm.asked.clear()

    again = await relevance._score_org(w.org, w.version, w.params, skip_unchanged=True)
    assert (again["scored"], again["unchanged"]) == (0, 1) and w.llm.asked == []

    full = await relevance._score_org(w.org, w.version, w.params)  # the analysis after an upload scores everything
    assert full["scored"] == 1

    await _signal(admin_conn, w.trend)  # a new signal: scored again, and only it is asked about
    w.llm.asked.clear()
    changed = await relevance._score_org(w.org, w.version, w.params, skip_unchanged=True)
    assert changed["scored"] == 1 and w.llm.asked == [("classify", "purchase_intent")]


async def test_an_explanation_is_written_again_only_when_its_facts_change(scored_world, admin_conn):
    w = scored_world
    await relevance._score_org(w.org, w.version, w.params)

    async def explanations():
        w.llm.asked.clear()
        await opportunity._score_org(w.org, w.version, w.params)
        return [a for a in w.llm.asked if a[0] == "explanation"]

    assert await explanations() == [("explanation", "explanations")]  # counted against the explanations share
    assert await explanations() == []  # unchanged: the stored text is kept
    stored = await admin_conn.fetchval("SELECT explanation_json FROM recommendations WHERE organization_id = $1", uuid.UUID(w.org))
    stored = stored if isinstance(stored, dict) else json.loads(stored)
    assert stored["why_matched"] == "why" and stored["evidence_key"]

    await admin_conn.execute("UPDATE trends SET lifecycle_stage = 'PEAK' WHERE id = $1", w.trend)
    assert len(await explanations()) == 1  # the stage changed: written again
