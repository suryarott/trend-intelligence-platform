"""§27.22 Admin Rules/Scoring Management — weight editor, "[Simulate on
sample trends] [Publish] [Rollback to v2.2]". scoring_rules is
platform-wide (app/models.py's module docstring), ordinary get_db().

BR-018 / the "Admin Rules" acceptance criterion (§40), verbatim: "Given a
Platform Admin publishes a new scoring_rules version, then all subsequent
scoring runs use the new version and prior opportunities retain their
original version reference (no retroactive score mutation)." Nothing in
this router ever touches an existing trend_relevance_scores row's
`scoring_rules_version` string — publish/rollback only flip which row in
`scoring_rules` has `active = true`; app/tasks/relevance.py and
app/tasks/opportunity.py look that up fresh on their next scheduled run.

Simulate is real, not decorative: it re-runs the actual Sprint 5-6
TrendStrength/ClientRelevance formulas (app/tasks/relevance.py's
_compute_trend_strength/_compute_client_relevance) against a sample of
already-scored (trend, org) pairs, using the DRAFT version's weights —
read-only, nothing written, since every input those formulas read is
already cached on the trend/signal rows (the same property that makes
score_trend_relevance's own re-runs deterministic). Scoped to
TrendStrength/ClientRelevance only, not Opportunity/Confidence — those
are additionally gated on a specific product mapping per (trend, org)
pair, not just the trend and org alone, and simulating them meaningfully
would need a sample product chosen too; [NOT YET IMPLEMENTED], documented
rather than faked with a partial number.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db, get_db
from app.models import BusinessProfile, Product, ScoringRule, Trend, TrendRelevanceScore
from app.tasks.relevance import _compute_client_relevance, _compute_trend_strength

router = APIRouter(prefix="/admin/scoring-rules", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
_SIMULATE_SAMPLE_SIZE = 5


class ScoringRuleResponse(BaseModel):
    id: uuid.UUID
    version: str
    params_json: dict
    active: bool
    published_at: str | None
    created_at: str
    created_by: uuid.UUID | None


def _to_response(r: ScoringRule) -> ScoringRuleResponse:
    return ScoringRuleResponse(
        id=r.id,
        version=r.version,
        params_json=r.params_json,
        active=r.active,
        published_at=r.published_at.isoformat() if r.published_at else None,
        created_at=r.created_at.isoformat(),
        created_by=r.created_by,
    )


@router.get("", response_model=list[ScoringRuleResponse])
async def list_scoring_rules(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[ScoringRuleResponse]:
    rules = (await db.execute(select(ScoringRule).order_by(ScoringRule.created_at.desc()))).scalars().all()
    return [_to_response(r) for r in rules]


class ScoringRuleCreateRequest(BaseModel):
    version: str
    params_json: dict


@router.post("", response_model=ScoringRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_draft_version(
    payload: ScoringRuleCreateRequest,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ScoringRuleResponse:
    """§27.22's "[+ New Version]" — created inactive (a draft), same BR-018
    immutability the active version already has: this row is never edited
    in place after creation either, only ever replaced by a newer draft or
    activated as-is."""
    if "trend_strength" not in payload.params_json or "client_relevance" not in payload.params_json:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="params_json must include 'trend_strength' and 'client_relevance' weight dicts",
        )
    existing = await db.scalar(select(ScoringRule).where(ScoringRule.version == payload.version))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Version {payload.version} already exists")

    rule = ScoringRule(
        version=payload.version,
        params_json=payload.params_json,
        active=False,
        created_by=current_user.user_id,
    )
    db.add(rule)
    await db.flush()  # assigns rule.id, needed for the audit row's entity_id below
    await write_audit_log(
        db, current_user.user_id, action="scoring_rules.create_draft", entity_type="scoring_rules", entity_id=rule.id,
        details={"version": rule.version},
    )
    await db.commit()
    return _to_response(rule)


class SimulateRow(BaseModel):
    trend_id: uuid.UUID
    trend_name: str
    organization_id: uuid.UUID
    current_trend_strength: float
    simulated_trend_strength: float
    current_client_relevance: float
    simulated_client_relevance: float


@router.post("/{version}/simulate", response_model=list[SimulateRow])
async def simulate_version(
    version: str,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> list[SimulateRow]:
    """Reads through TWO sessions on purpose: `db` (app_user) for
    scoring_rules itself (platform-wide, no RLS, nothing cross-tenant
    about it); `admin_db` (app_admin, BYPASSRLS, SELECT-only — migration
    0014) for every trend_relevance_scores/trend_product_mapping/
    business_profiles/products read below, since a "sample trends" set
    drawn from real data necessarily spans more than one org, which no
    single app_user request could ever see under ordinary RLS.
    """
    draft = await db.scalar(select(ScoringRule).where(ScoringRule.version == version))
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")

    # Most-recently-scored (trend, org) pairs — a representative "sample
    # trends" set drawn from real data, not synthetic inputs.
    sample_scores = (
        (
            await admin_db.execute(
                select(TrendRelevanceScore)
                .order_by(TrendRelevanceScore.computed_at.desc())
                .limit(_SIMULATE_SAMPLE_SIZE)
            )
        )
        .scalars()
        .all()
    )

    rows = []
    for score in sample_scores:
        trend = await admin_db.get(Trend, score.trend_id)
        if trend is None:
            continue
        profile = await admin_db.get(BusinessProfile, score.organization_id)
        org_categories = {
            p.category
            for p in (
                await admin_db.execute(
                    select(Product).where(Product.organization_id == score.organization_id, Product.status == "active")
                )
            )
            .scalars()
            .all()
            if p.category
        }

        simulated_strength = await _compute_trend_strength(
            admin_db, trend, draft.params_json["trend_strength"], draft.params_json.get("calibration")
        )
        simulated_relevance = await _compute_client_relevance(
            admin_db, trend, score.organization_id, profile, org_categories, draft.params_json["client_relevance"]
        )
        rows.append(
            SimulateRow(
                trend_id=trend.id,
                trend_name=trend.name,
                organization_id=score.organization_id,
                current_trend_strength=score.trend_strength,
                simulated_trend_strength=simulated_strength,
                current_client_relevance=score.client_relevance,
                simulated_client_relevance=simulated_relevance,
            )
        )
    return rows


@router.post("/{version}/publish", response_model=ScoringRuleResponse)
async def publish_version(
    version: str,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ScoringRuleResponse:
    """§40's "Admin Rules" acceptance criterion, satisfied structurally:
    this only ever flips `active` on scoring_rules rows — every existing
    trend_relevance_scores.scoring_rules_version string is untouched, so
    "prior opportunities retain their original version reference" holds
    by construction, not by a check added here."""
    target = await db.scalar(select(ScoringRule).where(ScoringRule.version == version))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")
    if target.active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already active")

    now = datetime.now(timezone.utc)
    await db.execute(ScoringRule.__table__.update().where(ScoringRule.active.is_(True)).values(active=False))
    target.active = True
    target.published_at = target.published_at or now
    if target.created_by is None:
        target.created_by = current_user.user_id
    await write_audit_log(
        db, current_user.user_id, action="scoring_rules.publish", entity_type="scoring_rules", entity_id=target.id,
        details={"version": target.version},
    )
    await db.commit()
    return _to_response(target)


class RollbackRequest(BaseModel):
    version: str


@router.post("/rollback", response_model=ScoringRuleResponse)
async def rollback_version(
    payload: RollbackRequest,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ScoringRuleResponse:
    """§27.22's "[Rollback to v2.2]" — reactivates a previously-published
    version. Deliberately the same code path as publish_version() (flip
    `active`, touch nothing historical) rather than a separate
    implementation, since a rollback IS a publish of an old version, not a
    conceptually different operation."""
    target = await db.scalar(select(ScoringRule).where(ScoringRule.version == payload.version))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")
    if target.published_at is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This version was never published — nothing to roll back to")
    if target.active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already active")

    await db.execute(ScoringRule.__table__.update().where(ScoringRule.active.is_(True)).values(active=False))
    target.active = True
    await write_audit_log(
        db, current_user.user_id, action="scoring_rules.rollback", entity_type="scoring_rules", entity_id=target.id,
        details={"version": target.version},
    )
    await db.commit()
    return _to_response(target)
