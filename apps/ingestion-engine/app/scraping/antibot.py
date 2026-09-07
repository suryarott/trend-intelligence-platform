"""Third fetch tier, for targets that need to clear a real bot-detection
system (Cloudflare, Datadome, PerimeterX, ...) rather than just needing
JavaScript rendered — that's still fetch.py's Playwright tier. A vanilla
Playwright/Selenium browser is itself detectable (navigator.webdriver,
CDP artifacts, the automation flags these systems fingerprint against);
Botasaurus (github.com/omkarcloud/botasaurus) drives a real, unmodified
Chrome directly over the DevTools Protocol without those tells, so it's
reached for only when a target is actually known to need it
(ScrapeTarget.needs_antibot=True) — same "don't pay for the heavy tool by
default" reasoning fetch.py already applies to needs_js.

Botasaurus's own @browser decorator is synchronous and manages its own
Chrome process end to end (launch, navigate, close); it is run on a worker
thread via asyncio.to_thread so it doesn't block this service's event
loop the way every other function in app/scraping does.
"""

from __future__ import annotations

import asyncio

from botasaurus.browser import Driver, browser

from app.scraping.fetch import USER_AGENT


@browser(
    headless=True,
    block_images=True,
    # A worker process has no one to answer an interactive debug prompt —
    # both flags below are belt-and-suspenders to guarantee a failure
    # raises back to run_target() (which already isolates one target's
    # failure from the rest, see run.py) instead of hanging the task.
    raise_exception=True,
    close_on_crash=True,
    create_error_logs=False,
    output=None,  # don't write output/<fn_name>.json per call — we want the return value only
    user_agent=USER_AGENT,
)
def _fetch_html_antibot(driver: Driver, url: str) -> str:
    driver.google_get(url, bypass_cloudflare=True)
    return driver.page_html


async def fetch_html_antibot(url: str) -> str:
    return await asyncio.to_thread(_fetch_html_antibot, url)
