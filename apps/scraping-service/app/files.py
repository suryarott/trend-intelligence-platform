"""Bulk files: a list of keywords and/or addresses to fetch, from a .txt, .csv, .json or .jsonl file.

.txt   one value per line ("#" starts a comment line); a value that starts with http:// or https:// is an address, anything else a keyword
.csv   a header row naming a column keyword / keywords / phrase / query / term (keywords) or url / urls / link / address (addresses);
       without such a header the first column is read and every row, the first included, is a value
.json  a list of strings or of objects with those fields, or {"keywords": [...], "urls": [...]}
.jsonl one of those values (a string or an object) per line

Values are trimmed and de-duplicated in order. Nothing here is fetched or trusted: the caller checks the addresses (app/safety.py).
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field

KEYWORD_COLUMNS = ("keyword", "keywords", "phrase", "query", "term")
URL_COLUMNS = ("url", "urls", "link", "address")
MAX_KEYWORD_CHARS = 200
MAX_URL_CHARS = 2000


class BadFile(ValueError):
    pass


@dataclass
class Parsed:
    keywords: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    skipped: int = 0  # empty, too long, or repeated values


def _is_url(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


class _Collector:
    def __init__(self, limit: int) -> None:
        self.parsed = Parsed()
        self._seen: set[tuple[str, str]] = set()
        self._limit = limit

    def add(self, value, kind: str | None = None) -> None:
        text = " ".join(str(value).split()) if value is not None else ""
        if not text:
            self.parsed.skipped += 1
            return
        kind = kind or ("urls" if _is_url(text) else "keywords")
        if len(text) > (MAX_URL_CHARS if kind == "urls" else MAX_KEYWORD_CHARS) or (kind, text.lower()) in self._seen:
            self.parsed.skipped += 1
            return
        if len(self.parsed.keywords) + len(self.parsed.urls) >= self._limit:
            raise BadFile(f"the file has more than {self._limit} values")
        self._seen.add((kind, text.lower()))
        getattr(self.parsed, kind).append(text)


def _from_object(collector: _Collector, item) -> None:
    if isinstance(item, str):
        collector.add(item)
    elif isinstance(item, dict):
        lowered = {str(k).lower(): v for k, v in item.items()}
        found = False
        for column in KEYWORD_COLUMNS:
            if column in lowered:
                collector.add(lowered[column], "keywords")
                found = True
                break
        for column in URL_COLUMNS:
            if column in lowered:
                collector.add(lowered[column], "urls")
                found = True
                break
        if not found:
            collector.parsed.skipped += 1
    else:
        collector.parsed.skipped += 1


def _csv(collector: _Collector, text: str) -> None:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return
    header = [c.strip().lower() for c in rows[0]]
    kw = next((header.index(c) for c in KEYWORD_COLUMNS if c in header), None)
    ur = next((header.index(c) for c in URL_COLUMNS if c in header), None)
    if kw is None and ur is None:  # no header: the first column, every row
        for row in rows:
            collector.add(row[0] if row else "")
        return
    for row in rows[1:]:
        if kw is not None and kw < len(row):
            collector.add(row[kw], "keywords")
        if ur is not None and ur < len(row):
            collector.add(row[ur], "urls")


def parse_upload(filename: str, content: bytes, limit: int) -> Parsed:
    """The values of an uploaded file; raises BadFile for a type, encoding or shape it does not handle, or for more than `limit` values."""
    name = (filename or "").lower()
    if not name.endswith((".txt", ".csv", ".json", ".jsonl")):
        raise BadFile("upload a .txt, .csv, .json or .jsonl file")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BadFile("the file is not UTF-8 text") from None
    collector = _Collector(limit)
    if name.endswith(".txt"):
        for line in text.splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                collector.add(line)
    elif name.endswith(".csv"):
        try:
            _csv(collector, text)
        except csv.Error as exc:
            raise BadFile(f"the CSV could not be read: {exc}") from None
    elif name.endswith(".jsonl"):
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    _from_object(collector, json.loads(line))
                except json.JSONDecodeError:
                    raise BadFile(f"line {number} is not JSON") from None
    else:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise BadFile("the file is not valid JSON") from None
        if isinstance(data, dict) and ("keywords" in data or "urls" in data):
            for value in data.get("keywords") or []:
                collector.add(value, "keywords")
            for value in data.get("urls") or []:
                collector.add(value, "urls")
        elif isinstance(data, list):
            for item in data:
                _from_object(collector, item)
        else:
            raise BadFile('the JSON must be a list or {"keywords": [...], "urls": [...]}')
    if not collector.parsed.keywords and not collector.parsed.urls:
        raise BadFile("the file has no keywords or addresses")
    return collector.parsed
