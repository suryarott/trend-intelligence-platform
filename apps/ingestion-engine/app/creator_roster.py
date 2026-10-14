"""Public creator search seeds supplied for the Discover pilot.

This roster contains display names and platform/category metadata, not
profile URLs. Searches are therefore keyword searches; results are not
treated as verified profile monitoring unless the returned post identifies
the creator.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

CREATOR_ROSTER_VERSION = "creator-roster-2026-10-10.1"
ROSTER_PATH = Path(__file__).parent / "data" / "creator_roster.csv"


def search_seeds() -> list[str]:
    """Return one stable query per creator; the actor rotates its capped batch."""
    with ROSTER_PATH.open(encoding="utf-8-sig", newline="") as roster_file:
        rows = csv.DictReader(roster_file)
        seeds = []
        seen = set()
        for row in rows:
            name = (row.get("Creator / Channel") or "").strip()
            if not name:
                continue
            # Keep a parenthetical channel alias (e.g. MKBHD), while removing
            # the punctuation that search APIs interpret inconsistently.
            seed = re.sub(r"[()]", " ", name)
            seed = " ".join(seed.split())
            if seed.casefold() not in seen:
                seeds.append(seed)
                seen.add(seed.casefold())
    return seeds
