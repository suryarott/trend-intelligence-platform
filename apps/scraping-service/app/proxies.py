"""The proxy pool: which proxy the next request leaves from, and which ones are resting.

A request that gets blocked (403, 429, a bot-check page) or cannot connect is the pool's signal, not just the fetcher's: the proxy rests, for that
site only when the site blocked it, for every site when it could not connect (doubling with each failure in a row, to 15 minutes), and the next
request goes out from another one. A proxy that works clears its failures.

Any HTTP, HTTPS or SOCKS proxy works: a small Squid on an EC2 instance with its own Elastic IP, a rotating gateway from a provider, anything
that takes "scheme://user:pass@host:port". Datacenter addresses (AWS included) are the ones large sites block most, so watch /v1/proxies and the
blocked counts before relying on them.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

SCHEMES = {"http", "https", "socks4", "socks5", "socks5h"}
MAX_REST_SECONDS = 900


class BadProxy(ValueError):
    pass


def mask(url: str) -> str:
    """scheme://host:port, never the credentials: the only form of a proxy that is logged or returned."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.hostname}{':' + str(parts.port) if parts.port else ''}"


def parse_proxy_list(text: str) -> list[str]:
    """Proxy URLs from comma- or newline-separated text; blank entries and #-comments are ignored, a malformed one raises BadProxy
    (naming its masked form, never its credentials)."""
    urls: list[str] = []
    for raw in re.split(r"[,\n]", text or ""):
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        parts = urlsplit(entry)
        try:
            port = parts.port
        except ValueError:
            port = None
        if parts.scheme not in SCHEMES or not parts.hostname or port is None:
            raise BadProxy(f"not a proxy URL (scheme://[user:pass@]host:port): {parts.scheme or '?'}://{parts.hostname or '?'}")
        if entry not in urls:
            urls.append(entry)
    return urls


@dataclass
class Proxy:
    url: str
    label: str
    successes: int = 0
    failures: int = 0  # in a row
    blocked: int = 0  # in total
    rest_until: float = 0.0
    site_rest_until: dict[str, float] = field(default_factory=dict)

    def resting_for(self, domain: str, now: float) -> float:
        return max(self.rest_until - now, self.site_rest_until.get(domain, 0.0) - now, 0.0)


class ProxyPool:
    def __init__(self, urls: list[str], strategy: str = "round_robin", blocked_rest: float = 300.0, failure_rest: float = 60.0,
                 clock=time.monotonic, rng: random.Random | None = None) -> None:
        self.proxies = [Proxy(u, mask(u)) for u in urls]
        self._by_url = {p.url: p for p in self.proxies}
        self._strategy = strategy
        self._blocked_rest = blocked_rest
        self._failure_rest = failure_rest
        self._clock = clock
        self._rng = rng or random.Random()
        self._next = 0

    def __bool__(self) -> bool:
        return bool(self.proxies)

    def pick(self, domain: str) -> tuple[str | None, float]:
        """(proxy URL, seconds to wait before using it). A proxy that is not resting for this site goes first, by the strategy; when every
        one is resting, the one that rests the least, with the wait. (None, 0) when there are no proxies."""
        if not self.proxies:
            return None, 0.0
        now = self._clock()
        ready = [p for p in self.proxies if p.resting_for(domain, now) == 0.0]
        if ready:
            if self._strategy == "random":
                return self._rng.choice(ready).url, 0.0
            self._next += 1
            return ready[(self._next - 1) % len(ready)].url, 0.0
        soonest = min(self.proxies, key=lambda p: p.resting_for(domain, now))
        return soonest.url, soonest.resting_for(domain, now)

    def succeeded(self, url: str) -> None:
        proxy = self._by_url.get(url)
        if proxy:
            proxy.successes += 1
            proxy.failures = 0

    def failed(self, url: str) -> None:
        """The proxy could not connect or timed out: it rests for every site."""
        proxy = self._by_url.get(url)
        if proxy:
            proxy.failures += 1
            rest = min(self._failure_rest * 2 ** (proxy.failures - 1), MAX_REST_SECONDS)
            proxy.rest_until = self._clock() + rest

    def blocked(self, url: str, domain: str) -> None:
        """The site refused or challenged the proxy: it rests for that site only."""
        proxy = self._by_url.get(url)
        if proxy:
            proxy.blocked += 1
            proxy.site_rest_until[domain] = self._clock() + self._blocked_rest

    def status(self) -> dict:
        now = self._clock()
        return {
            "configured": len(self.proxies),
            "ready": sum(1 for p in self.proxies if p.rest_until <= now),
            "proxies": [
                {"proxy": p.label, "successes": p.successes, "failures_in_a_row": p.failures, "blocked": p.blocked,
                 "resting_seconds": round(max(p.rest_until - now, 0.0)),
                 "resting_for_sites": sorted(d for d, t in p.site_rest_until.items() if t > now)}
                for p in self.proxies
            ],
        }
