"""Creates an empty database on the same Postgres server, for another market's copy of the app (docs/INDIA_DEPLOY.md: trend_intel_in).
Connects as the master user (from Secrets Manager on the server, app/config.py::migration_database_url) to the `postgres` maintenance
database. Safe to run twice: an existing database is left as it is. The migrations then build everything inside it (`alembic upgrade head`).

    docker-compose -f docker-compose.aws.yml -f docker-compose.india.yml run --rm migrate-in python -m scripts.create_database trend_intel_in
"""

from __future__ import annotations

import argparse
import asyncio
import re

import asyncpg
from sqlalchemy.engine import make_url

from app.config import migration_database_url


async def create(name: str) -> bool:
    """True when it was created, False when it already existed."""
    url = make_url(migration_database_url()).set(drivername="postgresql", database="postgres")
    conn = await asyncpg.connect(url.render_as_string(hide_password=False))
    try:
        if await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            return False
        await conn.execute(f'CREATE DATABASE "{name}"')  # name checked against a strict pattern in main()
        return True
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    name = parser.parse_args().name
    if not re.fullmatch(r"trend_intel_[a-z]{2}", name):
        raise SystemExit("the database name must look like trend_intel_in")
    print(f"{name}: {'created' if asyncio.run(create(name)) else 'already exists'}")


if __name__ == "__main__":
    main()
