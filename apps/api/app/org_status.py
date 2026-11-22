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

An organisation whose billing lapsed (app/plans.py) is left out of the job loops the
same way, but can still sign in, so it can pay.
"""

from __future__ import annotations

from sqlalchemy import not_, select

from app.models import Organization
from app.plans import lapsed_clause

SUSPENDED = "suspended"
SUSPENDED_DETAIL = "This organization is suspended. Please contact support."

# A member removed from their organisation on the Team page (app/routers/team.py) keeps their user row with this status, so
# what they did keeps its author; the API refuses their sessions and sign-in with REMOVED_DETAIL until an admin restores them.
ACTIVE_USER = "active"
REMOVED_USER = "removed"
REMOVED_DETAIL = "This account was removed from its organization. Ask your organization's admin to restore it."


def active_organization_ids():
    """select() of every organisation id that is neither suspended nor lapsed on billing (app/plans.py), for per-organisation job
    loops."""
    return select(Organization.id).where(Organization.status != SUSPENDED, not_(lapsed_clause()))
