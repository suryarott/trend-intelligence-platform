"""Which Redis database the API's engine calls use (app/engines.py). India's API (Redis 3) once reached the US engines (1, 2): its on-demand
loads ran on the US ingestion engine, which skipped every India record (2026-12-10: records 260, other_market 260, snapshots 0)."""

import pytest

from app import engines
from app.config import settings


@pytest.mark.parametrize(("api", "ingestion", "forecasting"), [
    ("redis://redis:6379/0", "redis://redis:6379/1", "redis://redis:6379/2"),  # US (infra/docker-compose.aws.yml)
    ("redis://redis:6379/3", "redis://redis:6379/4", "redis://redis:6379/5"),  # India (infra/docker-compose.india.yml)
    ("redis://localhost:6379", "redis://localhost:6379/1", "redis://localhost:6379/2"),  # no index means 0
])
def test_each_market_reaches_its_own_engines(monkeypatch, api, ingestion, forecasting):
    monkeypatch.setattr(settings, "redis_url", api)
    assert (engines._broker_url("ingestion"), engines._broker_url("forecasting")) == (ingestion, forecasting)
