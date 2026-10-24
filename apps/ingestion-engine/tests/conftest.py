import pytest

from app import query_sets


@pytest.fixture(autouse=True)
def _no_chosen_industries(monkeypatch):
    """A run reads the clients' industries into a module global (app/client_keywords.py); start every test without them."""
    monkeypatch.setattr(query_sets, "_industry_keys", [])
