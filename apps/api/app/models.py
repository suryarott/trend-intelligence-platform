"""DB schema, grown sprint by sprint (§30.2 for the Sprint 0 tenant tables).

Sprint 0: organizations, roles, users, business_profiles — adapted for
async SQLAlchemy 2.0 and Clerk-issued auth (external_auth_id replaces
password_hash — Clerk owns credentials, we only store the mapping).

Sprint 1-2: products, catalog_uploads — tenant-scoped like the above.

Sprint 3-4: raw_signals, trends, trend_aliases, trend_merge_queue —
deliberately NOT tenant-scoped. Trends are detected once across the whole
signal corpus, platform-wide, then matched to each org's catalog later
(Sprint 5-6's trend_product_mapping) — they aren't any one org's data, so
none of these four carry an organization_id or an RLS policy. Every other
table in this file is tenant data (BR-009); these four are shared platform
data.
"""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import ARRAY, TIMESTAMP, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Role(Base):
    """Platform vs. client role catalog — §34 Roles and Permissions."""

    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    scope: Mapped[str] = mapped_column(String, nullable=False)  # 'platform' | 'client'


class Organization(Base):
    """Tenant root — §9 Client Onboarding step 1."""

    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    industry: Mapped[str | None] = mapped_column(String, nullable=True)
    primary_market: Mapped[str | None] = mapped_column(String, nullable=True)
    price_position: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())

    users: Mapped[list["User"]] = relationship(back_populates="organization")
    business_profile: Mapped["BusinessProfile"] = relationship(
        back_populates="organization", uselist=False
    )
    products: Mapped[list["Product"]] = relationship(back_populates="organization")


class User(Base):
    """Tenant-scoped — RLS-protected (BR-009). §30.2."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    email: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    external_auth_id: Mapped[str | None] = mapped_column(String, nullable=True)  # Clerk user id
    role_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("roles.id"), nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())

    organization: Mapped["Organization"] = relationship(back_populates="users")
    role: Mapped["Role"] = relationship()


class BusinessProfile(Base):
    """Tenant-scoped — RLS-protected (BR-009). Feeds the Client Knowledge Graph (§16)."""

    __tablename__ = "business_profiles"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), primary_key=True
    )
    audience_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 384 = BAAI/bge-small-en-v1.5's output dim (app/llm.py EmbeddingClient), not the
    # 1536 an OpenAI/Voyage-class model would produce — pgvector enforces this exactly,
    # so this must track whatever get_embedding_client() actually returns.
    audience_embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    geography: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    price_position: Mapped[str | None] = mapped_column(String, nullable=True)
    brand_constraints: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    competitors: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    organization: Mapped["Organization"] = relationship(back_populates="business_profile")


class Product(Base):
    """Catalog entry — §9/§10 Client Onboarding, feeds Product Understanding
    (§17 step 1) once `attributes` is populated by LLMClient.extract_attributes().
    Tenant-scoped — RLS-protected (BR-009).
    """

    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # LLM-assigned (§14/§17), populated by extract_attributes() — category/tags now,
    # the fuller use_case/material/occasion set is Sprint 3-4+ scope (see llm.py).
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    attributes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 'manual' | 'csv_upload' | 'shopify' — provenance, not a permission gate.
    source: Mapped[str] = mapped_column(String, nullable=False, server_default="manual")
    # Shopify product id once synced via the connector (§9) — null for manual/CSV rows.
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    organization: Mapped["Organization"] = relationship(back_populates="products")


class CatalogUpload(Base):
    """One CSV catalog-upload attempt, tracked for row-level error reporting
    ("Row 12: missing description" — Sprint 1-2 exit criteria). Tenant-scoped
    — RLS-protected (BR-009).
    """

    __tablename__ = "catalog_uploads"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String, nullable=False)
    # 'pending' | 'processing' | 'completed' | 'failed'
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    total_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # [{"row": 12, "message": "missing description"}, ...]
    errors: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class RawSignal(Base):
    """One ingested mention of a concept, from any source adapter (§12).
    Platform-wide — see module docstring. `trend_id` is null until
    detect_trends (app/tasks/detection.py) clusters it into a Trend; it
    never moves back to null once set (dedup_trends re-points it at a
    surviving trend on merge instead).
    """

    __tablename__ = "raw_signals"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    # 'seed_list_editorial' | 'seed_list_industry_newsletter' | 'google_trends' | 'reddit'
    # — see app/ingestion/seed_list.py's module docstring for why the curated
    # seed list is split into two named sources rather than one.
    source: Mapped[str] = mapped_column(String, nullable=False)
    # Source's own id for this item, where it has one — lets re-ingesting the
    # same seed list (or a future scheduled scrape) skip items already seen,
    # via the partial unique index below.
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String, nullable=True)
    is_spam: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    # 384 = BAAI/bge-small-en-v1.5 (app/llm.py) — null until the ingestion
    # pipeline's embedding step runs; detect_trends only considers rows
    # where this is set.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    # views/likes/searches/mentions — whatever the source's own volume metric
    # is (§12's signal_engagement). Null where a source has no such number
    # (e.g. a curated editorial note); dedup_trends sums this across merged
    # trends' members rather than averaging, per §13's explicit merge rule
    # ("sums engagement metrics, not averages, to avoid diluting true
    # velocity").
    engagement: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trend_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("trends.id"), nullable=True
    )
    ingested_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())

    trend: Mapped["Trend | None"] = relationship(back_populates="signals", foreign_keys=[trend_id])


class Trend(Base):
    """A detected, promoted concept (§12-14) — created once >=MIN_SOURCES
    distinct sources report >=MIN_SIGNALS signals clustering together
    (settings.trend_min_sources / trend_min_signals). Platform-wide — see
    module docstring.
    """

    __tablename__ = "trends"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    # LLM-canonicalized title (§13 step 1 — "run clubs"/"running clubs" ->
    # "Run Club Culture"), not just the raw representative signal text.
    # Falls back to the raw representative text if canonicalization fails
    # (no ANTHROPIC_API_KEY, rate limit, etc.) — see detect_trends; every
    # other phrasing that fed this trend lives in `aliases` instead of
    # being lost.
    name: Mapped[str] = mapped_column(String, nullable=False)
    # 'unvalidated' (§12: new clusters promote to status=UNVALIDATED, not
    # straight to active — there's no validation-transition trigger defined
    # yet, that's Sprint 5-6+ territory once lifecycle scoring exists) |
    # 'merged'.
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="unvalidated")
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("trends.id"), nullable=True
    )
    # §14 classification — both null until classify_trends runs. trend_type
    # is multi-select per spec ("not exclusive of Gen Z but not limited to
    # it"), same as category — neither is single-label.
    trend_type: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    category: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    # §14: "confidence_of_classification = softmax_top_score; if < 0.55,
    # route_to_admin_review_queue". Anthropic's tool-use API doesn't expose
    # token-level probabilities for structured output the way a traditional
    # softmax classifier would — self-reported confidence (the model states
    # its own confidence in the same tool call) is the pragmatic substitute;
    # see LLMClient.classify()'s docstring. classification_needs_review is
    # the review-queue flag itself; Sprint 9 gets the actual admin screen.
    classification_confidence: Mapped[float | None] = mapped_column(nullable=True)
    classification_needs_review: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    # Mean of member signals' embeddings — what dedup_trends compares between
    # trends, and what a new signal is compared against before joining one.
    centroid_embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    # Denormalized off raw_signals for cheap reads (Sprint 8's dashboard cards
    # show these directly) — recomputed by detect_trends/dedup_trends on
    # every membership change, never hand-edited.
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    signal_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Summed (not averaged) across member signals' engagement — §13's
    # explicit merge rule, so a merge can't dilute a trend's true velocity
    # by averaging a viral cluster with a quiet one.
    total_engagement: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    signals: Mapped[list["RawSignal"]] = relationship(
        back_populates="trend", foreign_keys="RawSignal.trend_id"
    )
    aliases: Mapped[list["TrendAlias"]] = relationship(back_populates="trend")


class TrendAlias(Base):
    """§13 step 2 — every non-canonical phrasing that fed a trend, distinct
    from its canonical `name`. Populated at promotion time (the raw
    representative text, if canonicalization changed it) and on merge (the
    absorbed trend's name and its own prior aliases all move here) — so
    "unioned evidence" includes the *wording* history, not just the signal
    rows.
    """

    __tablename__ = "trend_aliases"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    alias_text: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())

    trend: Mapped["Trend"] = relationship(back_populates="aliases")


class TrendMergeQueue(Base):
    """A dedup_trends candidate that didn't clear the auto-merge bar (BR-002:
    >=0.90 centroid similarity AND matching category) — either the
    similarity was borderline or the categories disagreed. Surfaced to
    Sprint 9's admin Trend Mgmt review queue; this sprint only populates it.
    """

    __tablename__ = "trend_merge_queue"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    candidate_trend_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False
    )
    similarity: Mapped[float] = mapped_column(nullable=False)
    # 'below_auto_merge_threshold' | 'category_mismatch' | 'awaiting_classification'
    reason: Mapped[str] = mapped_column(String, nullable=False)
    # 'pending' | 'approved' | 'rejected' — set by the (future) admin screen.
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
