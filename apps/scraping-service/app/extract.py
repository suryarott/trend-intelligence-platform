"""From a fetched page to rows of short values, with CSS selectors the caller supplies.

A selector is Scrapling's CSS ("h1::text", "a.item::attr(href)", ".price::text"). Without a row selector the page is one row; with one, every
matching element is a row and the field selectors are read inside it. A value is whitespace-collapsed and cut to `max_value_chars`: the service
keeps short facts from a page (a title, a price, a link), never the page's text.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

from app.config import settings

MAX_LIST_VALUES = 50


def build_url(template: str, keyword: str) -> str:
    return template.replace("{keyword}", quote_plus(keyword))


def _clean(value: Any) -> str:
    return " ".join(str(value).split())[: settings.max_value_chars]


def _field(node, css: str, many: bool):
    selected = node.css(css)
    if many:
        return [v for v in (_clean(x) for x in selected.getall()[:MAX_LIST_VALUES]) if v]
    first = selected.get()
    return _clean(first) if first is not None and _clean(first) else None


def _row(node, fields: dict[str, tuple[str, bool]]) -> dict:
    return {name: _field(node, css, many) for name, (css, many) in fields.items()}


def _filled(row: dict) -> bool:
    return any(v not in (None, "", []) for v in row.values())


def extract_rows(page, fields: dict[str, tuple[str, bool]], row_selector: str | None, max_rows: int | None = None) -> list[dict]:
    """The rows of a page; fields is {name: (css, many)}. Rows with no value at all are dropped."""
    limit = min(max_rows or settings.max_rows_per_page, settings.max_rows_per_page)
    if row_selector:
        rows = [_row(el, fields) for el in page.css(row_selector)[:limit]]
    else:
        rows = [_row(page, fields)]
    return [r for r in rows if _filled(r)]
