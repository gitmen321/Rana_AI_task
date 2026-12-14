from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, MetaData
from sqlalchemy import JSON, Text, UniqueConstraint, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(schema="dialler")


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("available_seconds >= 0", name="ck_workspace_balance"),
        CheckConstraint("call_cap > 0", name="ck_workspace_call_cap"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    available_seconds: Mapped[int]
    call_cap: Mapped[int]


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (Index("ix_campaigns_status_id", "status", "id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.workspaces.id"))
    status: Mapped[str] = mapped_column(Text, server_default="draft")


class Lead(Base):
    __tablename__ = "leads"
    __table_args__ = (
        UniqueConstraint("campaign_id", "phone_normalized", name="uq_lead_campaign_phone"),
        Index("ix_leads_due", "status", "next_attempt_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    campaign_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.campaigns.id"))
    phone_normalized: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("workspace_id", "request_key", name="uq_idempotency_workspace_key"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.workspaces.id"))
    request_key: Mapped[str] = mapped_column(Text)
    campaign_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.campaigns.id"))
    response_status: Mapped[int]
    response_body: Mapped[dict] = mapped_column(JSON)


class DoNotCall(Base):
    __tablename__ = "do_not_call"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.workspaces.id"), primary_key=True)
    phone_normalized: Mapped[str] = mapped_column(Text, primary_key=True)


class CallAttempt(Base):
    __tablename__ = "call_attempts"
    __table_args__ = (
        UniqueConstraint("lead_id", "attempt_number", name="uq_attempt_lead_number"),
        Index("ix_attempts_workspace_status", "workspace_id", "status"),
        Index("ix_attempts_lead", "lead_id"),
        Index("ix_attempts_unresolved", "status", "id"),
        CheckConstraint("reserved_seconds > 0", name="ck_attempt_reserved_positive"),
        CheckConstraint("charged_seconds >= 0", name="ck_attempt_charged_nonnegative"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.workspaces.id"))
    lead_id: Mapped[UUID] = mapped_column(ForeignKey("dialler.leads.id"))
    attempt_number: Mapped[int]
    status: Mapped[str] = mapped_column(Text)
    reserved_seconds: Mapped[int]
    charged_seconds: Mapped[int] = mapped_column(server_default=text("0"))
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
