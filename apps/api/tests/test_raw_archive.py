"""app/raw_archive.py: off without a bucket, one gzipped JSON object per
call with it, and an S3 failure never breaks the pull."""

import asyncio
import gzip
import json
from datetime import datetime, timezone

from app import raw_archive
from app.config import settings


class FakeS3:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def put_object(self, **kwargs):
        if self.fail:
            raise RuntimeError("S3 down")
        self.calls.append(kwargs)


def test_raw_archive(monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(raw_archive, "_client", lambda: s3)

    monkeypatch.setattr(settings, "raw_archive_bucket", "")
    assert asyncio.run(raw_archive.archive("api", "dataforseo_keywords", {"a": 1})) is None
    assert s3.calls == []

    monkeypatch.setattr(settings, "raw_archive_bucket", "test-bucket")
    when = datetime(2026, 10, 3, tzinfo=timezone.utc)
    key = asyncio.run(raw_archive.archive("api", "dataforseo_keywords", {"published": when}, term="yoga mat"))
    assert key.startswith("api/dataforseo_keywords/dt=") and key.endswith(".json.gz")
    (call,) = s3.calls
    assert call["Bucket"] == "test-bucket" and call["Key"] == key
    doc = json.loads(gzip.decompress(call["Body"]))
    assert doc["source"] == "dataforseo_keywords" and doc["term"] == "yoga mat"
    assert doc["data"] == {"published": str(when)}

    monkeypatch.setattr(raw_archive, "_client", lambda: FakeS3(fail=True))
    assert asyncio.run(raw_archive.archive("api", "dataforseo_keywords", {})) is None
