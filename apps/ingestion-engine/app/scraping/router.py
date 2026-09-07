"""Router Agent (docs/INGESTION_AGENTIC_ARCHITECTURE.md §3/§5) — rule-based
for now, no LLM involved. Decides, for a target that hasn't been told
explicitly, whether it needs the plain httpx tier, Playwright
(needs_js), or Botasaurus (needs_antibot) — the same three tiers run.py
already knows how to reach, chosen automatically instead of hand-set.

An operator's explicit needs_js/needs_antibot on a ScrapeTarget always
wins over this (see run.py) — classify() only ever runs for a target
that leaves *both* unset (None), matching the architecture doc's NFR5:
agents choose *how* to fetch an approved target, never *whether*.

Not yet implemented from that doc's Router Agent scope: a robots.txt
check (FR2). This module is the static/JS-shell/bot-wall heuristic
(FR1) only.
"""

from __future__ import annotations

import re

import httpx

from app.scraping.fetch import USER_AGENT

# Literal strings the major challenge-page providers put on their own
# interstitial pages — matched against the raw response body. Real
# fingerprints of those providers' actual pages, not a guess dressed up
# as one.
_BOT_WALL_MARKERS = (
    "cf-browser-verification",
    "cf-chl-opt",  # Cloudflare's newer managed-challenge marker
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "just a moment...",  # Cloudflare's JS-challenge interstitial title
    "datadome",
    "perimeterx",
    "please verify you are a human",
    "px-captcha",
    "distil_r_captcha",  # Distil Networks / Imperva
    "incapsula incident id",
)

# A body this short after stripping tags/scripts/whitespace is almost
# certainly a JS shell — nav/footer boilerplate with no real content
# server-rendered — not a genuine thin page. Calibrated against two real
# pages while building this: quotes.toscrape.com/js/ (a page built
# specifically to demo "needs JS," 502 chars of nav/footer text and
# nothing else) vs. books.toscrape.com's real listing pages (27,000+
# chars) — the gap between "needs JS" and "doesn't" is not a close call
# in practice, so this errs toward the safe side of that gap: a false
# "needs_js" costs one unnecessary Playwright fetch, not wrong data.
_JS_SHELL_TEXT_THRESHOLD = 1000

# Per-process decision cache: classifying is a real network request, so a
# target routed once isn't re-probed on every scheduled run for the rest
# of this worker process's life. Not persisted across restarts — a
# durable version of this belongs on the Target Registry migration
# (docs/INGESTION_AGENTIC_ARCHITECTURE.md §5 step 1), not invented here.
_decision_cache: dict[str, tuple[bool, bool]] = {}


async def classify(url: str) -> tuple[bool, bool]:
    """Returns (needs_js, needs_antibot) for a target that set neither
    explicitly. Never raises — a probe failure (timeout, DNS, connection
    refused) is itself evidence the plain httpx tier won't work either,
    so it's treated as "try the antibot tier" rather than aborting the
    target's run before run_target() even gets a chance to isolate a
    real failure the normal way."""
    if url in _decision_cache:
        return _decision_cache[url]

    decision = await _probe(url)
    _decision_cache[url] = decision
    return decision


async def _probe(url: str) -> tuple[bool, bool]:
    try:
        async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True) as client:
            response = await client.get(url)
    except httpx.HTTPError:
        return False, True

    body = response.text
    lower = body.lower()

    if response.status_code in (403, 429, 503) or any(marker in lower for marker in _BOT_WALL_MARKERS):
        return False, True

    if len(_strip_tags(body)) < _JS_SHELL_TEXT_THRESHOLD:
        return True, False

    return False, False


def _strip_tags(html: str) -> str:
    # <script>/<style> content is not visible text — left in, it can make
    # a genuine JS shell (all its real content sitting in a data blob or
    # a client-side template inside <script>, nothing rendered server-
    # side) read as long enough to look like a real page. Confirmed
    # against quotes.toscrape.com/js/ while building this: its whole
    # dataset is inlined as `var data = [...]` inside a <script> tag.
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<[^>]+>", "", html).strip()
