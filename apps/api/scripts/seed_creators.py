"""Loads an owner-approved creator list (e.g. scripts/india_youtube_creators.json) as approved, admin-added creators: the same rows Admin -> Creators
"Add creator" makes, without 26 clicks on a new deployment. Idempotent: a creator already known keeps its row and becomes approved.

    docker-compose -f docker-compose.aws.yml exec api python -m scripts.seed_creators scripts/india_youtube_creators.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.db import fresh_worker_session
from app.models import TrackedCreator
from app.routers.admin_creators import _PROFILE_URL, parse_handle


def load(path: Path) -> list[dict]:
    """The creators of a list file as rows to store; raises ValueError on a handle Admin -> Creators would refuse."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    platform = doc["platform"]
    rows = []
    for c in doc["creators"]:
        handle = parse_handle(platform, c["handle"])
        if handle is None:
            raise ValueError(f"not a {platform} handle: {c['handle']!r}")
        # A list may name each creator's own selling evidence (the 2026-12 selling-creator lists); the 2026-10 India list is wholesale channels.
        signals = c.get("signals") or (["wholesale / reseller channel", c["category"]] if c.get("category") else ["wholesale / reseller channel"])
        rows.append({"platform": platform, "handle": handle, "name": c["name"].strip() or handle, "profile_url": _PROFILE_URL[platform].format(handle),
                     "selling_signals": signals, "followers": c.get("followers")})
    return rows


async def seed(rows: list[dict]) -> tuple[int, int]:
    """(added, approved again)."""
    added = approved = 0
    async with fresh_worker_session() as db:
        for r in rows:
            row = await db.scalar(select(TrackedCreator).where(TrackedCreator.platform == r["platform"], TrackedCreator.handle == r["handle"]))
            if row is None:
                db.add(TrackedCreator(**r, status="approved", source="admin"))
                added += 1
            elif row.status != "approved":
                row.status, row.updated_at = "approved", datetime.now(timezone.utc)
                approved += 1
        await db.commit()
    return added, approved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    rows = load(args.path)
    added, approved = asyncio.run(seed(rows))
    print(f"{len(rows)} creators in the list: {added} added, {approved} approved again, {len(rows) - added - approved} already approved")


if __name__ == "__main__":
    main()
