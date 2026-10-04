"""Suspended organisations (Admin -> Organizations -> Suspend).

Suspending used to change a label and nothing else: the client could still sign in
and every background job kept collecting, scoring and emailing for them. Now it
switches the organisation off:

  - the API refuses its sessions (app/auth/dependencies.py) and its sign-in
    (app/routers/auth.py), with SUSPENDED_DETAIL;
  - every background job's per-organisation loop uses active_organization_ids(), so
    no AI, search or email spend happens for it, and its products leave the shared
    collector keyword pool.

Reactivating sets the status back and everything resumes at the next run; nothing
is deleted while an organisation is suspended.
"""

from __future__ import annotations

from sqlalchemy import select

from app.models import Organization

SUSPENDED = "suspended"
SUSPENDED_DETAIL = "This organization is suspended. Please contact support."


def active_organization_ids():
    """select() of every organisation id that is not suspended, for per-organisation job loops."""
    return select(Organization.id).where(Organization.status != SUSPENDED)
