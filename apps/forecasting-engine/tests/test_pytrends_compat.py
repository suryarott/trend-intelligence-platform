"""The urllib3 compatibility shim for pytrends (see app/pytrends_compat.py)."""

from urllib3.util.retry import Retry

from app import pytrends_compat


def test_the_old_retry_argument_pytrends_uses_is_accepted_and_means_the_same_thing():
    pytrends_compat.apply()
    retry = Retry(total=2, backoff_factor=5, status_forcelist=[429], method_whitelist=frozenset(["GET", "POST"]))
    assert retry.allowed_methods == frozenset(["GET", "POST"]) and retry.total == 2 and retry.backoff_factor == 5


def test_the_new_argument_still_works_and_applying_twice_is_harmless():
    pytrends_compat.apply()
    pytrends_compat.apply()
    assert Retry(total=1, allowed_methods=frozenset(["GET"])).allowed_methods == frozenset(["GET"])
    assert Retry(total=3).total == 3


def test_pytrends_can_be_imported_with_the_shim_in_place():
    pytrends_compat.apply()
    from pytrends.request import TrendReq  # noqa: F401 — importing is the point: no network is touched
