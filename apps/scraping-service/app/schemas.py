"""The shapes of the API: what a job asks for and what the service answers."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    css: str = Field(min_length=1, max_length=300)
    all: bool = False  # every match as a list, instead of the first as one value


class Target(BaseModel):
    """What to fetch for each keyword and what to keep from the page."""

    model_config = ConfigDict(extra="forbid")
    url_template: str | None = Field(default=None, max_length=2000)  # "https://site.example/search?q={keyword}"
    row_selector: str | None = Field(default=None, max_length=300)
    selectors: dict[str, FieldSpec | str]
    max_rows: int | None = Field(default=None, ge=1, le=1000)

    @field_validator("selectors")
    @classmethod
    def _selectors(cls, value):
        if not value or len(value) > 20:
            raise ValueError("give between 1 and 20 selectors")
        for name in value:
            if not _NAME.match(name):
                raise ValueError(f"selector name {name!r}: start with a letter, then letters, digits or _ (40 at most)")
        return value

    def fields(self) -> dict[str, tuple[str, bool]]:
        return {name: ((f, False) if isinstance(f, str) else (f.css, f.all)) for name, f in self.selectors.items()}


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use_proxy: bool = True
    delay_seconds: float | None = Field(default=None, ge=0, le=60)  # pause between requests to one site; never less than the service's own
    max_attempts: int | None = Field(default=None, ge=1, le=6)
    timeout_seconds: int | None = Field(default=None, ge=1, le=120)


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    keywords: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    target: Target
    options: Options = Field(default_factory=Options)

    @model_validator(mode="after")
    def _shape(self):
        if not self.keywords and not self.urls:
            raise ValueError("give at least one keyword or address")
        if self.keywords and not (self.target.url_template and "{keyword}" in self.target.url_template):
            raise ValueError('keywords need target.url_template with {keyword} in it, for example "https://site.example/search?q={keyword}"')
        return self


class UploadSpec(BaseModel):
    """The `spec` field of an upload: the job without its keywords and addresses, which come from the file."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    target: Target
    options: Options = Field(default_factory=Options)


class Counts(BaseModel):
    queued: int = 0
    running: int = 0
    done: int = 0
    failed: int = 0
    cancelled: int = 0


class JobOut(BaseModel):
    id: str
    name: str | None
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    total: int
    counts: Counts
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    target: Target
    options: Options
    skipped: int = 0  # values of an uploaded file that were empty, too long or repeated


class ResultRow(BaseModel):
    keyword: str | None
    url: str | None
    status: str
    http_status: int | None
    error: str | None
    proxy: str | None
    rows: list[dict]


class ResultsOut(BaseModel):
    job_id: str
    total: int
    items: list[ResultRow]
