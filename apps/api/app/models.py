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

Sprint 5-6: trend_metrics, trend_lifecycle_events — platform-wide, same
reasoning as the Sprint 3-4 trend tables (a trend's velocity/lifecycle is
a property of the trend itself, not of any one org). client_graph_versions,
trend_product_mapping, trend_relevance_scores ARE tenant-scoped — a
client's graph, a trend's fit against one org's catalog, and a relevance
score computed for one org are all that org's data, even though the trend
side of each relationship is platform-wide. trend_product_mapping's
organization_id is denormalized from product.organization_id — the source
document's own §30.2 schema for this table omits it, but RLS here needs
an organization_id column directly on the row (BR-009's established
pattern in this codebase), not a join-time check as the only protection.
scoring_rules is platform-wide (the formulas apply globally; BR-018 —
immutable once published, a new version for any change, never an inline
edit).

Sprint 7: opportunities, recommendations — tenant-scoped, same
denormalized-organization_id-for-RLS reasoning as trend_product_mapping
above (§30.2's own schema reaches opportunities.organization_id
directly, so no denormalization needed there; recommendations only has
opportunity_id in the source schema, so its organization_id here IS
denormalized, for the same RLS reason).

Sprint 8: alert_rules, alert_history — tenant-scoped. Named differently
from §30.2's own literal schema, which calls the RULES table "alerts"
and doesn't name a separate history table at all — but the API list
(§26) has both `/alerts` (rules) and `/alerts/history` (dispatched
notifications) as genuinely different resources, and a table literally
named "alerts" holding rule definitions while dispatched notifications
live somewhere unnamed reads as confusing rather than faithful. Renamed
for clarity; behavior matches §26/§27/BR-008 exactly either way.

Sprint 9: trend_sources, job_runs — platform-wide, same "shared platform
data" reasoning as the Sprint 3-4 trend tables (a source's health or a
job's run history isn't any one org's data). scheduled_reports,
generated_reports ARE tenant-scoped — a client's own report cadence and
the digests generated for them are that org's data.

Sprint 9 also introduces the first *platform-scope* users (roles
'super_admin'/'platform_admin', seeded migration 0001, §34) — every user
row still requires an organization_id (no schema change to `users`
itself), so platform-scope users belong to one reserved pseudo-org
(`organizations.status = 'platform'`, seeded migration 0013) that no
real client ever belongs to or has any products/business_profile/etc.
under. This keeps every existing RLS policy, the JWT shape, and
get_current_user() completely unchanged — a platform admin's session
just happens to carry that pseudo-org's id, which is meaningless for
RLS purposes since nothing real is ever stored under it.

Sprint 11 (docs/FORECASTING_ENGINE_PLAN.md — the new apps/forecasting-engine
service): sales_uploads, sales_history, product_demand_signals,
forecast_outcomes ARE tenant-scoped (a seller's own sales figures, and the
signals/outcomes computed against their own catalog, are that org's data).
category_demand_signals and forecast_rules are platform-wide, same
reasoning as trends/scoring_rules — a category's popularity and the
formula's weights aren't any one org's data. Ships with no forecasting
math yet: forecast_rules has no v1 row (Sprint 12 publishes one), and
product_demand_signals/category_demand_signals/forecast_outcomes stay
empty until Sprint 12/13's jobs start writing to them.

That still leaves genuinely cross-tenant reads platform admins need
(e.g. every org's product count for Admin Client Management) unreachable
under the ordinary `app_user` role's RLS — no per-request `app.current_org`
value could ever be "every org" at once. Migration 0013 adds a second,
narrowly-scoped Postgres role for exactly this, `app_admin`
(NOSUPERUSER, BYPASSRLS, SELECT-only on the handful of tables admin
screens actually need cross-org reads on) — extending the "two roles, on
purpose" pattern from migration 0001 to three, not weakening it: `app_user`
still can't bypass RLS, `app_admin` can only SELECT (never INSERT/UPDATE/
DELETE) and is reachable only from the small number of routes gated by
require_role("super_admin", "platform_admin") BEFORE that connection is
ever touched — see app/db.py::get_admin_db() and app/auth/dependencies.py.
"""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import ARRAY, TIMESTAMP, BigInteger, Boolean, Date, Float, ForeignKey, Integer, Numeric, SmallInteger, String, Text, UniqueConstraint, func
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
    industry: Mapped[str | None] = mapped_column(String, nullable=True)  # the first of `industries`
    industries: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default="{}")
    primary_market: Mapped[str | None] = mapped_column(String, nullable=True)
    price_position: Mapped[str | None] = mapped_column(String, nullable=True)
    website_domain: Mapped[str | None] = mapped_column(String(253), nullable=True)  # migration 0115: the Google rank tracker's own site
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    # The market competitor prices are read in (migration 0052); prices are never converted between currencies.
    country: Mapped[str] = mapped_column(String, nullable=False, server_default="US")
    currency: Mapped[str] = mapped_column(String, nullable=False, server_default="USD")
    # Billing (migration 0101): the plan's limits are in app/plans.py, the state machine in app/billing.py.
    plan: Mapped[str] = mapped_column(String, nullable=False, server_default="pilot")
    billing_status: Mapped[str] = mapped_column(String, nullable=False, server_default="none")  # none | active | past_due | canceled
    billing_provider: Mapped[str | None] = mapped_column(String, nullable=True)  # stripe | razorpay
    billing_customer_id: Mapped[str | None] = mapped_column(String, nullable=True)
    billing_subscription_id: Mapped[str | None] = mapped_column(String, nullable=True)
    trial_ends_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)  # a pilot's end; None = no end
    current_period_end: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    billing_event_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)  # newest provider event applied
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
    # Which organization emails this user gets, chosen by themselves (migration 0111): alert emails, the weekly report.
    email_alerts: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    email_reports: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")

    organization: Mapped["Organization"] = relationship(back_populates="users")
    role: Mapped["Role"] = relationship()


class OrganizationInvite(Base):
    """Migration 0083 — an invite into a client's organisation (app/routers/team.py). Tenant-scoped (RLS), plus readable by the
    sign-up that presents the invite's token (app.invite_token_hash). Only the token's SHA-256 is stored."""

    __tablename__ = "organization_invites"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)  # client_admin | client_manager | viewer
    token_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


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
    # LLM-assigned (§14/§17), populated by extract_attributes(): category
    # (this column) + freeform display tags (below) + the structured §17
    # step 1 set — use_case[]/material[]/occasion[]/target_activity[]/
    # style_tags[] — in `attributes`. attributes["use_case"] is what
    # trend_product_mapping's attribute_overlap (§17 step 2) reads.
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    attributes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # §17 step 2's semantic_sim input — embedded lazily by
    # app/tasks/mapping.py on first need (not at create/update time), so
    # this stays null until a product is actually considered for mapping.
    description_embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    # 'manual' | 'csv_upload' | 'shopify' — provenance, not a permission gate.
    source: Mapped[str] = mapped_column(String, nullable=False, server_default="manual")
    # Shopify product id once synced via the connector (§9) — null for manual/CSV rows.
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # §10's "SKU / external ID" field — added migration 0024, alongside
    # sales_history, specifically so a sales-upload row can be matched to a
    # catalog product (app/tasks/sales.py). Optional, same as §10 specifies:
    # a sales row whose sku matches no product yet is kept with
    # product_id=NULL rather than dropped (SalesHistory's own docstring).
    sku: Mapped[str | None] = mapped_column(String, nullable=True)
    # Migration 0039 — optional picture for the catalog cards (http/https
    # only, validated in app/routers/products.py).
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)  # migration 0046, USD
    # Migration 0105: when the product went (or goes) on sale, given by the client; the launch forecast lines similar
    # products up by weeks since this date. A sales file cannot say it (app/lookalikes.py).
    launch_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Migration 0108: Flipkart's id for the client's own Flipkart listing (FSN), given by the client; app/flipkart.py finds the listing
    # in the Flipkart search results by it (India rank tracker, listing gaps, velocity).
    flipkart_fsn: Mapped[str | None] = mapped_column(String(16), nullable=True)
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
    # 'seed_list_editorial' | 'seed_list_industry_newsletter' | 'google_trends' |
    # 'reddit' | 'web_scraping' — the last three are produced by the separate
    # ingestion-engine service and arrive via staged_raw_signals (migration
    # 0017), not fetched directly by this app; see app/ingestion/sources.py.
    # See app/ingestion/seed_list.py's module docstring for why the curated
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
    # §18's commercial_intent input — read by rules (app/intent_rules.py,
    # a model call until 2026-11-20) and kept here; app/tasks/relevance.py
    # computes commercial_intent as the share of a trend's newest signals
    # where this is true. Null until first scored, not the same as False.
    has_purchase_intent: Mapped[bool | None] = mapped_column(nullable=True)
    # §20's saturation_penalty input — "[ASSUMPTION] proxy: source density
    # of 'brand launch' language in signals". Same lazy/cached/per-signal
    # pattern as has_purchase_intent above, read by rules (app/intent_rules.py)
    # in app/tasks/opportunity.py.
    mentions_brand_launch: Mapped[bool | None] = mapped_column(nullable=True)
    trend_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("trends.id"), nullable=True
    )
    ingested_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())

    # Migration 0037 — evidence and provenance, all nullable (seed_list and
    # the keyword sources have no URL/publish time; older rows predate it).
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the platform says the item was posted — NOT when we saw it.
    # Lifecycle buckets by this when present, so an old post picked up
    # today doesn't count as a new mention today.
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    query: Mapped[str | None] = mapped_column(Text, nullable=True)  # the search term/hashtag/page that found it
    metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # separate likes/comments/shares/views/...
    collector: Mapped[str | None] = mapped_column(String, nullable=True)  # e.g. the Apify Actor id
    collector_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    query_set_version: Mapped[str | None] = mapped_column(String, nullable=True)
    # When the collector saw the item (the staged row's scraped_at).
    observed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)

    trend: Mapped["Trend | None"] = relationship(back_populates="signals", foreign_keys=[trend_id])


class StagedRawSignal(Base):
    """Pre-pipeline output of the separate `ingestion-engine` service
    (migration 0017) — written through the app_ingestion role (INSERT/
    SELECT only, nothing else in the schema), read here through app_user
    (SELECT/UPDATE only). app/tasks/staged_ingestion.py picks up rows
    where `processed_at IS NULL`, hands them to the same
    app/ingestion/common.py::ingest_raw_signals() every other source
    already goes through, then stamps `processed_at` — soft-consumed, not
    deleted, same as job_runs/audit_logs. Platform-wide, no organization_id,
    same reasoning as raw_signals itself (module docstring).
    """

    __tablename__ = "staged_raw_signals"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    source: Mapped[str] = mapped_column(String, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    engagement: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scraped_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # Migration 0037 — evidence and provenance, all nullable (seed_list and
    # the keyword sources have no URL/publish time; older rows predate it).
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the platform says the item was posted — NOT when we saw it.
    # Lifecycle buckets by this when present, so an old post picked up
    # today doesn't count as a new mention today.
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    query: Mapped[str | None] = mapped_column(Text, nullable=True)  # the search term/hashtag/page that found it
    metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # separate likes/comments/shares/views/...
    collector: Mapped[str | None] = mapped_column(String, nullable=True)  # e.g. the Apify Actor id
    collector_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    query_set_version: Mapped[str | None] = mapped_column(String, nullable=True)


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
    # 'unvalidated' (§12: new clusters promote here, not straight to
    # active/validated) -> 'validated' (§24 worked example, Step 3 — set
    # by dedup_trends once a trend clears a dedup pass without being
    # merged away; Sprint 7 addition, closing a Sprint 3-4 gap) | 'merged'.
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
    # §15 — EMERGING | ACCELERATING | PEAK | DECLINING | DORMANT. Null until
    # compute_lifecycle (app/tasks/lifecycle.py) has enough history to say
    # anything; denormalized here (like source_count/signal_count) for cheap
    # reads, with the actual stage-change history in trend_lifecycle_events.
    lifecycle_stage: Mapped[str | None] = mapped_column(String, nullable=True)
    # §15 edge case: a trend re-emerging annually (e.g. holiday gifting)
    # shouldn't re-trigger a false "new EMERGING" — set after 2+ observed
    # cycles. [NOT YET IMPLEMENTED] — compute_lifecycle doesn't have
    # multi-year history to detect this from yet; the column exists now so
    # wiring the detection later doesn't need another migration, but nothing
    # sets this to true yet. Documented here rather than silently absent.
    is_seasonal: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # §17 step 1's extraction (LLMClient.extract_attributes()), run against
    # this trend's own name/evidence — same shape as Product.attributes.
    # trend.inferred_use_cases (the attribute_overlap input) reads
    # attributes["use_case"] from here; material/occasion/etc. don't apply
    # to a trend and are simply ignored if the model returns them anyway.
    attributes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # §19 inputs, all lazily populated by app/tasks/relevance.py on first
    # need (same pattern as `attributes` above) — audience_embedding backs
    # audience_overlap, geography backs geography_fit, price_band backs
    # price_position_fit. Real infrastructure, not proxies: LLMClient.
    # infer_audience_description() + embed_document() for the first,
    # classify() against GEOGRAPHY_TAXONOMY/PRICE_BAND_TAXONOMY for the
    # other two (see app/llm.py).
    audience_embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    geography: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    price_band: Mapped[str | None] = mapped_column(String, nullable=True)
    # Migration 0029 — the fourth §19 LLM-derived input this docstring
    # already claimed was cached (see LLMClient.score_novelty()) but
    # never actually had a column to cache into; _novelty_input() called
    # the LLM fresh on every single run until this was added.
    novelty_score: Mapped[float | None] = mapped_column(Float, nullable=True)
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


class TrendMetric(Base):
    """§15's input time series — one row per (trend, day). compute_lifecycle
    reads t, t-7, t-14 rows to derive velocity/acceleration; nothing else
    writes to this table. Platform-wide, like every other trend table.
    """

    __tablename__ = "trend_metrics"
    __table_args__ = (UniqueConstraint("trend_id", "period_date", name="uq_trend_metrics_trend_period"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    period_date: Mapped[date] = mapped_column(Date, nullable=False)
    signal_volume: Mapped[int] = mapped_column(Integer, nullable=False)
    velocity: Mapped[float | None] = mapped_column(nullable=True)
    acceleration: Mapped[float | None] = mapped_column(nullable=True)
    source_breadth: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class TrendLifecycleEvent(Base):
    """§15 stage-change history — one row per transition, not one per day.
    Trend.lifecycle_stage (denormalized) always mirrors the most recent row
    here for a given trend; this table is what the DORMANT rule's "21
    consecutive days DECLINING" check and any future stage-timeline UI read.
    """

    __tablename__ = "trend_lifecycle_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    stage: Mapped[str] = mapped_column(String, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ClientGraphVersion(Base):
    """§16 — a versioned snapshot of one org's ClientGraph, rebuilt whenever
    catalog or business-profile changes (build_client_graph). Stored as a
    JSONB snapshot rather than a relational node/edge model: the spec's own
    construction pseudocode describes ClientGraph as one nested structure
    (categories -> products -> attributes), not a graph that needs
    traversal queries — a snapshot is the faithful, non-overengineered
    reading of "versioned so relevance scores can be traced to the graph
    state that produced them."

    Tenant-scoped — RLS-protected (BR-009): a client's own graph is
    unambiguously that org's data.
    """

    __tablename__ = "client_graph_versions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    audience_embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    geography: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    price_position: Mapped[str | None] = mapped_column(String, nullable=True)
    brand_constraints: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    # [{"category": "apparel", "products": [{"product_id": ..., "name": ...,
    #   "attributes": {...}}, ...]}, ...] — the constructed graph itself.
    categories_snapshot: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    # Only one version per org is "current" — scoring jobs read this one;
    # older versions stay for the auditability §16 asks for, never deleted.
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class TrendProductMapping(Base):
    """§17 step 2 — one row per (trend, product) pair whose match score
    clears BR-005's >=0.45 threshold; pairs below that never get a row at
    all (not stored-and-hidden, genuinely absent). organization_id is
    denormalized from product.organization_id — see this module's
    docstring on why, given the source schema (§30.2) omits it.

    Tenant-scoped — RLS-protected (BR-009), via the denormalized org id.
    """

    __tablename__ = "trend_product_mapping"
    __table_args__ = (UniqueConstraint("trend_id", "product_id", name="uq_trend_product_mapping"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    match_score: Mapped[float] = mapped_column(nullable=False)
    semantic_sim: Mapped[float] = mapped_column(nullable=False)
    attribute_overlap: Mapped[float] = mapped_column(nullable=False)
    category_match: Mapped[float] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ScoringRule(Base):
    """§18/§19's formula weights, versioned (BR-018): a published version is
    immutable once active — any change to weights creates a NEW version
    row rather than editing this one, preserving full audit trail and
    letting a past score be reproduced exactly from the version tag it was
    computed under. Platform-wide (the formulas apply globally, not per
    org), like the Sprint 3-4 trend tables.
    """

    __tablename__ = "scoring_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    version: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    # {"trend_strength": {"velocity": 0.30, "persistence": 0.20, ...},
    #  "client_relevance": {"product_semantic_fit": 0.35, ...}} — §18/§19's
    # exact weights, not hardcoded in app/tasks/relevance.py.
    params_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    # §30.2's own column, added migration 0013 — nullable since v1/v2
    # (Sprint 5-6/7) predate the Admin Rules/Scoring Management screen
    # that's the first thing to ever populate it (§27.22's "+ New Version").
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)


class TrendRelevanceScore(Base):
    """§18/§19 output — TrendStrength and ClientRelevance for one
    (trend, org) pair, tagged with the scoring_rules version that produced
    it (exit criteria: "fixed inputs reproduce identical scores, tagged
    with the scoring_rules_version used"). Append-only history, not an
    upsert-in-place row: computed_at is part of the uniqueness key, so
    re-scoring a pair adds a new row rather than overwriting the last one
    — callers wanting the "current" score order by computed_at DESC and
    take the first row.

    opportunity/confidence columns exist now (matching §30.2's table shape)
    but stay null until Sprint 7 wires §20/§21 — adding them later would
    mean an ALTER TABLE touching every existing row's meaning; better to
    have the honest final shape now with two columns nothing writes to yet.

    Tenant-scoped — RLS-protected (BR-009): a relevance score computed for
    one org is that org's data, even though the trend side is platform-wide.
    """

    __tablename__ = "trend_relevance_scores"
    __table_args__ = (
        UniqueConstraint(
            "trend_id", "organization_id", "computed_at", name="uq_trend_relevance_scores_trend_org_time"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    trend_strength: Mapped[float] = mapped_column(nullable=False)
    client_relevance: Mapped[float] = mapped_column(nullable=False)
    # Populated by app/tasks/opportunity.py (§20/§21), which UPDATEs this
    # same row in place rather than inserting a new one — Sprint 7 is
    # completing the same scoring cycle Sprint 5-6 started, not a separate
    # event, so computed_at (part of the uniqueness key) shouldn't drift
    # into a second row for what's conceptually one scoring pass.
    opportunity: Mapped[float | None] = mapped_column(nullable=True)  # §20
    confidence: Mapped[float | None] = mapped_column(nullable=True)  # §21
    lifecycle_stage: Mapped[str | None] = mapped_column(String, nullable=True)
    scoring_rules_version: Mapped[str] = mapped_column(String, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class Opportunity(Base):
    """§20/§22 — one row per (trend, org) pair that cleared BR-006's gate:
    at least one active trend_product_mapping. Pairs with zero mapping
    never get a row at all here (not stored-and-hidden) — "no mapping ->
    no opportunity, effectively IGNORE without cluttering the pipeline."
    A pair WITH a mapping still gets a row even when the computed action
    is IGNORE/MONITOR — those are real, visible (if de-emphasized, BR-017)
    recommendations, not silently dropped.

    Tenant-scoped — RLS-protected (BR-009); organization_id here matches
    §30.2's own schema directly (no denormalization needed, unlike
    trend_product_mapping/recommendations — see module docstring).
    """

    __tablename__ = "opportunities"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    trend_relevance_score_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("trend_relevance_scores.id"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    # ACT_NOW | MARKET | TEST | MONITOR | IGNORE — §22's decision table,
    # applied literally (see the Pilates worked example in §24: a naive
    # "PEAK always -> MARKET" reading is wrong below Opportunity 55; the
    # BRE, not narrative intuition, is authoritative).
    action: Mapped[str] = mapped_column(String, nullable=False)
    # 'active' | 'acted' | 'dismissed' — set via POST /opportunities/{id}/act
    # or /dismiss (Sprint 8's Trend/Opportunity Detail action buttons, §27.10-11).
    # BR-008 reads this directly: an alert never fires for an opportunity
    # the client has already dismissed, checked in app/tasks/alerts.py.
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class Recommendation(Base):
    """§22's mandatory explanation object, one per Opportunity — "no
    unexplained score is ever shown alone in the UI." explanation_json
    holds the full {why_matched, evidence_links, affected_products,
    lifecycle, confidence, risks, suggested_next_step} shape from §22;
    evidence_refs/risks are ALSO top-level columns (matching §30.2's
    literal schema) so they're queryable/indexable without unpacking the
    JSONB, even though their content overlaps with explanation_json's.

    why_matched/risks/suggested_next_step are LLM-generated
    (LLMClient.generate_explanation(), app/llm.py) but evidence-
    constrained — never asserting a fact the evidence dict didn't already
    contain (§25.4 guardrail). Everything else in explanation_json
    (evidence_links, affected_products, lifecycle, confidence) is
    structured data the code already computed, not model output.
    """

    __tablename__ = "recommendations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    explanation_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    evidence_refs: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=True)
    risks: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class OpportunityFeedback(Base):
    """§34's own named "Submit feedback/outcomes" permission row — listed
    in the source spec's Roles/Permissions matrix from Sprint 1, never
    built until now (README's own §40 acceptance-criteria sweep called
    "Feedback Loop" **Not built** for the same reason
    app/tasks/opportunity.py::_compute_confidence's historical_accuracy
    input stayed hardcoded at the spec's 0.5 cold-start default: no
    outcomes table existed to compute it from). This IS that table.

    One row per Opportunity — an org-wide judgment (upserted on
    resubmission, not accumulated), same shared-state model as
    Opportunity.status itself, not a per-user opinion log.

    Deliberately NOT the same thing as Opportunity.status ('acted' /
    'dismissed', set via POST .../act|dismiss): that field records
    whether the client CHOSE to act on a recommendation (a behavioral
    signal, captured the moment they see it); this one records whether
    the recommendation TURNED OUT to be right (an outcome judgment,
    necessarily given after the fact) — the two can disagree entirely (a
    client can act on something that later proves wrong, or dismiss
    something that later proves right). docs/PILOT_RUNBOOK.md's own pilot-
    metrics table already flagged status='acted' as a stand-in proxy for
    accuracy specifically because this table didn't exist yet — it's a
    proxy no longer needed for that purpose once this ships, though the
    two remain independently meaningful (adoption vs. accuracy).

    Tenant-scoped — RLS-protected (BR-009), same denormalized
    organization_id pattern as Opportunity/Recommendation.
    """

    __tablename__ = "opportunity_feedback"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id"), nullable=False, unique=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    # 'accurate' | 'inaccurate' — deliberately binary, not a 1-5 scale:
    # §41's "What Must Be Validated" item 2 asks only "do the scoring
    # weights correlate with client-judged relevance," which a binary
    # judgment answers as directly as a finer scale would, without
    # inventing a granularity the spec never asked for.
    rating: Mapped[str] = mapped_column(String, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), onupdate=func.now())


class AlertRule(Base):
    """§26/§27.13 Alerts screen, §30.2's `alerts` table (renamed here —
    see module docstring). One client-defined threshold or condition;
    app/tasks/alerts.py's evaluate_alerts checks every active rule
    against every org's current opportunities each run.

    rule_json shapes (kept minimal — two condition types, matching
    §27.13's own two example rules):
      {"metric": "opportunity", "operator": ">", "threshold": 80}
      {"metric": "action", "equals": "ACT_NOW"}

    Tenant-scoped — RLS-protected (BR-009).
    """

    __tablename__ = "alert_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    rule_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # 'email' | 'webhook'. Email has no real SMTP integration wired yet
    # (no credential/validation gate exists for it, same category of gap
    # as Shopify/Google Trends — see app/tasks/alerts.py); webhook
    # delivers for real via a plain HTTP POST to webhook_url when set.
    channel: Mapped[str] = mapped_column(String, nullable=False)
    webhook_url: Mapped[str | None] = mapped_column(String, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AlertHistory(Base):
    """One row per notification the exit criteria's "appears in Alert
    history" refers to — written the moment evaluate_alerts decides a
    rule's threshold is crossed, regardless of whether the channel
    delivery itself (email, unwired; webhook, real but best-effort)
    actually succeeded. `status` records that outcome separately so
    "was this recorded" and "was this delivered" are never conflated.

    Tenant-scoped — RLS-protected (BR-009).
    """

    __tablename__ = "alert_history"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    alert_rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("alert_rules.id"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id"), nullable=False
    )
    message: Mapped[str] = mapped_column(String, nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    # 'sent' | 'failed' — see class docstring; both still mean "appears in
    # Alert history" for the exit criteria's purposes.
    status: Mapped[str] = mapped_column(String, nullable=False)
    dispatched_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class BillingEvent(Base):
    """Migration 0101 — a payment-provider event already applied (app/billing.py), so a redelivery is ignored. Platform-wide."""

    __tablename__ = "billing_events"

    provider: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    received_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class TrendSource(Base):
    """§30.2's `trend_sources` table + §32's `source_health_check` job
    target (every 10 min: ping, update status/error_rate, auto-disable
    after N consecutive failures). Platform-wide — a source's health
    isn't any one org's concern (see module docstring).

    `enabled` is the admin on/off switch (§27.21's [Disable]/[Retry]),
    real for all nine sources now (app/routers/admin_sources.py's
    _TOGGLEABLE). For the two seed-list feeds it directly gates
    ingestion (app/ingestion/seed_list.py). For google_trends/web_scraping/
    dataforseo_keywords/apify_* — which run in the
    separate ingestion-engine service (migrations 0017, 0019, 0020, 0021)
    gates both sides: the engine reads it before collecting (migration
    0037's SELECT grant; apps/ingestion-engine/app/db.py::enabled_in_admin),
    so a disabled source is neither fetched nor — for Apify — billed; and
    app/tasks/staged_ingestion.py checks it before picking up staged rows
    into raw_signals, so anything already staged stays paused. `legal_basis` is shown in the UI
    explaining each source's own ToS/licensing situation.
    """

    __tablename__ = "trend_sources"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    category: Mapped[str] = mapped_column(String, nullable=False)  # 'curated' | 'search' | 'social' | 'marketplace'
    # 'UP' | 'DEGRADED' | 'DOWN' | 'DISABLED' | 'STUB' — 'STUB' (not 'UP')
    # for a source that's real code but feature-flagged off, so the admin
    # screen never reports a connector as healthy when it isn't actually
    # running — see source_health_check's honesty note in app/tasks/sources.py.
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="STUB")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    last_success_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    error_rate: Mapped[float | None] = mapped_column(nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # §32's own column — why this source is gated the way it is (ToS,
    # licensing, or "no restriction, live"), shown directly in the admin UI
    # rather than only living in a code comment.
    legal_basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class JobRun(Base):
    """Backs §27.23 Admin Monitoring — one row per Celery task invocation,
    written by app/jobs.py::track_job(), wrapped around every scheduled
    task's entrypoint. Platform-wide (a job run isn't any one org's data).
    """

    __tablename__ = "job_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    job_name: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # 'running' | 'ok' | 'failed'
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="running")
    duration_seconds: Mapped[float | None] = mapped_column(nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Whatever dict the task itself returned (every task in this codebase
    # already returns a small summary dict) — free debugging value, not
    # required by any screen, so it's fine that older rows (before this
    # column existed) simply have it null.
    result_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class ScheduledReport(Base):
    """§27.14 Reports — "Weekly Digest - Mondays 8am - [Edit][Pause]".
    Only 'weekly' cadence is meaningfully acted on by send_scheduled_reports
    this sprint (the column allows for more later without another
    migration). Tenant-scoped — RLS-protected (BR-009).
    """

    __tablename__ = "scheduled_reports"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    cadence: Mapped[str] = mapped_column(String, nullable=False, server_default="weekly")
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # 0=Monday
    hour: Mapped[int] = mapped_column(Integer, nullable=False, server_default="8")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    last_sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class GeneratedReport(Base):
    """§27.14's "Past reports: [Aug 18 Report.pdf] [Aug 11...]" — one row
    per digest actually rendered, kept even after the schedule that
    produced it changes or is paused. `format` is honestly 'html', not
    'pdf': no PDF-rendering library is wired (same "no fake output"
    pattern as every other stubbed integration in this codebase) —
    [NOT YET IMPLEMENTED] a real PDF export. Tenant-scoped — RLS-protected
    (BR-009).
    """

    __tablename__ = "generated_reports"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    scheduled_report_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scheduled_reports.id"), nullable=True
    )
    period_start: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    format: Mapped[str] = mapped_column(String, nullable=False, server_default="html")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 'sent' | 'failed' — email delivery, same honest-stub pattern as
    # app/tasks/alerts.py's email channel (no SMTP integration wired yet).
    email_status: Mapped[str] = mapped_column(String, nullable=False)
    # Migration 0102 — per destination: [{"kind", "hint", "status": "sent" | "failed", "error"}]; NULL when there was none.
    channel_status: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class DigestDestination(Base):
    """Migration 0102 — a Slack incoming webhook or a WhatsApp number the weekly brief also goes to (app/tasks/reports.py).
    The target is encrypted (app/crypto.py); `target_hint` is its masked form for the Reports page. Tenant-scoped (RLS)."""

    __tablename__ = "digest_destinations"
    __table_args__ = (UniqueConstraint("organization_id", "kind", "target_fingerprint", name="uq_digest_destinations_target"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # 'slack' | 'whatsapp'
    target_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    target_hint: Mapped[str] = mapped_column(String(80), nullable=False)
    target_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    # WhatsApp only (migration 0112): the user whose own number it is, and when they agreed to get the brief there.
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    opted_in_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class ProductInventory(Base):
    """Addendum §42.1/§42.5 — one row per product, only for products a
    client has chosen to give stock/sell-through data (current_stock and
    avg_weekly_sell_through stay nullable: their absence is the §42.6
    "purchase panel hidden, existing Opportunity/action unaffected"
    graceful-degradation case, not an error). product_id doubles as the
    PK (1:1 with products, no separate id) — organization_id is
    denormalized from product.organization_id, same RLS reasoning as
    trend_product_mapping (module docstring).

    Tenant-scoped — RLS-protected (BR-009), via the denormalized org id.
    """

    __tablename__ = "product_inventory"

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), primary_key=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    current_stock: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_weekly_sell_through: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    safety_stock_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="14")
    moq: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    supplier: Mapped[str | None] = mapped_column(String, nullable=True)  # migration 0082: free text, the Buy List groups by it
    # Migration 0088: what one unit costs the client to buy, in organizations.currency (not the selling price, products.price).
    unit_cost: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    # Migration 0085: when current_stock was counted and where it came from ('csv' | 'manual' | 'shopify'; NULL = from before
    # 0085, unknown). Written only through app/stock.py::record_stock, which also keeps the count in inventory_snapshots.
    stock_as_of: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    stock_source: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PurchaseRecommendation(Base):
    """Addendum §42.2/§42.5 — one row per (product, trend) pair whose
    trend_product_mapping cleared BR-005's threshold, computed by
    app/tasks/purchase_recommendation.py; plus one routine row per
    product with no active mapping at all (trend_id NULL — §42's "routine
    baseline reorder logic only, with no trend attribution"). Upserted by
    (product_id, trend_id), same natural-key idiom as
    trend_product_mapping.

    Tenant-scoped — RLS-protected (BR-009), via the denormalized org id
    (this table isn't in the source document's own §30.2 schema at all —
    it's this addendum's own design, so there's no "source schema omits
    it" caveat to note, just the same established pattern applied fresh).
    """

    __tablename__ = "purchase_recommendations"
    __table_args__ = (
        UniqueConstraint("product_id", "trend_id", name="uq_purchase_recommendations_product_trend"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    trend_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    demand_uplift_multiplier: Mapped[float] = mapped_column(Numeric, nullable=False)
    projected_demand_units: Mapped[int] = mapped_column(Integer, nullable=False)
    safety_stock_units: Mapped[int] = mapped_column(Integer, nullable=False)
    recommended_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    # CRITICAL | WARNING | OK — §42.2 step 4, computed independently of
    # recommended_qty (BR-021: "a client can see urgency and amount as two
    # distinct facts").
    risk_level: Mapped[str] = mapped_column(String, nullable=False)
    # BR-019: only true when demand_uplift_multiplier >= the version's
    # trend_driven_threshold; false rows are still shown, just without
    # "trend-driven" framing (a routine reorder, per §42.3's Pilates
    # example: "MONITOR shouldn't manufacture purchasing urgency that the
    # score doesn't support").
    trend_driven: Mapped[bool] = mapped_column(Boolean, nullable=False)
    scoring_rules_version: Mapped[str] = mapped_column(String, nullable=False)
    # Migration 0056: where the weekly sales rate came from — 'typed' (entered by the client) or 'sales'
    # (computed from their orders, app/demand_forecast.py) — and the rate used.
    rate_source: Mapped[str] = mapped_column(String, nullable=False, server_default="typed")
    weekly_rate: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    # Migration 0086: units already on the way (open purchase orders, app/purchase_orders.py) the quantity was worked out with.
    on_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AuditLog(Base):
    """§30.2 / §37 NFR "Audit logging": "All write operations to client
    data and all admin actions logged immutably." Written via
    app/audit.py::write_audit_log() — every admin router's mutating
    endpoint calls it (suspend/reactivate an org, merge/keep-separate a
    trend, publish/rollback scoring rules, enable/disable/retry a source,
    retry a job). `organization_id` is nullable because not every admin
    action is scoped to one org (e.g. publishing a scoring_rules version
    is platform-wide).

    Immutable by construction, not just convention: migration 0015 grants
    `app_user` only SELECT/INSERT on this table — no UPDATE, no DELETE.
    No RLS — read only via the admin-only GET /admin/audit-logs, not
    exposed to any client-facing screen (see that migration's docstring).
    """

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    details_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class SalesUpload(Base):
    """One CSV sales-history upload attempt — same row-level error-reporting
    shape as CatalogUpload (Sprint 1-2), applied to the new
    apps/forecasting-engine service's data instead of the catalog.
    Tenant-scoped — RLS-protected (BR-009).
    """

    __tablename__ = "sales_uploads"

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
    errors: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class SalesHistory(Base):
    """One (product, day, channel) sales-history row — the input the
    forecasting engine needs but which nothing in this codebase collected
    before Sprint 11 (see docs/FORECASTING_ENGINE_PLAN.md §1.1's gap
    analysis: no sales/order/inventory-history table existed at all).

    product_id stays nullable: `sku` is what the seller's CSV actually
    names, resolved against products.sku/name at parse time
    (app/tasks/sales.py) — a row for a SKU not yet in the catalog is kept,
    not dropped, same graceful-degradation instinct as BR-014's "flag,
    don't silently drop." `source` distinguishes 'csv_upload' from the
    Sprint 13 Shopify connector, same provenance idiom as Product.source.

    Tenant-scoped — RLS-protected (BR-009). Written only by app_user (this
    router's upload endpoint, later the Shopify connector) — app_forecasting
    (migration 0024) has SELECT only here, never INSERT: the forecasting
    engine reads sales data, it never originates it.
    """

    __tablename__ = "sales_history"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)  # 0081
    sku: Mapped[str | None] = mapped_column(String, nullable=True)
    sale_date: Mapped[date] = mapped_column(Date, nullable=False)
    units_sold: Mapped[int] = mapped_column(Integer, nullable=False)
    revenue: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    discount: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    sales_channel: Mapped[str | None] = mapped_column(String, nullable=True)
    # Migration 0056 — what the forecast needs to read demand cleanly: units sent back are not demand, and a
    # promotion day is not the product's normal rate.
    returned_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    promo: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False, server_default="csv_upload")
    upload_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("sales_uploads.id"), nullable=True)
    # Migration 0027 — the Shopify sync's own dedup key (a line item id),
    # unique together with `source` only where set (partial index); the
    # CSV-upload path never populates this and is unaffected.
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ProductDemandSignal(Base):
    """docs/FORECASTING_ENGINE_PLAN.md §3.2's Phase-1 DemandSignal — one row
    per (product, trend) pair, same upsert-friendly natural key as
    PurchaseRecommendation. trend_id NULL covers the §2 cold-start fallback
    (category-level or neutral-prior) rows; `signal_level` records which
    tier actually produced the row so the UI labels it honestly rather than
    presenting a category-level estimate as product-specific.
    *_contribution columns are the evidence breakdown (BR-017: never a bare
    number). Written by apps/forecasting-engine (Sprint 12); empty until
    then — this migration creates the shape only.

    Tenant-scoped — RLS-protected (BR-009), same denormalized-org-id
    reasoning as TrendProductMapping/PurchaseRecommendation.
    """

    __tablename__ = "product_demand_signals"
    __table_args__ = (
        UniqueConstraint("product_id", "trend_id", name="uq_product_demand_signals_product_trend"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    trend_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    demand_signal: Mapped[float] = mapped_column(Numeric, nullable=False)
    # 'product' | 'category' | 'neutral_prior' — the §2 cold-start fallback chain.
    signal_level: Mapped[str] = mapped_column(String, nullable=False)
    opportunity_contribution: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    search_volume_contribution: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    category_contribution: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    lifecycle_contribution: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    forecast_rules_version: Mapped[str] = mapped_column(String, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class CategoryDemandSignal(Base):
    """docs/FORECASTING_ENGINE_PLAN.md §3.3 — the weekly category-popularity
    rollup (trend velocity + DataForSEO search-volume deltas per category),
    and the §2 cold-start fallback level 2 target. Platform-wide, same
    reasoning as Trend/TrendMetric — a category's popularity isn't any one
    org's data. Written by apps/forecasting-engine (Sprint 12); empty until
    then.
    """

    __tablename__ = "category_demand_signals"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    category: Mapped[str] = mapped_column(String, nullable=False)
    popularity_score: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    trend_velocity_contribution: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    search_volume_contribution: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ForecastRule(Base):
    """docs/FORECASTING_ENGINE_PLAN.md §3.2/§5 — the forecasting engine's own
    versioned weights table, following BR-018 exactly like ScoringRule: a
    published version is immutable once active, any change publishes a new
    version rather than editing this one. Platform-wide, same reasoning as
    ScoringRule. No row exists until Sprint 12 publishes v1 — this
    migration creates the table only.
    """

    __tablename__ = "forecast_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    version: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    params_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)


class ForecastOutcome(Base):
    """docs/FORECASTING_ENGINE_PLAN.md §3.2 Phase 2 / §5 Sprint 13 — logs
    (predicted signal, actual demand) pairs once an org has enough sales
    history to compare against. This is the first real implementation of
    the source spec's outcomes/BR-010 feedback-learning pattern in this
    codebase (that table was never built — see README's Known Gaps); it
    exists here for forecasting specifically, not as a copy of a prior
    table. Empty until Sprint 13's data-sufficiency tracking starts writing
    to it — this migration creates the shape only.

    Tenant-scoped — RLS-protected (BR-009): an org's own predicted-vs-actual
    history is that org's data.
    """

    __tablename__ = "forecast_outcomes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    product_demand_signal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("product_demand_signals.id"), nullable=True
    )
    predicted_signal: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    actual_units_sold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    forecast_rules_version: Mapped[str | None] = mapped_column(String, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    # Migration 0036 — the immutable weekly prediction this outcome scores.
    demand_signal_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("demand_signal_snapshots.id"), nullable=True, unique=True
    )


class DemandSignalSnapshot(Base):
    """Migration 0036 — an append-only weekly copy of each product-level
    ProductDemandSignal. product_demand_signals is overwritten every run,
    so it can't be scored against the week that followed it; this can.
    Written by apps/forecasting-engine's demand_signal job, read by its
    forecast_outcomes job. Tenant-scoped (RLS).
    """

    __tablename__ = "demand_signal_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "product_id", "trend_id", "snapshot_date", name="uq_demand_signal_snapshots_product_trend_date"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    trend_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False)
    product_demand_signal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("product_demand_signals.id"), nullable=True
    )
    demand_signal: Mapped[float] = mapped_column(Numeric, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    forecast_rules_version: Mapped[str] = mapped_column(String, nullable=False)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ShopifyConnection(Base):
    """Migration 0040 — the one Shopify store an organization has connected
    through our app's OAuth install. Tokens are Fernet-encrypted
    (app/crypto.py). Tenant-scoped (RLS)."""

    __tablename__ = "shopify_connections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, unique=True
    )
    shop_domain: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    access_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token_expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    scopes: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    last_synced_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now())


class ProductEnrichment(Base):
    """Migration 0041 — matching a product to its Google Shopping listing
    (DataForSEO Merchant API): searching -> candidates_ready -> (client
    picks) -> fetching_details -> done, or dismissed/failed. See
    app/tasks/product_enrichment.py. Tenant-scoped (RLS)."""

    __tablename__ = "product_enrichments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    search_keyword: Mapped[str] = mapped_column(String, nullable=False)
    search_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    candidates: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    selected_listing_id: Mapped[str | None] = mapped_column(String, nullable=True)
    info_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now())


class ScrapeJob(Base):
    """Migration 0110 — a client's product phrase to be read on its market's marketplaces now by the product scraper
    (app/scrape_jobs.py): queued -> sent -> done | failed. Tenant-scoped (RLS); only phrase and market leave the platform."""

    __tablename__ = "scrape_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    market: Mapped[str] = mapped_column(String(2), nullable=False)
    phrase: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="queued")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class ResearchReport(Base):
    """Migration 0048 — one saved Market Research report (Google Trends via
    DataForSEO, app/connectors/dataforseo_trends.py). Doubles as the cache
    and the daily cap's counter. Tenant-scoped (RLS)."""

    __tablename__ = "research_reports"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    cache_key: Mapped[str] = mapped_column(String, nullable=False)
    keywords: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    location: Mapped[str] = mapped_column(String, nullable=False)
    time_range: Mapped[str] = mapped_column(String, nullable=False)
    report: Mapped[dict] = mapped_column(JSONB, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, server_default="0")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class KeywordMarketTrend(Base):
    """Migration 0050 — the weekly Google Trends reading of one search keyword,
    written by apps/forecasting-engine and read here (app/market_trend.py).
    Global, not tenant data: no RLS, like keyword_search_volume."""

    __tablename__ = "keyword_market_trends"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    keyword: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String, nullable=False)  # ok | no_data | failed
    source: Mapped[str | None] = mapped_column(String, nullable=True)  # dataforseo | pytrends
    score: Mapped[float | None] = mapped_column(Numeric(5, 1), nullable=True)  # 0-100, 50 = flat
    direction: Mapped[str | None] = mapped_column(String, nullable=True)  # rising | steady | falling
    metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    series: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # [[iso date, interest 0-100], ...] weekly
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class NewsArticle(Base):
    """Migration 0053 — one headline from a publisher's RSS feed, written by
    apps/ingestion-engine and read by app/routers/news.py. Global, no RLS."""

    __tablename__ = "news_articles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    source: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    # Migration 0054 — CATEGORY_TAXONOMY keys from the classify_news task. NULL = not classified
    # yet; [] = classified, about no product category.
    categories: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)


class UpsidePick(Base):
    """Migration 0070 — what the upside list showed a client in a week, for the 28-day check (app/upside.py). Tenant-scoped (RLS)."""

    __tablename__ = "upside_picks"
    __table_args__ = (UniqueConstraint("organization_id", "week", "asin", name="uq_upside_picks_org_week_asin"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    week: Mapped[date] = mapped_column(Date, nullable=False)
    asin: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    parts: Mapped[dict] = mapped_column(JSONB, nullable=False)
    price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    bought_past_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    chart_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)  # migration 0072
    checked_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    bought_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chart_rank_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)  # rose | held | fell | gone | no_data


class MarketProductPhrase(Base):
    """Migration 0076 — a short generic search phrase for a Best Sellers chart product (app/tasks/market_phrases.py). Platform-wide."""

    __tablename__ = "market_product_phrases"

    asin: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    phrase: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    last_seen_on: Mapped[date] = mapped_column(Date, nullable=False)


class PhraseVirality(Base):
    """Migration 0073 — the trend-strength virality formula for one client search phrase (app/phrase_virality.py). Platform-wide."""

    __tablename__ = "phrase_virality"

    phrase: Mapped[str] = mapped_column(String, primary_key=True)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    signals: Mapped[int] = mapped_column(Integer, nullable=False)
    velocity: Mapped[float] = mapped_column(Float, nullable=False)
    persistence: Mapped[float] = mapped_column(Float, nullable=False)
    source_confirmation: Mapped[float] = mapped_column(Float, nullable=False)
    commercial_intent: Mapped[float] = mapped_column(Float, nullable=False)
    novelty: Mapped[float] = mapped_column(Float, nullable=False)
    novelty_scored_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    volatility_penalty: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    basis: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # migration 0074: what velocity and volatility were read from


class PhraseMarketReading(Base):
    """Migration 0109 — one search phrase on one marketplace on one day, from that day's top 20 results (app/market_readings.py).
    Market data shared by every client: no RLS."""

    __tablename__ = "phrase_market_readings"

    marketplace: Mapped[str] = mapped_column(String(40), primary_key=True)
    phrase: Mapped[str] = mapped_column(String(200), primary_key=True)
    captured_on: Mapped[date] = mapped_column(Date, primary_key=True)
    listings: Mapped[int] = mapped_column(Integer, nullable=False)
    demand: Mapped[int | None] = mapped_column(Integer, nullable=True)
    median_price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    discount_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    churn_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_change_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_gain_per_day: Mapped[float | None] = mapped_column(Float, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class AmazonBestsellerSnapshot(Base):
    """Migration 0068 — Amazon US Best Sellers charts, one row per product per chart per collection (written by apps/ingestion-engine;
    read here by app/bestsellers.py and the upside 28-day check). Public data, no RLS."""

    __tablename__ = "amazon_bestseller_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    marketplace: Mapped[str] = mapped_column(String, nullable=False)
    list_key: Mapped[str] = mapped_column(String, nullable=False)
    list_label: Mapped[str] = mapped_column(String, nullable=False)
    industry: Mapped[str] = mapped_column(String, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    asin: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    rating: Mapped[float | None] = mapped_column(Numeric(3, 1), nullable=True)
    reviews: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # 0079


class TrackedCreator(Base):
    """Migration 0071 — an e-commerce creator whose newest posts are read weekly (pending / approved / rejected). Platform-wide, no RLS."""

    __tablename__ = "tracked_creators"
    __table_args__ = (UniqueConstraint("platform", "handle", name="uq_tracked_creators_platform_handle"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    platform: Mapped[str] = mapped_column(String, nullable=False)  # TikTok | Instagram | YouTube
    handle: Mapped[str] = mapped_column(String, nullable=False)  # lower case, no "@"
    name: Mapped[str] = mapped_column(String, nullable=False)
    followers: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    profile_url: Mapped[str] = mapped_column(Text, nullable=False)
    selling_signals: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default="{}")
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    source: Mapped[str] = mapped_column(String, nullable=False)  # discovery | admin
    added_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    last_tracked_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class CollectorIndustry(Base):
    """Migration 0069 — the industries some active client chose, published hourly by app/tasks/client_keywords.py so the Best Sellers
    collector reads only their charts. Platform-wide, no organisation id."""

    __tablename__ = "collector_industries"

    industry: Mapped[str] = mapped_column(String, primary_key=True)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class CollectorRankPhrase(Base):
    """Migration 0099 — the phrases clients track in the rank tracker that are not among the clients' own product phrases, published by
    app/tasks/client_keywords.py for the Amazon snapshot collector only (while the `rank_tracker_new_phrases` switch is on). Platform-wide,
    phrase only, no organisation id."""

    __tablename__ = "collector_rank_phrases"

    phrase: Mapped[str] = mapped_column(String(100), primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)  # lower is read first
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class CollectorGooglePhrase(Base):
    """Migration 0115 — the phrases of the clients that set their website, published by app/tasks/client_keywords.py for the Google rank
    collector (while the `google_rank_tracker` switch is on). Platform-wide, phrase only: no organisation id, no website."""

    __tablename__ = "collector_google_phrases"

    phrase: Mapped[str] = mapped_column(String(100), primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)  # lower is read first
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class GoogleSerpSnapshot(Base):
    """Migration 0115 — Google's organic results for a phrase on a day, from the ingestion engine (connectors/google_serp.py). Market data,
    platform-wide, no RLS: read only for a client's own or tracked phrases (app/google_ranks.py)."""

    __tablename__ = "google_serp_snapshots"

    captured_on: Mapped[date] = mapped_column(Date, primary_key=True)
    phrase: Mapped[str] = mapped_column(String, primary_key=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)
    results: Mapped[list] = mapped_column(JSONB, nullable=False)  # [{rank, position, domain, url, title}] organic, in order
    features: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default="{}")
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AmazonRelatedSearch(Base):
    """Migration 0099 — Amazon's own "related searches" on a search the ingestion engine bought: suggestions for the rank tracker.
    Market data, platform-wide, no RLS."""

    __tablename__ = "amazon_related_searches"

    captured_on: Mapped[date] = mapped_column(Date, primary_key=True)
    phrase: Mapped[str] = mapped_column(String, primary_key=True)
    related: Mapped[str] = mapped_column(String(100), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)


class CollectorSeedKeyword(Base):
    """Migration 0051 — the generic search phrases of every client's products and
    market ideas, published hourly by app/tasks/client_keywords.py for the
    collectors in apps/ingestion-engine to search. Platform-wide, no organisation id."""

    __tablename__ = "collector_seed_keywords"

    keyword: Mapped[str] = mapped_column(String, primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)  # lower is searched first
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class MerchantSearchPrice(Base):
    """Migration 0052 — one Google Shopping search of a phrase in one market: ~50 priced
    offers with seller names (app/tasks/price_checks.py). Global, not tenant data: public
    market prices shared by every client tracking the same phrase, so one paid call serves
    them all. status: pending -> done | failed."""

    __tablename__ = "merchant_search_prices"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    keyword: Mapped[str] = mapped_column(String, nullable=False)
    location_code: Mapped[int] = mapped_column(Integer, nullable=False)
    language_code: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    currency: Mapped[str | None] = mapped_column(String, nullable=True)
    offers: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # [{title, price, currency, seller, listing_id, url}]
    offers_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    captured_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class ProductPriceTracking(Base):
    """Migration 0052 — a product whose market prices a client follows, in the client's
    market. The comparison with the client's own price is computed when it is read.
    Tenant-scoped (RLS). status: active | paused."""

    __tablename__ = "product_price_tracking"

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), primary_key=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    keyword: Mapped[str] = mapped_column(String, nullable=False)
    location_code: Mapped[int] = mapped_column(Integer, nullable=False)
    language_code: Mapped[str] = mapped_column(String, nullable=False)
    currency: Mapped[str] = mapped_column(String, nullable=False)
    frequency_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="7")
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class CreatorWatch(Base):
    """Migration 0067 — a creator a client wants to keep an eye on. Tenant-scoped (RLS)."""

    __tablename__ = "creator_watches"
    __table_args__ = (UniqueConstraint("organization_id", "platform", "creator_key", name="uq_creator_watches_org_creator"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    platform: Mapped[str] = mapped_column(String, nullable=False)
    creator_key: Mapped[str] = mapped_column(String, nullable=False)
    creator_name: Mapped[str] = mapped_column(String, nullable=False)
    profile_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class ProductStockout(Base):
    """Migration 0056 — a stretch of days a product was out of stock (end_date NULL = still out). The sales on
    those days are low because there was nothing to sell, so the forecast must not read them as low demand.
    Entered by the client. Tenant-scoped (RLS)."""

    __tablename__ = "product_stockouts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ProductForecast(Base):
    """Migration 0056 — one week of a product's forecast, saved each Monday (app/tasks/forecasting.py) so the week
    can later be compared with what actually sold. Tenant-scoped (RLS)."""

    __tablename__ = "product_forecasts"
    __table_args__ = (UniqueConstraint("product_id", "made_on", "week_start", name="uq_product_forecasts_made_week"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)  # 0087: kept, unlinked, when the product is deleted
    made_on: Mapped[date] = mapped_column(Date, nullable=False)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    units: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    low: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    high: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    method: Mapped[str] = mapped_column(String, nullable=False)
    # Migration 0057: the plain 4-week average for the same week (the yardstick it is later scored against), the code
    # version that made it, and whether it came from the product's own sales ('own') or look-alikes ('analog').
    naive_units: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    engine_version: Mapped[str | None] = mapped_column(String, nullable=True)
    basis: Mapped[str] = mapped_column(String, nullable=False, server_default="own")
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)  # weeks after the last week of data (1 = the next week)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class PurchaseOverride(Base):
    """Migration 0056 — a client changing a recommended order quantity, with the reason. Kept with what was known at
    the time (stock, safety stock, how many days the order has to cover) so that, once those days have passed, we can
    say whether the change beat the recommendation. Tenant-scoped (RLS)."""

    __tablename__ = "purchase_overrides"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    recommended_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    override_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    stock_at_decision: Mapped[int] = mapped_column(Integer, nullable=False)
    on_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # 0086: units on the way then
    safety_stock_units: Mapped[int] = mapped_column(Integer, nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class PurchaseRecommendationSnapshot(Base):
    """Migration 0057 — one Monday's restock recommendation for a product, with everything it was based on. Append-only
    (the app role cannot update or delete it): the record of what we said, as it was said. Tenant-scoped (RLS)."""

    __tablename__ = "purchase_recommendation_snapshots"
    __table_args__ = (UniqueConstraint("product_id", "snapshot_date", name="uq_rec_snapshots_product_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)  # 0087: kept, unlinked, when the product is deleted
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    trend_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    recommended_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_level: Mapped[str] = mapped_column(String, nullable=False)
    trend_driven: Mapped[bool] = mapped_column(Boolean, nullable=False)
    demand_uplift_multiplier: Mapped[float] = mapped_column(Numeric, nullable=False)
    weekly_rate: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    rate_source: Mapped[str] = mapped_column(String, nullable=False)
    stock_at_decision: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_as_of: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)  # 0087: when that count was taken
    on_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # 0086: units on the way then
    safety_stock_units: Mapped[int] = mapped_column(Integer, nullable=False)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    moq: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    scoring_rules_version: Mapped[str] = mapped_column(String, nullable=False)
    forecast_method: Mapped[str | None] = mapped_column(String, nullable=True)
    engine_version: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class PurchaseRecommendationOutcome(Base):
    """Migration 0057 — the verdict on a snapshot once the days its order had to cover are over (app/outcomes.py).
    Written once, never revised. Tenant-scoped (RLS)."""

    __tablename__ = "purchase_recommendation_outcomes"
    __table_args__ = (UniqueConstraint("snapshot_id", name="uq_rec_outcomes_snapshot"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)  # 0087: kept, unlinked, when the product is deleted
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_recommendation_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    window_end: Mapped[date] = mapped_column(Date, nullable=False)
    units_sold: Mapped[int] = mapped_column(Integer, nullable=False)
    needed_units: Mapped[int] = mapped_column(Integer, nullable=False)
    recommended_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    stockout_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    verdict: Mapped[str] = mapped_column(String, nullable=False)
    scored_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ForecastWeekOutcome(Base):
    """Migration 0057 — one forecast week scored against what sold, once the week is over. Written once, never
    revised; holds a copy of the forecast as it was made. Tenant-scoped (RLS)."""

    __tablename__ = "forecast_week_outcomes"
    __table_args__ = (UniqueConstraint("product_id", "made_on", "week_start", name="uq_forecast_week_outcomes"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True)  # 0087: kept, unlinked, when the product is deleted
    made_on: Mapped[date] = mapped_column(Date, nullable=False)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    weeks_ahead: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String, nullable=False)
    basis: Mapped[str] = mapped_column(String, nullable=False, server_default="own")
    engine_version: Mapped[str | None] = mapped_column(String, nullable=True)
    forecast: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    low: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    high: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    naive: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    actual: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    abs_error: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    naive_abs_error: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    in_range: Mapped[bool] = mapped_column(Boolean, nullable=False)
    scored_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class PurchaseOrder(Base):
    """Migration 0086 — an order the client placed with a supplier and marked on the Buy List, so the units on the way count
    toward the next quantity instead of being asked for again (app/purchase_orders.py). 'open' until it is marked
    'received' or 'cancelled'. Tenant-scoped (RLS)."""

    __tablename__ = "purchase_orders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier: Mapped[str | None] = mapped_column(String, nullable=True)
    placed_on: Mapped[date] = mapped_column(Date, nullable=False)
    expected_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="open")  # open | received | cancelled
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    recommended_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)  # what the Buy List suggested then
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now())


class InventorySnapshot(Base):
    """Migration 0085 — one stock count for a product as it arrived (catalogue upload, product page, Shopify), kept so the
    stock a recommendation really had can be known later. Append-only (the app role cannot update or delete it).
    Tenant-scoped (RLS)."""

    __tablename__ = "inventory_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    on_hand: Mapped[int] = mapped_column(Integer, nullable=False)  # as reported: may be negative for an oversold Shopify variant
    source: Mapped[str] = mapped_column(String, nullable=False)  # csv | manual | shopify
    as_of: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class StockoutDismissal(Base):
    """Migration 0057 — a stretch of days the client said was not a stockout, so it is not suggested again.
    Tenant-scoped (RLS)."""

    __tablename__ = "stockout_dismissals"
    __table_args__ = (UniqueConstraint("product_id", "start_date", "end_date", name="uq_stockout_dismissals"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class DemandEvent(Base):
    """Migration 0057 — a demand-sensing event on one of the client's own products: selling faster than normal, search
    interest surging, or a matched trend accelerating (app/demand_sensing.py). One per product, kind and week. Tenant-scoped (RLS)."""

    __tablename__ = "demand_events"
    __table_args__ = (UniqueConstraint("product_id", "kind", "period_start", name="uq_demand_events_product_kind_week"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # sales_surge | search_surge | trend_surge | stockout_risk | overstock_risk
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    headline: Mapped[str] = mapped_column(String, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    acknowledged_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    notify_status: Mapped[str | None] = mapped_column(String, nullable=True)  # sent | failed | skipped
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class CompetitorStockCheck(Base):
    """Migration 0075 — one lookup of a competitor listing's own page: each seller and its availability (app/tasks/stock_checks.py).
    Public market data, shared by every client tracking the phrase. status: pending | done | failed."""

    __tablename__ = "competitor_stock_checks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    listing_id: Mapped[str] = mapped_column(String, nullable=False)
    location_code: Mapped[int] = mapped_column(Integer, nullable=False)
    language_code: Mapped[str] = mapped_column(String, nullable=False)
    keyword: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, server_default="0")
    posted_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    captured_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    sellers: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False, server_default="dataforseo")  # dataforseo | firecrawl (migration 0092)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)  # the seller's own product page (firecrawl rows)


class PriceEvent(Base):
    """Migration 0065 — a change in the market for a product the client follows (app/price_events.py, app/tasks/price_events.py):
    a competitor newly undercuts the client's price, the typical price moved, the cheapest competitor is gone, or the market can no
    longer be read. One per product, kind and market reading. Tenant-scoped (RLS)."""

    __tablename__ = "price_events"
    __table_args__ = (UniqueConstraint("product_id", "kind", "reading_id", name="uq_price_events_product_kind_reading"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # undercut | market_moved | cheapest_gone | market_lost
    reading_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    headline: Mapped[str] = mapped_column(String, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    acknowledged_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    notify_status: Mapped[str | None] = mapped_column(String, nullable=True)  # sent | failed | skipped
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class OnboardingRun(Base):
    """Migration 0059 — one run of the analysis that starts when a client uploads their products
    (app/tasks/onboarding.py), with each step's status and cost. Tenant-scoped (RLS)."""

    __tablename__ = "onboarding_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    trigger: Mapped[str] = mapped_column(String, nullable=False)  # catalog_upload | manual
    upload_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="running")  # running | completed | failed
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    keywords: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    product_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    budget_usd: Mapped[float] = mapped_column(Numeric(8, 2), nullable=False)
    spent_usd: Mapped[float] = mapped_column(Numeric(8, 4), nullable=False, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class KeywordSearchVolume(Base):
    """Migration 0025 — search volume per keyword (and its 3-month trend), written by the forecasting engine, read here.
    Global (no RLS): a keyword's volume is nobody's data."""

    __tablename__ = "keyword_search_volume"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    keyword: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    search_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    search_volume_growth_pct: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False, server_default="dataforseo_clickstream_bulk")
    fetched_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class KeywordSeasonalOutlook(Base):
    """Migration 0066 — the seasonal read per search keyword (ramp | dip | none | insufficient), written by the forecasting engine, read here.
    Global (no RLS). Derived numbers only; see app/insights.py::_seasonal for how it reaches the screen."""

    __tablename__ = "keyword_seasonal_outlook"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    keyword: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    signal: Mapped[str] = mapped_column(String, nullable=False)
    as_of: Mapped[date | None] = mapped_column(Date, nullable=True)
    searches_3m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_year_pct: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    two_years_ago_pct: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    months_of_history: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class SocialHashtagCounter(Base):
    """Migration 0058 — total posts (and TikTok views) for a hashtag on one day, from the ingestion engine's Apify counters
    (app/connectors/apify_counters.py). The change between two snapshots is a real growth figure. Global (no RLS)."""

    __tablename__ = "social_hashtag_counters"
    __table_args__ = (UniqueConstraint("platform", "hashtag", "captured_on", name="uq_social_counters_platform_hashtag_day"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    platform: Mapped[str] = mapped_column(String, nullable=False)  # instagram | tiktok
    hashtag: Mapped[str] = mapped_column(String, nullable=False)
    posts_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    views_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    related: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    collector_run_id: Mapped[str | None] = mapped_column(String, nullable=True)


class CollectorScrapeTarget(Base):
    """Migration 0091 — a competitor store domain that may be read. Since 2026-11-06 the product scraper reads the approved ones (it gets
    them from app/tasks/store_export.py) and apps/ingestion-engine app/connectors/scrape_feed.py writes back what each read learned.
    Platform-wide, no RLS. Admins decide status and allow_stealth; the engine writes only its crawl columns."""

    __tablename__ = "collector_scrape_targets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    domain: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, server_default="unknown")  # unknown | shopify | generic
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")  # pending | approved | rejected | blocked
    source: Mapped[str] = mapped_column(String, nullable=False)  # client | admin | auto (app/tasks/store_discovery.py)
    allow_stealth: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    use_llm: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")  # migration 0093: read pages by AI extraction
    product_url_pattern: Mapped[str | None] = mapped_column(Text, nullable=True)
    locale_path: Mapped[str | None] = mapped_column(String, nullable=True)
    suggested_name: Mapped[str | None] = mapped_column(String, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    robots_checked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    robots_allows: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_crawled_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    blocked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    crawl_cursor: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    product_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    catalogue_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    added_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class CompetitorProductSnapshot(Base):
    """Migration 0091 — one competitor store product on one day, from the Firecrawl collector. Platform-wide, INSERT-only."""

    __tablename__ = "competitor_product_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    domain: Mapped[str] = mapped_column(String, nullable=False)
    product_key: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    brand: Mapped[str | None] = mapped_column(String(120), nullable=True)
    product_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default="{}")
    price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    compare_at_price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    availability: Mapped[str | None] = mapped_column(String(20), nullable=True)
    rating: Mapped[float | None] = mapped_column(Numeric(3, 1), nullable=True)
    reviews: Mapped[int | None] = mapped_column(Integer, nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    collector_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("captured_on", "domain", "product_key", name="uq_competitor_snapshots_day_product"),)


class MarketplaceListingSnapshot(Base):
    """Migration 0094 — one product on one captured marketplace listing page (search, category, best-seller, new arrivals) on one day. Market data
    shared by every client of the market, no RLS. source: upload (Admin -> Market data) | collector (our own fetch) | apify."""

    __tablename__ = "marketplace_listing_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    marketplace: Mapped[str] = mapped_column(String(40), nullable=False)
    country: Mapped[str] = mapped_column(String(2), nullable=False)
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    page_type: Mapped[str] = mapped_column(String(20), nullable=False)
    query: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False, server_default="")
    pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(120), nullable=True)
    price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    mrp: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rating: Mapped[float | None] = mapped_column(Numeric(3, 1), nullable=True)
    rating_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    in_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    badges: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default="{}")
    seller: Mapped[str | None] = mapped_column(String(120), nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    facts: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # migration 0121: AliExpress and Alibaba supplier facts
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class PlatformSwitch(Base):
    """Migration 0060 — an on/off lever for an admin (app/switches.py). Platform-wide, no RLS."""

    __tablename__ = "platform_switches"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    enabled: Mapped[bool] = mapped_column(nullable=False, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)


class KeywordDynamic(Base):
    """Migration 0080 — one secondary keyword around a client phrase on Google or Amazon, per weekly capture (forecasting engine,
    app/jobs/keyword_dynamics_refresh.py). Public market data: no organization_id; GET /keywords shows a client only its own phrases."""

    __tablename__ = "keyword_dynamics"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    phrase: Mapped[str] = mapped_column(String, nullable=False)
    marketplace: Mapped[str] = mapped_column(String, nullable=False)  # google | amazon
    keyword: Mapped[str] = mapped_column(String, nullable=False)
    search_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monthly: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # Google's last 12 months, oldest first
    change_3m_pct: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    intent: Mapped[str | None] = mapped_column(String, nullable=True)
    difficulty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cpc: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Bing search-ad clicks last month
    impressions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AmazonListingSnapshot(Base):
    """Migration 0061 — one Amazon US listing as shown for a client phrase on a day, written by apps/ingestion-engine
    (app/connectors/amazon_products.py), read by the Discover page. Public data, no organization_id, no RLS."""

    __tablename__ = "amazon_listing_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    phrase: Mapped[str] = mapped_column(String, nullable=False)
    asin: Mapped[str] = mapped_column(String, nullable=False)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)  # place on the whole page, sponsored slots included
    organic_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0097: place among organic results; NULL before then
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    rating: Mapped[float | None] = mapped_column(Numeric(3, 1), nullable=True)
    reviews: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bought_past_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    best_seller: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    amazon_choice: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    special_offers: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default="{}")  # 0078: Amazon's deal labels
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # 0079
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AmazonReviewSample(Base):
    """Migration 0064 — a recent Amazon review waiting to be labelled, written by apps/ingestion-engine (app/connectors/amazon_reviews.py) and
    DELETED by app/tasks/sentiment.py once its label is counted: a queue, not an archive. Public data, no organization_id, no RLS."""

    __tablename__ = "amazon_review_samples"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    phrase: Mapped[str] = mapped_column(String, nullable=False)
    asin: Mapped[str] = mapped_column(String, nullable=False)
    review_id: Mapped[str] = mapped_column(String, nullable=False)
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    reviewed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class PhraseSentiment(Base):
    """Migration 0064 — what the reviews of a phrase's best-selling Amazon listing say, counted by app/tasks/sentiment.py (rules in app/sentiment.py).
    The same for every client, read only for the client's own phrases (routers/discovery.py)."""

    __tablename__ = "phrase_sentiment"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    phrase: Mapped[str] = mapped_column(String, nullable=False)
    asin: Mapped[str] = mapped_column(String, nullable=False)
    measured_on: Mapped[date] = mapped_column(Date, nullable=False)
    reviews_read: Mapped[int] = mapped_column(Integer, nullable=False)
    positive: Mapped[int] = mapped_column(Integer, nullable=False)
    negative: Mapped[int] = mapped_column(Integer, nullable=False)
    neutral: Mapped[int] = mapped_column(Integer, nullable=False)
    off_topic: Mapped[int] = mapped_column(Integer, nullable=False)
    avg_stars: Mapped[float | None] = mapped_column(Numeric(3, 2), nullable=True)
    star_agreement: Mapped[float | None] = mapped_column(Numeric(3, 2), nullable=True)
    praise: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    complaints: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AdminAlert(Base):
    """Migration 0062 — what the platform admins are told about the batch jobs (app/batch_alerts.py, app/tasks/batch_alerts.py). One OPEN
    row per alert_key while a problem goes on; closed by an acknowledgement or by the job next running well. Platform-wide, no RLS."""

    __tablename__ = "admin_alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    kind: Mapped[str] = mapped_column(String, nullable=False)  # job_failed | job_missed | paid_skipped | daily_summary
    alert_key: Mapped[str] = mapped_column(String, nullable=False)
    job_name: Mapped[str | None] = mapped_column(String, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    first_seen_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
    emailed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class TrackedKeyword(Base):
    """Migration 0097 — a phrase a client follows for one of its products in the rank tracker (app/rank_tracking.py), beyond the
    product's own phrase, which is always tracked. Tenant-scoped (RLS)."""

    __tablename__ = "tracked_keywords"
    __table_args__ = (UniqueConstraint("product_id", "phrase", name="uq_tracked_keywords_product_phrase"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    phrase: Mapped[str] = mapped_column(String(100), nullable=False)  # lower case, trimmed
    tag: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class ListingChange(Base):
    """Migration 0114 — a change a client made to one of its listings (title, price, images, coupon, other) on a day, shown on the rank
    history so the rank before and after can be compared (app/page1.py). Tenant-scoped (RLS)."""

    __tablename__ = "listing_changes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    changed_on: Mapped[date] = mapped_column(Date, nullable=False)
    what: Mapped[str] = mapped_column(String(10), nullable=False)  # title | price | images | coupon | other
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AmazonSponsoredSnapshot(Base):
    """Migration 0098 — a sponsored (ad) listing in an Amazon search the ingestion engine already buys, its best place on the whole page.
    Kept apart from amazon_listing_snapshots so pages that read organic listings never see an ad. Market data, no organization_id, no RLS."""

    __tablename__ = "amazon_sponsored_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    phrase: Mapped[str] = mapped_column(String, nullable=False)
    asin: Mapped[str] = mapped_column(String(10), nullable=False)
    page_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class TrackedCompetitor(Base):
    """Migration 0098 — a competitor ASIN a client follows next to one of its products in the rank tracker. Tenant-scoped (RLS)."""

    __tablename__ = "tracked_competitors"
    __table_args__ = (UniqueConstraint("product_id", "asin", name="uq_tracked_competitors_product_asin"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    asin: Mapped[str] = mapped_column(String(10), nullable=False)
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class RankEvent(Base):
    """Migration 0098 — a change in where a client's listing ranks under a tracked phrase (app/tasks/rank_events.py), kept so it is sent
    once through the client's alert rules and shown in the app. Tenant-scoped (RLS)."""

    __tablename__ = "rank_events"
    __table_args__ = (UniqueConstraint("product_id", "phrase", "captured_on", "kind", "surface", name="uq_rank_events_capture"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    phrase: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # moved_up | moved_down | entered_top10 | entered_page1 (0114) | left_top10 | dropped_out | found
    captured_on: Mapped[date] = mapped_column(Date, nullable=False)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rank_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    before_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    surface: Mapped[str] = mapped_column(String(10), nullable=False, server_default="amazon")  # amazon | google (migration 0115)
    notified_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    notify_status: Mapped[str | None] = mapped_column(String(10), nullable=True)  # sent | failed | skipped
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class KnowledgeChunk(Base):
    """Migration 0118 — one card Ask searches (app/knowledge.py): a trend, recent news article, best-seller list or client product.
    organization_id NULL is market-wide; a client's product carries its organization and RLS shows it to that organization only.
    The full-text column `tsv` is generated by Postgres and left out here, so writes never set it."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (UniqueConstraint("source_type", "source_id", name="uq_knowledge_chunks_source"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)  # trend | news | bestseller | product
    source_id: Mapped[str] = mapped_column(String(250), nullable=False)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    embed_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())


class AskLog(Base):
    """Migration 0119 — one question a client asked Ask (app/ask_answer.py) and what came back. Tenant-scoped (RLS)."""

    __tablename__ = "ask_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    question: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # answered | no_answer | not_enough_data | limit_reached | unavailable
    answer: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")  # [{"text": ..., "sources": [1, 2]}]
    source_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    helpful: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # the client's thumbs up/down (migration 0120)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
