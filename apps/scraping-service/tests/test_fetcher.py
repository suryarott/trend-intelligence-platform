"""One polite fetch: refusing unsafe addresses, pacing per site, rotating proxies on blocks and failures, and never leaking credentials."""

import asyncio
import random
from types import SimpleNamespace

import pytest

from app.config import settings
from app.fetcher import DomainLimiter, Fetcher, looks_blocked, scrapling_get
from app.proxies import ProxyPool

A, B = "http://user:hunter2@10.0.0.1:3128", "http://10.0.0.2:3128"


def page(status=200, body="<html>ok</html>", headers=None):
    return SimpleNamespace(status=status, body=body.encode(), headers=headers or {})


class Script:
    """A fake `get`: answers from a list, one entry per call (an exception is raised), and remembers which proxy each call used."""

    def __init__(self, *answers):
        self.answers, self.proxies, self.urls = list(answers), [], []

    async def __call__(self, url, proxy, timeout):
        self.urls.append(url)
        self.proxies.append(proxy)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Sleeps:
    def __init__(self):
        self.waited = []

    async def __call__(self, seconds):
        self.waited.append(seconds)


def fetcher(get, urls=(), **kw):
    sleeps = Sleeps()
    pool = ProxyPool(list(urls), "round_robin", clock=lambda: 1000.0, rng=random.Random(1))
    return Fetcher(pool, DomainLimiter(sleep=sleeps), get=get, sleep=sleeps, rng=random.Random(1), **kw), sleeps, pool


def test_what_counts_as_a_block():
    assert looks_blocked(403, "") and looks_blocked(429, "") and looks_blocked(503, "")
    assert looks_blocked(200, "<h1>Robot Check</h1> type the characters (CAPTCHA)")
    assert looks_blocked(200, "Sorry, we have detected unusual traffic from your network")
    assert not looks_blocked(200, "<html>a normal product page</html>")
    assert not looks_blocked(200, "captcha " + "x" * 40_000)  # a long real page that merely mentions the word
    assert not looks_blocked(404, "captcha") and not looks_blocked(500, "")


async def test_a_good_page_comes_back_on_the_first_attempt_from_the_first_proxy():
    f, _, pool = fetcher(Script(page()), urls=(A, B))
    out = await f.fetch("https://site.example/a")
    assert out.ok and out.status == 200 and out.attempts == 1 and out.proxy == "http://10.0.0.1:3128"
    assert pool.proxies[0].successes == 1


async def test_a_block_rests_that_proxy_for_that_site_and_the_retry_leaves_from_another():
    get = Script(page(403), page())
    f, sleeps, pool = fetcher(get, urls=(A, B))
    out = await f.fetch("https://site.example/a")
    assert out.ok and out.attempts == 2 and get.proxies == [A, B] and out.proxy == "http://10.0.0.2:3128"
    assert pool.proxies[0].blocked == 1 and "site.example" in pool.proxies[0].site_rest_until
    assert sleeps.waited  # it paused before the retry


async def test_a_bot_check_page_is_a_block_too():
    get = Script(page(200, "<h1>Robot Check</h1> captcha"), page())
    f, _, pool = fetcher(get, urls=(A, B))
    assert (await f.fetch("https://site.example/a")).ok and pool.proxies[0].blocked == 1


async def test_retry_after_is_honoured_up_to_the_service_cap(monkeypatch):
    monkeypatch.setattr(settings, "max_wait_seconds", 20)
    get = Script(page(429, headers={"Retry-After": "7"}), page(429, headers={"Retry-After": "999"}), page())
    f, sleeps, _ = fetcher(get)
    assert (await f.fetch("https://site.example/a")).ok
    assert 7 in sleeps.waited and 20 in sleeps.waited and max(sleeps.waited) == 20


async def test_when_every_attempt_is_blocked_it_gives_up_and_says_so():
    get = Script(page(403))
    f, _, _ = fetcher(get)  # direct: nothing rests, so every attempt is made
    out = await f.fetch("https://site.example/a", max_attempts=3)
    assert not out.ok and out.status == 403 and out.attempts == 3 and "blocked by the site" in out.error and len(get.urls) == 3


async def test_when_the_blocks_have_used_up_every_proxy_it_stops_instead_of_hammering_the_site():
    get = Script(page(403))
    f, sleeps, pool = fetcher(get, urls=(A, B))
    out = await f.fetch("https://site.example/a", max_attempts=5)
    assert not out.ok and out.status == 403 and out.attempts == 2 and len(get.urls) == 2  # one try from each proxy, then none left
    assert "every proxy is resting" in out.error and "blocked by the site" in out.error
    assert pool.proxies[0].blocked == 1 and pool.proxies[1].blocked == 1


async def test_a_missing_page_is_reported_at_once_and_not_retried_and_does_not_hurt_the_proxy():
    get = Script(page(404), page())
    f, _, pool = fetcher(get, urls=(A,))
    out = await f.fetch("https://site.example/gone")
    assert not out.ok and out.status == 404 and out.attempts == 1 and out.error == "HTTP 404" and len(get.urls) == 1
    assert pool.proxies[0].blocked == 0 and pool.proxies[0].failures == 0


async def test_a_server_error_is_retried():
    get = Script(page(500), page())
    f, _, _ = fetcher(get)
    out = await f.fetch("https://site.example/a")
    assert out.ok and out.attempts == 2


async def test_a_dead_proxy_rests_and_the_error_text_never_carries_its_password():
    get = Script(ConnectionError(f"Proxy '{A}' failed: connection refused"))
    f, _, pool = fetcher(get, urls=(A,))
    out = await f.fetch("https://site.example/a", max_attempts=3)
    assert not out.ok and pool.proxies[0].failures == 1  # it rests, so the next attempt finds no proxy
    assert "hunter2" not in out.error and "user" not in out.error and "10.0.0.1:3128" in out.error and "connection refused" in out.error


async def test_a_failure_moves_the_next_attempt_to_another_proxy():
    get = Script(ConnectionError("boom"), page())
    f, _, pool = fetcher(get, urls=(A, B))
    out = await f.fetch("https://site.example/a")
    assert out.ok and get.proxies == [A, B] and pool.proxies[0].failures == 1 and pool.proxies[1].successes == 1


async def test_with_no_proxy_configured_a_direct_request_is_made_unless_proxies_are_required(monkeypatch):
    get = Script(page())
    f, _, _ = fetcher(get)
    out = await f.fetch("https://site.example/a")
    assert out.ok and get.proxies == [None] and out.proxy is None
    monkeypatch.setattr(settings, "require_proxy", True)
    refused = await f.fetch("https://site.example/a")
    assert not refused.ok and "no proxy is available" in refused.error and len(get.urls) == 1  # nothing was sent


async def test_a_job_that_opts_out_of_proxies_goes_direct_even_when_proxies_exist():
    get = Script(page())
    f, _, _ = fetcher(get, urls=(A,))
    out = await f.fetch("https://site.example/a", use_proxy=False)
    assert out.ok and get.proxies == [None]


async def test_when_every_proxy_must_rest_longer_than_the_cap_the_item_fails_without_waiting_forever(monkeypatch):
    monkeypatch.setattr(settings, "max_wait_seconds", 5)
    f, sleeps, pool = fetcher(Script(page()), urls=(A,))
    pool.failed(A)  # rests 60 s
    out = await f.fetch("https://site.example/a")
    assert not out.ok and "every proxy is resting" in out.error and not sleeps.waited


async def test_an_unsafe_address_is_refused_before_anything_is_sent(monkeypatch):
    monkeypatch.setattr(settings, "allow_private_hosts", False)
    get = Script(page())
    f, _, _ = fetcher(get)
    out = await f.fetch("http://169.254.169.254/latest/meta-data/")
    assert not out.ok and out.error.startswith("refused:") and get.urls == []


async def test_a_job_can_ask_for_a_slower_pace_never_a_faster_one(monkeypatch):
    monkeypatch.setattr(settings, "domain_delay_seconds", 2.0)
    now = [0.0]
    spaces = []

    class Limiter(DomainLimiter):
        def slot(self, domain, delay):
            spaces.append(delay)
            return super().slot(domain, delay)

    sleeps = Sleeps()
    f = Fetcher(ProxyPool([]), Limiter(clock=lambda: now[0], sleep=sleeps), get=Script(page()), sleep=sleeps)
    await f.fetch("https://site.example/a", delay=0.5)
    await f.fetch("https://site.example/a", delay=10)
    assert spaces == [2.0, 10]


async def test_requests_to_one_site_are_spaced_and_other_sites_are_not_held_up():
    now = [100.0]
    sleeps = Sleeps()
    limiter = DomainLimiter(clock=lambda: now[0], sleep=sleeps, rng=random.Random(1))
    async with limiter.slot("one.example", 2.0):
        pass
    async with limiter.slot("two.example", 2.0):
        pass  # a different site: no wait
    assert sleeps.waited == []
    async with limiter.slot("one.example", 2.0):
        pass  # the clock has not moved: it waits the rest of the gap (1.6 to 2.4 s)
    assert len(sleeps.waited) == 1 and 1.6 <= sleeps.waited[0] <= 2.4


async def test_one_request_at_a_time_per_site():
    limiter = DomainLimiter(sleep=lambda s: asyncio.sleep(0))
    running, peak = 0, 0

    async def use(domain):
        nonlocal running, peak
        async with limiter.slot(domain, 0):
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

    await asyncio.gather(*(use("one.example") for _ in range(5)))
    assert peak == 1


async def test_the_real_scrapling_fetcher_reads_a_page_over_http(site):
    out = await Fetcher(ProxyPool([])).fetch(f"{site.base}/search?q=dog")
    assert out.ok and out.status == 200
    assert out.page.css("h1::text").get() == "Results for dog"


async def test_the_real_scrapling_fetcher_reports_a_404_and_a_block_from_a_live_server(site):
    f = Fetcher(ProxyPool([]), sleep=lambda s: asyncio.sleep(0))
    gone = await f.fetch(f"{site.base}/missing")
    assert not gone.ok and gone.status == 404
    blocked = await f.fetch(f"{site.base}/bot", max_attempts=2)
    assert not blocked.ok and "blocked by the site" in blocked.error and site.count("/bot") == 2


async def test_scrapling_get_is_what_the_fetcher_uses_by_default():
    assert Fetcher(ProxyPool([]))._get is scrapling_get


async def test_a_redirect_to_a_private_address_is_not_followed(site):
    """The local site is on a private address, so its own redirect stands in for a public page that redirects to 169.254.169.254."""
    out = await Fetcher(ProxyPool([]), sleep=lambda s: asyncio.sleep(0)).fetch(f"{site.base}/redir", max_attempts=1)
    assert not out.ok and site.count("/search") == 0


async def test_a_proxy_that_rests_less_than_the_cap_is_waited_for_and_then_used(monkeypatch):
    monkeypatch.setattr(settings, "max_wait_seconds", 5)
    now = [1000.0]
    pool = ProxyPool([A], "round_robin", clock=lambda: now[0], rng=random.Random(1), failure_rest=3)
    pool.failed(A)  # rests 3 s
    sleeps = Sleeps()
    f = Fetcher(pool, DomainLimiter(sleep=sleeps), get=Script(page()), sleep=sleeps, rng=random.Random(1))
    out = await f.fetch("https://site.example/a")
    assert out.ok and out.attempts == 1 and sleeps.waited == [3.0]
