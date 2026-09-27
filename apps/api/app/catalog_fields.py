"""Validation shared by the manual product form and the catalog CSV
import, so both paths accept exactly the same values."""

from __future__ import annotations

from urllib.parse import urlparse

from app.llm import CATEGORY_TAXONOMY

MAX_SKU_LENGTH = 100
MAX_URL_LENGTH = 2000


def clean_sku(value: str | None) -> str | None:
    sku = (value or "").strip()
    if not sku:
        return None
    if len(sku) > MAX_SKU_LENGTH:
        raise ValueError(f"SKU longer than {MAX_SKU_LENGTH} characters")
    return sku


def clean_image_url(value: str | None) -> str | None:
    """http(s) only — the URL is rendered as an <img src> in every
    teammate's browser, so javascript:/data: URLs are refused."""
    url = (value or "").strip()
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or len(url) > MAX_URL_LENGTH:
        raise ValueError("image_url must be an http(s) URL")
    return url


def split_category(value: str | None) -> tuple[str | None, str | None]:
    """A client-supplied category -> (taxonomy_category, client_category).

    Matching, relevance and forecasting all key off CATEGORY_TAXONOMY
    (app/llm.py), so a value that is one of those keys is used directly.
    Anything else ("Men's Running", "Serums") is the client's own label:
    kept for display in attributes["client_category"], while the taxonomy
    category still comes from attribute extraction.
    """
    raw = (value or "").strip()
    if not raw:
        return None, None
    key = raw.lower().replace(" & ", "_").replace(" ", "_").replace("-", "_")
    if key in CATEGORY_TAXONOMY:
        return key, None
    return None, raw
