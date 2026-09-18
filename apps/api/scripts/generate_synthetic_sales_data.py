"""Sprint 11 (docs/FORECASTING_ENGINE_PLAN.md) — synthetic sales-history
generator. A script, not a product feature: nothing in this repo has ever
collected real sales data (the plan doc's own gap analysis, §1.1), so
every later sprint (category popularity, the Phase-1 Demand Signal, and
eventually Phase 2's trained model) needs *something* realistic to test
against before any pilot org has uploaded real numbers.

Produces one CSV per demo org, spanning ~16 weeks of daily sales for a
handful of SKUs, with three properties deliberately built in so the data
actually exercises what a forecasting pipeline needs to handle rather than
being flat noise:
  - a slow per-product trend (some rising, some declining)
  - weekly seasonality (a weekend bump)
  - exactly one promotion window per org (a demand bump + a populated
    discount column) — Sprint 11's own acceptance criteria calls out
    "including seasonality and at least one promotion event"

Deterministic (fixed random seed) so re-running this produces byte-
identical CSVs — useful for the acceptance-criteria check and for anyone
diffing output across a code change to this script itself.

Usage (writes CSVs to scripts/demo_data/, or --out-dir to change that):

    docker compose exec api python -m scripts.generate_synthetic_sales_data
"""

from __future__ import annotations

import argparse
import csv
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

SEED = 20260917  # Sprint 11's own date — arbitrary but fixed, for determinism
WEEKS = 16
DAYS = WEEKS * 7
START_DATE = date(2026, 6, 1)


@dataclass
class DemoProduct:
    sku: str
    name: str
    base_daily_units: float
    weekly_trend_pct: float  # + rising, - declining, per week
    unit_price: float


@dataclass
class DemoOrg:
    slug: str
    category: str  # matches app/llm.py's CATEGORY_TAXONOMY
    products: list[DemoProduct]
    promo_sku: str
    promo_start_day: int  # offset from START_DATE
    promo_days: int
    promo_discount_pct: float
    promo_uplift_pct: float


DEMO_ORGS: list[DemoOrg] = [
    DemoOrg(
        slug="movewell-demo",
        category="fitness_wellness",
        products=[
            DemoProduct("MW-BOTTLE-01", "Insulated Water Bottle", base_daily_units=12, weekly_trend_pct=1.5, unit_price=28.0),
            DemoProduct("MW-MAT-01", "Yoga Mat", base_daily_units=6, weekly_trend_pct=0.3, unit_price=45.0),
            DemoProduct("MW-BAND-01", "Resistance Bands Set", base_daily_units=4, weekly_trend_pct=-0.8, unit_price=22.0),
            DemoProduct("MW-BAG-01", "Gym Bag", base_daily_units=3, weekly_trend_pct=0.5, unit_price=39.0),
        ],
        promo_sku="MW-BOTTLE-01",
        promo_start_day=7 * 9,
        promo_days=10,
        promo_discount_pct=15,
        promo_uplift_pct=45,
    ),
    DemoOrg(
        slug="glowlab-demo",
        category="beauty_personal_care",
        products=[
            DemoProduct("GL-SERUM-01", "Vitamin C Serum", base_daily_units=9, weekly_trend_pct=2.2, unit_price=32.0),
            DemoProduct("GL-CREAM-01", "Night Cream", base_daily_units=5, weekly_trend_pct=0.2, unit_price=38.0),
            DemoProduct("GL-MIST-01", "Facial Mist", base_daily_units=7, weekly_trend_pct=-0.4, unit_price=18.0),
        ],
        promo_sku="GL-SERUM-01",
        promo_start_day=7 * 5,
        promo_days=7,
        promo_discount_pct=20,
        promo_uplift_pct=60,
    ),
    DemoOrg(
        slug="hearthome-demo",
        category="home",
        products=[
            DemoProduct("HH-CANDLE-01", "Soy Candle", base_daily_units=10, weekly_trend_pct=-1.0, unit_price=24.0),
            DemoProduct("HH-THROW-01", "Knit Throw Blanket", base_daily_units=4, weekly_trend_pct=1.0, unit_price=55.0),
            DemoProduct("HH-DIFFUSER-01", "Reed Diffuser", base_daily_units=5, weekly_trend_pct=0.6, unit_price=29.0),
        ],
        promo_sku="HH-THROW-01",
        promo_start_day=7 * 12,
        promo_days=14,
        promo_discount_pct=10,
        promo_uplift_pct=30,
    ),
    DemoOrg(
        slug="trailgear-demo",
        category="outdoor",
        products=[
            DemoProduct("TG-PACK-01", "Daypack 20L", base_daily_units=6, weekly_trend_pct=1.8, unit_price=65.0),
            DemoProduct("TG-BOTTLE-01", "Collapsible Bottle", base_daily_units=8, weekly_trend_pct=0.4, unit_price=15.0),
            DemoProduct("TG-JACKET-01", "Rain Shell", base_daily_units=3, weekly_trend_pct=-0.6, unit_price=89.0),
        ],
        promo_sku="TG-PACK-01",
        promo_start_day=7 * 3,
        promo_days=7,
        promo_discount_pct=25,
        promo_uplift_pct=55,
    ),
]


def _generate_org_rows(org: DemoOrg, rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    for day_offset in range(DAYS):
        current_date = START_DATE + timedelta(days=day_offset)
        week_number = day_offset // 7
        is_weekend = current_date.weekday() >= 5  # Sat/Sun

        for product in org.products:
            trend_multiplier = 1 + (product.weekly_trend_pct / 100) * week_number
            weekend_multiplier = 1.35 if is_weekend else 1.0

            in_promo = (
                product.sku == org.promo_sku
                and org.promo_start_day <= day_offset < org.promo_start_day + org.promo_days
            )
            promo_multiplier = 1 + (org.promo_uplift_pct / 100) if in_promo else 1.0

            expected_units = product.base_daily_units * trend_multiplier * weekend_multiplier * promo_multiplier
            # Poisson-ish noise via a simple normal-then-clamp — good enough
            # for demo data, not a claim about real-world demand variance.
            units_sold = max(0, round(rng.gauss(expected_units, expected_units * 0.2)))

            discount = org.promo_discount_pct if in_promo else 0
            revenue = round(units_sold * product.unit_price * (1 - discount / 100), 2)

            rows.append(
                {
                    "date": current_date.isoformat(),
                    "sku": product.sku,
                    "units_sold": units_sold,
                    "revenue": revenue,
                    "discount": discount,
                    "sales_channel": "online",
                }
            )
    return rows


def generate(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for org in DEMO_ORGS:
        rng = random.Random(f"{SEED}:{org.slug}")  # per-org seed, still deterministic overall
        rows = _generate_org_rows(org, rng)
        path = out_dir / f"{org.slug}.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["date", "sku", "units_sold", "revenue", "discount", "sales_channel"])
            writer.writeheader()
            writer.writerows(rows)
        written.append(path)
        promo_units = sum(r["units_sold"] for r in rows if r["discount"] > 0)
        print(
            f"{org.slug} ({org.category}): {len(rows)} rows across {len(org.products)} SKUs, "
            f"{org.promo_days}-day promo on {org.promo_sku} ({promo_units} promo-window units) -> {path}"
        )
    return written


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).parent / "demo_data",
        help="Directory to write one CSV per demo org into (default: scripts/demo_data/)",
    )
    args = parser.parse_args()
    generate(args.out_dir)
