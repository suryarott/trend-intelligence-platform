"""Rotate the 4 app-level DB role passwords from environment variables —
closes the gap flagged in infra/terraform/README.md: migrations 0001,
0013, 0017, and 0024 each hardcode a role's password
(app_user_local_pw, app_admin_local_pw, app_ingestion_local_pw,
app_forecasting_local_pw), every one explicitly commented
"local-dev-only". Those migrations already ran against the local dev
database and stay untouched — this codebase treats an applied migration
as immutable (same convention as scoring_rules versioning/BR-018), so
the fix is a new migration that ALTERs the password, not an edit to the
original CREATE ROLE statements.

Revision ID: 0032_rotate_role_passwords
Revises: 0031_opportunity_feedback
Create Date: 2026-09-22

A NO-OP everywhere the corresponding environment variable isn't set —
local dev (docker-compose.yml hardcodes DATABASE_URL/
DATABASE_URL_PLATFORM_ADMIN using the original local-dev passwords, and
never sets these vars) keeps working exactly as before, zero config
change required. Only a real deployment that explicitly sets one of
these before running `alembic upgrade head` gets that role's password
rotated to a real secret.

Whoever deploys somewhere real MUST set the matching connection-string
env var (DATABASE_URL for app_user, DATABASE_URL_ADMIN's role is the
Postgres superuser and is untouched here, DATABASE_URL_PLATFORM_ADMIN
for app_admin, plus apps/ingestion-engine's and apps/forecasting-engine's
own DATABASE_URL for app_ingestion/app_forecasting) to use the SAME
password passed here — this migration only changes the role in
Postgres, it has no way to also update every service's own connection
string.

    APP_USER_DB_PASSWORD
    APP_ADMIN_DB_PASSWORD
    APP_INGESTION_DB_PASSWORD
    APP_FORECASTING_DB_PASSWORD

One-time rotation, not an ongoing secret-rotation mechanism: re-running
`alembic upgrade head` against a database that already has this
migration applied does nothing further, even if the environment
variable's value changes later (alembic only runs a migration once,
tracked in alembic_version) — rotating an already-real password again is
an operational task (a plain ALTER ROLE, run by hand or by a separate
script), not something layered onto this migration.
"""

import os
from typing import Sequence, Union

from alembic import op

revision: str = "0032_rotate_role_passwords"
down_revision: Union[str, None] = "0031_opportunity_feedback"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Mirrors each original migration's own LOCAL_PASSWORD constant exactly
# (0001/0013/0017/0024) — needed here only so downgrade() can put a role
# back to its original local-dev value; upgrade() never uses these.
_LOCAL_DEFAULTS = {
    "app_user": "app_user_local_pw",
    "app_admin": "app_admin_local_pw",
    "app_ingestion": "app_ingestion_local_pw",
    "app_forecasting": "app_forecasting_local_pw",
}

_ROLE_ENV_VARS = {
    "app_user": "APP_USER_DB_PASSWORD",
    "app_admin": "APP_ADMIN_DB_PASSWORD",
    "app_ingestion": "APP_INGESTION_DB_PASSWORD",
    "app_forecasting": "APP_FORECASTING_DB_PASSWORD",
}


def _escape(password: str) -> str:
    """Single-quote-safe for a SQL string literal — the original
    CREATE ROLE statements never bothered (local-dev constants with no
    special characters), but a real secret shouldn't get to assume that."""
    return password.replace("'", "''")


def upgrade() -> None:
    for role, env_var in _ROLE_ENV_VARS.items():
        password = os.environ.get(env_var)
        if not password:
            continue  # no-op for this role — see module docstring
        op.execute(f"ALTER ROLE {role} PASSWORD '{_escape(password)}'")


def downgrade() -> None:
    for role, env_var in _ROLE_ENV_VARS.items():
        if not os.environ.get(env_var):
            continue  # was a no-op going up, stays a no-op coming down
        op.execute(f"ALTER ROLE {role} PASSWORD '{_LOCAL_DEFAULTS[role]}'")
