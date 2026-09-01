"""§37 NFR "Audit logging" — a single write helper every admin router's
mutating endpoint calls, so the shape of an audit_logs row (and the
decision to never let a logging failure block the actual action) lives
in exactly one place.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


async def write_audit_log(
    db: AsyncSession,
    actor_user_id: uuid.UUID,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    details: dict | None = None,
) -> None:
    """Adds the row to `db`'s current transaction — does NOT commit.
    Call this before the caller's own `await db.commit()` so the audit
    row and the action it describes land in the same transaction: either
    both persist or neither does, never an action recorded as having
    happened when it didn't (or vice versa).
    """
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details_json=details,
        )
    )
