"""Relational metadata. Artifacts themselves live in the object store.

Revisions, environment snapshots, and audit rows are append-only.
Hypothesis state and experiment verdicts are the rows that move.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from sil_core.errors import ImmutabilityError


class Base(DeclarativeBase):
    pass


class Capsule(Base):
    __tablename__ = "capsules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="investigating")
    owner: Mapped[str] = mapped_column(String(128))
    baseline_run_id: Mapped[str] = mapped_column(String(128))
    current_revision: Mapped[int] = mapped_column(Integer)
    root_cause_hypothesis_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    root_cause_confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    root_cause_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    flow_state: Mapped[str] = mapped_column(String(64), default="BuildCapsule")
    raw_log_key: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Revision(Base):
    __tablename__ = "capsule_revisions"
    __table_args__ = (UniqueConstraint("capsule_id", "revision", name="uq_revision"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    capsule_id: Mapped[str] = mapped_column(ForeignKey("capsules.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    document: Mapped[dict] = mapped_column(JSON)
    s3_key: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Snapshot(Base):
    """Immutable environment snapshot for one capsule revision."""

    __tablename__ = "environment_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("capsule_revisions.id"), unique=True)
    document: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Hypothesis(Base):
    __tablename__ = "hypotheses"
    __table_args__ = (UniqueConstraint("capsule_id", "dedupe_key", name="uq_hypothesis"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    capsule_id: Mapped[str] = mapped_column(ForeignKey("capsules.id"), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    target_module: Mapped[str] = mapped_column(String(64))
    statement: Mapped[str] = mapped_column(String(1024))
    prediction: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    state: Mapped[str] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(String(1024))
    source: Mapped[str] = mapped_column(String(64))
    evidence_topics: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Experiment(Base):
    __tablename__ = "experiments"
    __table_args__ = (UniqueConstraint("capsule_id", "dedupe_key", name="uq_experiment"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    capsule_id: Mapped[str] = mapped_column(ForeignKey("capsules.id"), index=True)
    hypothesis_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    parent_experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    snapshot_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(128))
    mode: Mapped[str] = mapped_column(String(32))
    changeset: Mapped[dict] = mapped_column(JSON)
    execution_status: Mapped[str] = mapped_column(String(32))
    verdict: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approval_status: Mapped[str] = mapped_column(String(32))
    task_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result: Mapped[dict] = mapped_column(JSON)
    phase: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class A2ARequest(Base):
    __tablename__ = "a2a_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    capsule_id: Mapped[str] = mapped_column(ForeignKey("capsules.id"), index=True)
    requester: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(String(128))
    t_start: Mapped[float] = mapped_column(Float)
    t_end: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(1024))
    decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    task_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    presigned_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    expires_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resulting_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(128))
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Handoff(Base):
    __tablename__ = "handoffs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    capsule_id: Mapped[str] = mapped_column(ForeignKey("capsules.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    from_owner: Mapped[str] = mapped_column(String(128))
    to_owner: Mapped[str] = mapped_column(String(128))
    document: Mapped[dict] = mapped_column(JSON)
    acceptance_status: Mapped[str] = mapped_column(String(32), default="pending")
    notification: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    capsule_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    asl_state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _block_mutation(mapper, connection, target) -> None:  # noqa: ARG001
    raise ImmutabilityError(f"{target.__tablename__} rows are immutable")


for _model in (Revision, Snapshot, AuditEvent):
    event.listen(_model, "before_update", _block_mutation)
    event.listen(_model, "before_delete", _block_mutation)
