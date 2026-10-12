"""One polite fetch: the address is checked (app/safety.py), one request at a time per site with a pause between them, the request leaves
from the next proxy of the pool (app/proxies.py), and a block, a refusal or a failed connection is retried from another proxy after a pause.

The page is fetched with Scrapling's plain fetcher (curl_cffi, which copies a browser's TLS handshake and headers). A bot-check page is
recognised and treated as a block: the proxy rests for that site and the request is tried again from another; a CAPTCHA is never solved, a
login is never used and no browser is started.
"""

from __future__ import annotations

import asyncio
import random
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.config import settings
from app.proxies import ProxyPool, mask
from app.safety import UnsafeTarget, ensure_safe

BLOCK_STATUSES = {403, 429, 503}
BLOCK_MARKERS = (
    "captcha", "robot check", "are you a human", "unusual traffic", "verify you are human", "access denied",
    "enable javascript and cookies", "automated access", "to discuss automated access",
)
MAX_BLOCK_PAGE_BYTES = 30_000  # a real page that merely mentions "captcha" is longer than a bot-check page


def looks_blocked(status: int | None, body: str) -> bool:
    if status in BLOCK_STATUSES:
        return True
    return status == 200 and len(body) < MAX_BLOCK_PAGE_BYTES and any(m in body.lower() for m in BLOCK_MARKERS)


class DomainLimiter:
    """One request at a time per site, with at least `delay` seconds (give or take 20%) between the end of one and the start of the next."""

    def __init__(self, clock=time.monotonic, sleep=asyncio.sleep, rng: random.Random | None = None) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._next: dict[str, float] = {}
        self._clock, self._sleep, self._rng = clock, sleep, rng or random.Random()

    @asynccontextmanager
    async def slot(self, domain: str, delay: float):
        lock = self._locks.setdefault(domain, asyncio.Lock())
        async with lock:
            wait = self._next.get(domain, 0.0) - self._clock()
            if wait > 0:
                await self._sleep(wait)
            try:
                yield
            finally:
                self._next[domain] = self._clock() + delay * self._rng.uniform(0.8, 1.2)


@dataclass
class Outcome:
    ok: bool
    status: int | None = None
    page: Any = None
    error: str | None = None
    attempts: int = 0
    proxy: str | None = None  # the last proxy used, without credentials


GetFn = Callable[[str, str | None, int], Awaitable[Any]]  # (url, proxy URL or None, timeout seconds) -> a response with .status, .body, .headers


async def scrapling_get(url: str, proxy: str | None, timeout: int):
    from scrapling.fetchers import AsyncFetcher  # imported late: it pulls the whole fetcher stack

    # retries=1 is one attempt: this module owns retrying, so that every retry can leave from another proxy
    return await AsyncFetcher.get(
        url, proxy=proxy, timeout=timeout, retries=1, impersonate=settings.impersonate, follow_redirects="safe", stealthy_headers=True
    )


def _retry_after(page) -> float | None:
    try:
        return max(float(page.headers.get("Retry-After")), 0.0)
    except (AttributeError, TypeError, ValueError):
        return None


class Fetcher:
    def __init__(self, pool: ProxyPool, limiter: DomainLimiter | None = None, get: GetFn = scrapling_get, sleep=asyncio.sleep,
                 rng: random.Random | None = None) -> None:
        self.pool, self.limiter, self._get, self._sleep = pool, limiter or DomainLimiter(), get, sleep
        self._rng = rng or random.Random()

    def _backoff(self, attempt: int) -> float:
        return min(2.0**attempt, 30.0) * self._rng.uniform(0.8, 1.2)

    async def fetch(self, url: str, *, use_proxy: bool = True, delay: float | None = None, max_attempts: int | None = None,
                    timeout: int | None = None) -> Outcome:
        try:
            domain = await ensure_safe(url)
        except UnsafeTarget as exc:
            return Outcome(False, error=f"refused: {exc}")
        attempts = max_attempts or settings.max_attempts
        pause = max(delay or 0.0, settings.domain_delay_seconds)  # a job can ask for a slower pace, never a faster one
        timeout = timeout or settings.timeout_seconds
        error: str | None = None
        status: int | None = None
        label: str | None = None
        for attempt in range(1, attempts + 1):
            proxy_url: str | None = None
            if use_proxy and self.pool:
                proxy_url, wait = self.pool.pick(domain)
                if wait > settings.max_wait_seconds:
                    resting = "every proxy is resting after failures or blocks" + (f" (last error: {error})" if error else "")
                    return Outcome(False, status, error=resting, attempts=attempt - 1, proxy=label)
                if wait:
                    await self._sleep(wait)
            elif settings.require_proxy:
                return Outcome(False, error="no proxy is available and direct requests are not allowed", attempts=attempt - 1)
            label = mask(proxy_url) if proxy_url else None
            try:
                async with self.limiter.slot(domain, pause):
                    page = await asyncio.wait_for(self._get(url, proxy_url, timeout), timeout + 5)
            except Exception as exc:  # noqa: BLE001 — a refused connection, a timeout, a dead proxy, a TLS error
                error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if proxy_url:
                    error = error.replace(proxy_url, label or "proxy")  # the error text may carry the proxy's credentials
                    self.pool.failed(proxy_url)
                await self._sleep(self._backoff(attempt))
                continue
            status = getattr(page, "status", None)
            body = bytes(getattr(page, "body", b"") or b"")[:60_000].decode("utf-8", "ignore")
            if looks_blocked(status, body):
                error = f"blocked by the site (HTTP {status})"
                if proxy_url:
                    self.pool.blocked(proxy_url, domain)
                await self._sleep(min(_retry_after(page) or self._backoff(attempt), settings.max_wait_seconds))
                continue
            if status is not None and status >= 500:
                error = f"HTTP {status}"
                await self._sleep(self._backoff(attempt))
                continue
            if status is not None and status >= 400:
                return Outcome(False, status, error=f"HTTP {status}", attempts=attempt, proxy=label)  # a missing page is not retried
            if proxy_url:
                self.pool.succeeded(proxy_url)
            return Outcome(True, status, page, attempts=attempt, proxy=label)
        return Outcome(False, status, error=error or "no attempt was made", attempts=attempts, proxy=label)
