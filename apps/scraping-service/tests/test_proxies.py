"""The proxy pool: rotation, resting after failures and blocks, and never showing credentials."""

import random

import pytest

from app.proxies import MAX_REST_SECONDS, BadProxy, ProxyPool, mask, parse_proxy_list

A, B, C = "http://u:p@10.0.0.1:3128", "http://10.0.0.2:3128", "socks5://u2:p2@10.0.0.3:1080"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def pool(urls=(A, B, C), strategy="round_robin", clock=None, **kw):
    return ProxyPool(list(urls), strategy, clock=clock or Clock(), rng=random.Random(1), **kw)


def test_the_list_takes_commas_or_lines_ignores_blanks_comments_and_repeats():
    text = f"{A}, {B}\n\n# resting\n {C}\n{A}\n"
    assert parse_proxy_list(text) == [A, B, C]
    assert parse_proxy_list("") == [] and parse_proxy_list(None) == []


@pytest.mark.parametrize("entry", ["10.0.0.1:3128", "ftp://10.0.0.1:21", "http://10.0.0.1", "http://:3128", "http://u:secret@10.0.0.1:99999"])
def test_a_malformed_proxy_is_refused_and_the_message_does_not_carry_the_password(entry):
    with pytest.raises(BadProxy) as caught:
        parse_proxy_list(entry)
    assert "secret" not in str(caught.value)


def test_a_proxy_is_only_ever_shown_without_its_credentials():
    assert mask(A) == "http://10.0.0.1:3128" and mask(C) == "socks5://10.0.0.3:1080"
    shown = str(pool().status())
    assert "u:p" not in shown and "u2" not in shown and "p2" not in shown


def test_round_robin_goes_through_the_proxies_in_turn():
    p = pool()
    assert [p.pick("site.example")[0] for _ in range(6)] == [A, B, C, A, B, C]


def test_random_follows_the_random_generator_and_not_the_round_robin_order():
    p = pool(strategy="random")
    expected = random.Random(1)
    picks = [p.pick("site.example")[0] for _ in range(12)]
    assert picks == [expected.choice([A, B, C]) for _ in range(12)]
    assert picks != [A, B, C] * 4 and set(picks) == {A, B, C}


def test_no_proxies_means_none_and_no_wait():
    assert pool(urls=()).pick("site.example") == (None, 0.0) and not pool(urls=())


def test_a_proxy_that_cannot_connect_rests_for_every_site_and_the_rest_doubles_up_to_a_cap():
    clock = Clock()
    p = pool(urls=(A, B), clock=clock, failure_rest=60)
    p.failed(A)
    assert {p.pick("one.example")[0] for _ in range(4)} == {B} and {p.pick("two.example")[0] for _ in range(4)} == {B}
    clock.now += 61
    assert A in {p.pick("one.example")[0] for _ in range(4)}  # rested
    p.failed(A)  # a second failure in a row: 120 s
    clock.now += 61
    assert {p.pick("one.example")[0] for _ in range(4)} == {B}
    for _ in range(20):
        p.failed(A)
    assert p.proxies[0].rest_until - clock.now <= MAX_REST_SECONDS


def test_a_success_clears_the_failures_in_a_row():
    p = pool(urls=(A,))
    p.failed(A); p.failed(A)
    p.succeeded(A)
    assert p.proxies[0].failures == 0 and p.proxies[0].successes == 1


def test_a_proxy_a_site_blocked_rests_for_that_site_only():
    clock = Clock()
    p = pool(urls=(A, B), clock=clock, blocked_rest=300)
    p.blocked(A, "amazon.example")
    assert {p.pick("amazon.example")[0] for _ in range(4)} == {B}
    assert A in {p.pick("other.example")[0] for _ in range(4)}  # still good for other sites
    clock.now += 301
    assert A in {p.pick("amazon.example")[0] for _ in range(4)}
    assert p.proxies[0].blocked == 1


def test_when_every_proxy_is_resting_the_one_that_rests_least_comes_back_with_the_wait():
    clock = Clock()
    p = pool(urls=(A, B), clock=clock, failure_rest=60)
    p.failed(A)
    clock.now += 10
    p.failed(B)  # B rests until +70 from the start, A until +60
    url, wait = p.pick("site.example")
    assert url == A and wait == pytest.approx(50)


def test_status_counts_what_is_ready_and_what_is_resting():
    clock = Clock()
    p = pool(clock=clock)
    p.failed(A)
    p.blocked(B, "amazon.example")
    s = p.status()
    assert s["configured"] == 3 and s["ready"] == 2
    by = {x["proxy"]: x for x in s["proxies"]}
    assert by["http://10.0.0.1:3128"]["resting_seconds"] == 60
    assert by["http://10.0.0.2:3128"]["resting_for_sites"] == ["amazon.example"] and by["http://10.0.0.2:3128"]["blocked"] == 1
