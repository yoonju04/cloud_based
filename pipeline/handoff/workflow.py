"""Local Step Functions path.

States, in order: CheckIdempotency, LoadEvidence, RuleDiagnosis, AgentDiagnosis,
PersistHypotheses. The idempotency key is the capsule key. A second submission
of a diagnosed capsule does not run the states again.

API Gateway (the FastAPI app) only calls the event bus. The worker, standing
in for a Lambda subscribed to SQS, runs `investigate`.
"""

from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError

from handoff.convert import capsule_identity
from handoff.evidence import csv_to_ticks, ticks_to_csv, ticks_to_parquet
from handoff.harness import AgentLimitError, run_agents
from handoff.models import Capsule, Diagnosis, Manifest, PairedResult
from handoff.resources import QUEUE_NAME, Services, object_key
from handoff.rules import diagnose_capsule
from handoff.db import CapsuleRecord, DiagnosisRecord, HypothesisRecord

MAX_ATTEMPTS = 3


class MissingCapsule(RuntimeError):
    pass


class RejectedCapsule(ValueError):
    pass


@contextmanager
def _session(services: Services, tenant: str):
    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def submit(services: Services, capsule: Capsule) -> dict:
    expected = capsule_identity(capsule.manifest, capsule.result)
    if capsule.manifest.capsule_key != expected or capsule.manifest.idempotency_key != expected:
        raise RejectedCapsule(
            f"capsule_key {capsule.manifest.capsule_key} does not match the idempotency identity {expected}"
        )
    if not capsule.local_ticks or not capsule.sil_ticks:
        raise RejectedCapsule("both local and SIL telemetry are required")
    key = capsule.manifest.capsule_key
    tenant = capsule.manifest.tenant_id
    with _session(services, tenant) as session:
        existing = session.get(CapsuleRecord, key)
        if existing is not None and existing.status == "diagnosed":
            return _accept(existing, "already_processed")
        if existing is not None and existing.status in {"queued", "running"}:
            return _accept(existing, "in_progress")
        _store_objects(services, capsule)
        if existing is None:
            session.add(_record(capsule))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                again = session.get(CapsuleRecord, key)
                return _accept(again, "in_progress")
        else:
            existing.status = "queued"
            session.commit()
    services.events.put_event(
        "handoff.ingest",
        "CapsuleSubmitted",
        {"capsule_key": key, "idempotency_key": key, "tenant_id": tenant, "attempt": 1},
    )
    return {"capsule_key": key, "idempotency_key": key, "status": "queued"}


def investigate(services: Services, event: dict) -> dict:
    detail = event.get("detail") or {}
    key = detail.get("capsule_key")
    tenant = detail.get("tenant_id") or services.settings.tenant
    if not key:
        raise MissingCapsule("event has no capsule_key")
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None:
            raise MissingCapsule(key)
        if row.status == "diagnosed":
            _step(services, key, tenant, "CheckIdempotency", "duplicate delivery skipped")
            return {"capsule_key": key, "status": "already_processed"}
        row.status = "running"
        session.commit()
        _step(services, key, tenant, "CheckIdempotency", "first delivery")
        capsule = _load(services, row)
        _step(services, key, tenant, "LoadEvidence", "manifest, result, and telemetry loaded")
        rules = diagnose_capsule(capsule)
        _step(services, key, tenant, "RuleDiagnosis", rules.primary_layer)
        try:
            agent_run = run_agents(capsule, services.provider, services.audit)
            agent = agent_run.diagnosis
            task_id = agent_run.task_id
            agent_reason = agent.primary_layer
        except AgentLimitError as exc:
            agent = Diagnosis(primary_layer="none", summary=f"agent stopped: {exc}", hypotheses=[])
            task_id = ""
            agent_reason = str(exc)
        _step(services, key, tenant, "AgentDiagnosis", agent_reason)
        _save(session, capsule, "rules", rules, task_id=None)
        _save(session, capsule, "agent", agent, task_id=task_id or None)
        row.status = "diagnosed"
    _step(services, key, tenant, "PersistHypotheses", "rules and agent diagnoses stored")
    return {"capsule_key": key, "status": "diagnosed"}


def process_one(services: Services) -> bool:
    message = services.queue.receive(QUEUE_NAME, timeout=1)
    if message is None:
        return False
    detail = message.body.get("detail") or {}
    attempt = int(detail.get("attempt") or 1)
    try:
        investigate(services, message.body)
    except Exception as exc:
        if attempt >= MAX_ATTEMPTS:
            services.queue.dead_letter(message, f"{type(exc).__name__}: {exc}")
            _mark(services, detail, "failed")
        else:
            detail["attempt"] = attempt + 1
            message.body["detail"] = detail
            _mark(services, detail, "queued")
            services.queue.publish(QUEUE_NAME, message.body)
    services.queue.ack(message)
    return True


def get_capsule(services: Services, key: str, tenant: str) -> dict | None:
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            return None
        return _view(session, row)


def list_capsules(services: Services, tenant: str) -> list[dict]:
    with _session(services, tenant) as session:
        rows = (
            session.query(CapsuleRecord)
            .filter(CapsuleRecord.tenant_id == tenant)
            .order_by(CapsuleRecord.created_at.desc())
            .all()
        )
        return [_summary(session, row) for row in rows]


def list_audit(services: Services, key: str, tenant: str) -> list[dict]:
    from handoff.db import AuditRecord

    with _session(services, tenant) as session:
        rows = (
            session.query(AuditRecord)
            .filter(AuditRecord.capsule_key == key, AuditRecord.tenant_id == tenant)
            .order_by(AuditRecord.id)
            .all()
        )
        return [
            {
                "id": row.id,
                "task_id": row.task_id,
                "actor": row.actor,
                "tool_name": row.tool_name,
                "arguments": row.arguments,
                "decision": row.decision,
                "reason": row.reason,
                "result": row.result,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]


def _accept(row: CapsuleRecord, status: str) -> dict:
    return {"capsule_key": row.capsule_key, "idempotency_key": row.idempotency_key, "status": status}


def _record(capsule: Capsule) -> CapsuleRecord:
    manifest = capsule.manifest
    return CapsuleRecord(
        capsule_key=manifest.capsule_key,
        idempotency_key=manifest.idempotency_key,
        tenant_id=manifest.tenant_id,
        scenario=manifest.scenario.key,
        parameter_value=manifest.scenario.parameter_value,
        seed=manifest.seed,
        backend=manifest.backend,
        status="queued",
        manifest=manifest.model_dump(),
        result=capsule.result.model_dump(),
        object_prefix=f"{manifest.tenant_id}/{manifest.capsule_key}",
    )


def _store_objects(services: Services, capsule: Capsule) -> None:
    tenant = capsule.manifest.tenant_id
    key = capsule.manifest.capsule_key
    files = {
        "manifest.json": (capsule.manifest.model_dump_json().encode(), "application/json"),
        "result.json": (capsule.result.model_dump_json().encode(), "application/json"),
        "telemetry/local.csv": (ticks_to_csv(capsule.local_ticks).encode(), "text/csv"),
        "telemetry/sil.csv": (ticks_to_csv(capsule.sil_ticks).encode(), "text/csv"),
    }
    try:
        files["telemetry/local.parquet"] = (ticks_to_parquet(capsule.local_ticks), "application/vnd.apache.parquet")
        files["telemetry/sil.parquet"] = (ticks_to_parquet(capsule.sil_ticks), "application/vnd.apache.parquet")
    except ImportError:
        pass
    for name, (data, content_type) in files.items():
        services.objects.put_bytes(object_key(tenant, key, name), data, content_type)


def _load(services: Services, row: CapsuleRecord) -> Capsule:
    local = csv_to_ticks(services.objects.get_bytes(object_key(row.tenant_id, row.capsule_key, "telemetry/local.csv")).decode())
    sil = csv_to_ticks(services.objects.get_bytes(object_key(row.tenant_id, row.capsule_key, "telemetry/sil.csv")).decode())
    return Capsule(
        manifest=Manifest.model_validate(row.manifest),
        result=PairedResult.model_validate(row.result),
        local_ticks=local,
        sil_ticks=sil,
    )


def _save(session, capsule: Capsule, source: str, diagnosis: Diagnosis, task_id: str | None) -> None:
    existing = (
        session.query(DiagnosisRecord)
        .filter(DiagnosisRecord.capsule_key == capsule.manifest.capsule_key, DiagnosisRecord.source == source)
        .one_or_none()
    )
    if existing is not None:
        return
    record = DiagnosisRecord(
        capsule_key=capsule.manifest.capsule_key,
        tenant_id=capsule.manifest.tenant_id,
        source=source,
        primary_layer=diagnosis.primary_layer,
        summary=diagnosis.summary,
        task_id=task_id,
    )
    session.add(record)
    session.flush()
    for rank, hypothesis in enumerate(diagnosis.hypotheses, start=1):
        session.add(HypothesisRecord(
            diagnosis_id=record.id,
            capsule_key=capsule.manifest.capsule_key,
            tenant_id=capsule.manifest.tenant_id,
            layer=hypothesis.layer,
            claim=hypothesis.claim,
            evidence_ids=list(hypothesis.evidence_ids),
            confidence=hypothesis.confidence,
            rank=rank,
        ))


def _step(services: Services, capsule_key: str, tenant: str, name: str, reason: str) -> None:
    services.audit.write(
        capsule_key=capsule_key,
        task_id="",
        actor="orchestrator",
        tool_name=name,
        arguments={},
        decision="recorded",
        reason=reason,
        result=None,
        tenant_id=tenant,
    )


def _mark(services: Services, detail: dict, status: str) -> None:
    key = detail.get("capsule_key")
    if not key:
        return
    tenant = detail.get("tenant_id") or services.settings.tenant
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is not None and row.status != "diagnosed":
            row.status = status


def _view(session, row: CapsuleRecord) -> dict:
    diagnoses = session.query(DiagnosisRecord).filter(DiagnosisRecord.capsule_key == row.capsule_key).all()
    body = {}
    for diagnosis in diagnoses:
        hypotheses = (
            session.query(HypothesisRecord)
            .filter(HypothesisRecord.diagnosis_id == diagnosis.id)
            .order_by(HypothesisRecord.rank)
            .all()
        )
        body[diagnosis.source] = {
            "primary_layer": diagnosis.primary_layer,
            "summary": diagnosis.summary,
            "task_id": diagnosis.task_id,
            "hypotheses": [
                {
                    "layer": item.layer,
                    "claim": item.claim,
                    "evidence_ids": item.evidence_ids,
                    "confidence": item.confidence,
                }
                for item in hypotheses
            ],
        }
    return {
        "capsule_key": row.capsule_key,
        "idempotency_key": row.idempotency_key,
        "status": row.status,
        "tenant_id": row.tenant_id,
        "scenario": row.scenario,
        "parameter_value": row.parameter_value,
        "seed": row.seed,
        "backend": row.backend,
        "result": row.result,
        "diagnoses": body,
    }


def _summary(session, row: CapsuleRecord) -> dict:
    view = _view(session, row)
    return {
        "capsule_key": row.capsule_key,
        "status": row.status,
        "scenario": row.scenario,
        "parameter_value": row.parameter_value,
        "seed": row.seed,
        "backend": row.backend,
        "primary_layer": {source: item["primary_layer"] for source, item in view["diagnoses"].items()},
    }
