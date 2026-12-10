"""Asking the two engines to do something now, and waiting for the answer.

The ingestion engine (Redis database 1, India 4) and the forecasting engine (2, India 5) are separate Celery apps with their own
workers; this app is database 0 (India 3). A task is sent to an engine by name with its arguments and the answer is read back from
the engine's result backend. Used by the analysis that runs when a client uploads products (app/pipeline.py).

Nothing here knows what the tasks do: `call_engine("ingestion", "app.tasks.collect_for_keywords", {...})`. Tests replace
`call_engine`; the engines' own task code is tested in their services.
"""

from __future__ import annotations

import asyncio
import re

from celery import Celery
from celery.exceptions import TimeoutError as CeleryTimeout

from app.config import settings

DB_INDEX = {"ingestion": 1, "forecasting": 2}  # offsets from the API's own Redis database

_apps: dict[str, Celery] = {}


class EngineError(RuntimeError):
    """The engine did not do what was asked: it failed, or it did not answer in time."""


class EngineTimeout(EngineError):
    """The engine did not answer in time. Unlike a failure it may still be running, and spending."""


def _broker_url(engine: str) -> str:
    """The engine's Redis database: the API's own plus the engine's offset (US 0 -> 1, 2; India 3 -> 4, 5, infra/docker-compose.india.yml).
    A fixed 1 and 2 once sent India's calls to the US engines, which read and wrote the US database."""
    base = settings.redis_url
    found = re.search(r"/(\d+)$", base)
    own = int(found.group(1)) if found else 0
    return f"{base[:found.start()] if found else base.rstrip('/')}/{own + DB_INDEX[engine]}"


def engine_app(engine: str) -> Celery:
    if engine not in DB_INDEX:
        raise ValueError(f"unknown engine {engine!r}")
    if engine not in _apps:
        url = _broker_url(engine)
        _apps[engine] = Celery(f"api_to_{engine}", broker=url, backend=url)
    return _apps[engine]


async def call_engine(engine: str, task: str, kwargs: dict, timeout: float | None = None) -> dict:
    """Runs `task` on the engine and returns its result (a dict). EngineError if it fails or takes longer than `timeout`
    seconds (the task keeps running on the engine; its result is simply not waited for)."""
    timeout = timeout or settings.onboarding_engine_timeout_seconds
    result = engine_app(engine).send_task(task, kwargs=kwargs)
    try:
        # disable_sync_subtasks: we are inside one of this app's own tasks, waiting on a different app's task: no deadlock
        return await asyncio.to_thread(result.get, timeout=timeout, disable_sync_subtasks=False)
    except CeleryTimeout as exc:
        raise EngineTimeout(f"the {engine} engine did not answer within {int(timeout)} seconds") from exc
    except Exception as exc:  # noqa: BLE001 — the task's own error, as the engine raised it
        raise EngineError(f"the {engine} engine failed: {type(exc).__name__}: {exc}"[:400]) from exc
