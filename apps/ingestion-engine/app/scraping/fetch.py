"""Two-tier fetch: plain HTTP first (cheap, fast), a real headless
browser only when a target is actually marked as needing one
(ScrapeTarget.needs_js). Paying Playwright's overhead — spinning up
Chromium — for every single page when most category/listing pages are
plain server-rendered HTML would be wasteful; this is the same "don't
reach for the heavy tool by default" reasoning as the main app's
httpx-then-Playwright split, just made explicit here as the whole
design rather than an afterthought.
"""

from __future__ import annotations

import httpx

USER_AGENT = "Mozilla/5.0 (compatible; TrendIntelligenceBot/0.1; +https://example.com/bot)"


async def fetch_html(url: str, needs_js: bool = False) -> str:
    if not needs_js:
        async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.text

    # Imported here, not at module level — Playwright's own browser
    # process only needs to exist for the targets that actually declare
    # needs_js=True, same "don't pay for what you don't use" reasoning
    # apps/api's connectors already apply to pytrends.
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            page = await browser.new_page(user_agent=USER_AGENT)
            await page.goto(url, wait_until="networkidle", timeout=20000)
            return await page.content()
        finally:
            await browser.close()
