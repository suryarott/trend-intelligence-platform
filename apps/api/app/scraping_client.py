"""The API's only way to the scraping service (apps/scraping-service), which fetches pages for keywords and bulk files through rotating proxies.

The service has its own token and is not reachable from the internet; a failure of it is shown to the admin as a plain message (bad gateway),
never as the service's own error, and the token is never put in a message or a log line.
"""

from __future__ import annotations

import httpx
from fastapi import HTTPException

from app.config import settings

_transport: httpx.AsyncBaseTransport | None = None  # tests put a fake service here


def _client() -> httpx.AsyncClient:
    if not settings.scraping_engine_token:
        raise HTTPException(503, "The scraping engine is not set up: SCRAPING_ENGINE_TOKEN is empty.")
    return httpx.AsyncClient(
        base_url=settings.scraping_engine_url, headers={"Authorization": f"Bearer {settings.scraping_engine_token}"},
        timeout=settings.scraping_engine_timeout_seconds, transport=_transport,
    )


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except Exception:  # noqa: BLE001 — not JSON
        detail = None
    if isinstance(detail, list):  # the service's own validation errors
        return "; ".join(f"{'.'.join(str(p) for p in e.get('loc', [])[1:])}: {e.get('msg')}".lstrip(": ") for e in detail if isinstance(e, dict))[:500]
    return str(detail)[:500] if detail else "The scraping engine refused the request."


def _error(response: httpx.Response) -> HTTPException:
    code = response.status_code
    if code in (401, 503):  # its token or its own setup, not something the admin did
        return HTTPException(502, "The scraping engine did not accept the API's token or is not set up.")
    if code >= 500:
        return HTTPException(502, f"The scraping engine failed ({code}).")
    return HTTPException(code, _detail(response))  # 404, 409, 413, 422: the admin's request, with the service's reason


async def call(method: str, path: str, **kwargs) -> httpx.Response:
    """One request to the service; raises HTTPException for every failure (unreachable, refused, or an error answer)."""
    async with _client() as client:
        try:
            response = await client.request(method, path, **kwargs)
        except httpx.HTTPError:
            raise HTTPException(502, "The scraping engine is not reachable.") from None
    if response.status_code >= 400:
        raise _error(response)
    return response
