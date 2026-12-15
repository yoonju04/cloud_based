"""RDS stand-in. SQLAlchemy on Postgres in compose, SQLite in unit tests.

Row Level Security is applied on Postgres only: a session sees rows whose
tenant_id matches the transaction-local `app.tenant` setting.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.types import JSON

from handoff.audit import AuditLog


class Base(DeclarativeBase):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CapsuleRecord(Base):
    __tablename__ = "capsules"

    capsule_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    scenario: Mapped[str] = mapped_column(String(128))
    parameter_value: Mapped[float] = mapped_column(Float)
    seed: Mapped[int] = mapped_column(Integer)
    backend: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="queued")
    manifest: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    object_prefix: Mapped[str] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DiagnosisRecord(Base):
    __tablename__ = "diagnoses"
    __table_args__ = (UniqueConstraint("capsule_key", "source", name="uq_diagnosis_source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    capsule_key: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(16))
    primary_layer: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ExperimentRecord(Base):
    __tablename__ = "experiments"
    __table_args__ = (UniqueConstraint("capsule_key", "name", name="uq_experiment_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    capsule_key: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class HypothesisRecord(Base):
    __tablename__ = "hypotheses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    diagnosis_id: Mapped[int] = mapped_column(Integer, index=True)
    capsule_key: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    layer: Mapped[str] = mapped_column(String(32))
    claim: Mapped[str] = mapped_column(Text)
    evidence_ids: Mapped[list] = mapped_column(JSON)
    confidence: Mapped[float] = mapped_column(Float)
    rank: Mapped[int] = mapped_column(Integer)


class CaseFlowRecord(Base):
    """The dev <-> test code loop of one case (codeflow.py): package, versions, analyses, reruns."""

    __tablename__ = "case_flows"

    capsule_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    state: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class CaseDispatchRecord(Base):
    """The capsule as the test team bundles it before it goes to the dev team: notes, severity, what is enclosed, run settings.

    state "draft" while the test engineer edits it, "sent" after 전송. A case with no row counts as a draft: nothing reaches the dev team before 전송.
    """

    __tablename__ = "case_dispatch"

    capsule_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    state: Mapped[str] = mapped_column(String(16), default="draft")
    data: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class VideoRecord(Base):
    """A recorded simulator run: the MP4, frames.json and run.json live in the object store (S3 on AWS).

    Found by lookup: scenario, value, seed, level, simulator kind and the code_sha of the code that ran.
    A case/version is set when the run belongs to one (a rerun); runner uploads without a case have none.
    """

    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    scenario: Mapped[str] = mapped_column(String(64), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    seed: Mapped[int] = mapped_column(Integer)
    level: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    code_sha: Mapped[str] = mapped_column(String(16), index=True)
    capsule_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source: Mapped[str] = mapped_column(String(32))
    object_key: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditRecord(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    capsule_key: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    task_id: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(32))
    tool_name: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict] = mapped_column(JSON)
    decision: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class A2ATaskRecord(Base):
    """One A2A task between the test-team and dev-team agents (handoff.a2a): the JSON-RPC request and response as sent."""

    __tablename__ = "a2a_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    capsule_key: Mapped[str] = mapped_column(String(64), index=True)
    from_agent: Mapped[str] = mapped_column(String(32))
    to_agent: Mapped[str] = mapped_column(String(32))
    skill: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(32))
    trigger: Mapped[str] = mapped_column(String(64))
    request: Mapped[dict] = mapped_column(JSON)
    response: Mapped[dict] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


RLS_TABLES = ("capsules", "diagnoses", "hypotheses", "experiments", "audit_log", "case_flows", "videos", "a2a_tasks", "case_dispatch")
_HOOK = False


def make_engine(url: str):
    if url.startswith("sqlite"):
        # A file database, so the audit log can commit on its own connection
        # while an investigation transaction is open. check_same_thread is off
        # because the FastAPI test client calls the app from a worker thread.
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


def make_session_factory(engine) -> sessionmaker[Session]:
    global _HOOK
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    if not _HOOK:
        event.listen(Session, "after_begin", _set_tenant)
        _HOOK = True
    return factory


def _set_tenant(session: Session, transaction, connection) -> None:
    tenant = session.info.get("tenant")
    if tenant and connection.dialect.name == "postgresql":
        connection.execute(text("SELECT set_config('app.tenant', :tenant, true)"), {"tenant": tenant})


def init_db(engine) -> None:
    if engine.dialect.name == "postgresql":
        # API and worker start together. create_all is not safe to run twice
        # at the same moment on Postgres (the row-type for a new table races).
        # This connection is the table owner. The API then connects as
        # handoff_app, which is not a superuser, so row-level security applies.
        with engine.connect() as lock:
            lock.execute(text("SELECT pg_advisory_lock(8675309)"))
            lock.commit()
            try:
                _ensure_app_role(engine)
                Base.metadata.create_all(engine)
                _grant_app_role(engine)
                _enable_rls(engine)
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(8675309)"))
                lock.commit()
        return
    Base.metadata.create_all(engine)


def app_role_password() -> str:
    """Password of the handoff_app login. Compose keeps the old default; AWS sets HANDOFF_APP_DB_PASSWORD."""
    password = os.environ.get("HANDOFF_APP_DB_PASSWORD") or "handoff"
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", password):
        raise RuntimeError("HANDOFF_APP_DB_PASSWORD must be 6-128 letters, digits, '_' or '-'")
    return password


def _ensure_app_role(engine) -> None:
    password = app_role_password()  # validated above, so it is safe to inline in DDL
    with engine.begin() as connection:
        # On RDS the admin login is not a superuser, so the ALTER branch must not
        # name SUPERUSER/BYPASSRLS (only superusers may change those attributes).
        # The CREATE branch already makes the role NOSUPERUSER NOBYPASSRLS.
        connection.execute(text(f"""
            DO $$
            BEGIN
              IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'handoff_app') THEN
                CREATE ROLE handoff_app LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS;
              ELSE
                ALTER ROLE handoff_app LOGIN PASSWORD '{password}';
              END IF;
            END $$;
        """))
        connection.execute(text("GRANT USAGE ON SCHEMA public TO handoff_app"))


def _grant_app_role(engine) -> None:
    with engine.begin() as connection:
        connection.execute(text(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO handoff_app"
        ))
        connection.execute(text(
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO handoff_app"
        ))


def _enable_rls(engine) -> None:
    # ENABLE is idempotent. Creating the policy is not, so a second process
    # must tolerate "already exists".
    for table in RLS_TABLES:
        with engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        try:
            with engine.begin() as connection:
                connection.execute(text(
                    f"CREATE POLICY tenant_isolation ON {table} "
                    "USING (tenant_id = current_setting('app.tenant', true)) "
                    "WITH CHECK (tenant_id = current_setting('app.tenant', true))"
                ))
        except Exception as exc:
            if "already exists" not in str(exc).lower():
                raise


class DbAudit(AuditLog):
    """Commits every tool call immediately, so a later failure still leaves the log."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory

    def write(self, **kwargs: Any) -> None:
        result = kwargs.get("result")
        if result is not None:
            encoded = json.dumps(result)
            if len(encoded) > 30000:
                result = {"truncated": True, "evidence_id": result.get("evidence_id"), "tool": result.get("tool")}
        record = AuditRecord(
            capsule_key=kwargs["capsule_key"],
            tenant_id=kwargs.get("tenant_id") or "demo",
            task_id=kwargs.get("task_id") or "",
            actor=kwargs.get("actor") or "",
            tool_name=kwargs.get("tool_name") or "",
            arguments=kwargs.get("arguments") or {},
            decision=kwargs.get("decision") or "",
            reason=kwargs.get("reason") or "",
            result=result,
        )
        session = self.session_factory()
        session.info["tenant"] = record.tenant_id
        try:
            session.add(record)
            session.commit()
        finally:
            session.close()
