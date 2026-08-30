"""Sprint 0 schema — organizations, roles, users, business_profiles.

Mirrors §30.2 of the Product Development Document, adapted for async
SQLAlchemy 2.0 and Clerk-issued auth (external_auth_id replaces
password_hash — Clerk owns credentials, we only store the mapping).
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
