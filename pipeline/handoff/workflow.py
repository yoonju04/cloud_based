"""Local Step Functions path.

States, in order: CheckIdempotency, LoadEvidence, RuleDiagnosis, AgentDiagnosis,
RunExperiments, PersistHypotheses. The idempotency key is the capsule key. A second submission
of a diagnosed capsule does not run the states again.

The stored conclusion is the one named `experiments`. Code makes it from the
experiments, so it is there when the agents fail. The run on the test team's
simulator waits for a person: `decide`, then `add_result`.

API Gateway (the FastAPI app) only calls the event bus. The worker, standing
in for a Lambda subscribed to SQS, runs `investigate`.
"""

from __future__ import annotations

import json
from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError

from handoff.convert import capsule_identity
from handoff.evidence import csv_to_ticks, ticks_to_csv, ticks_to_parquet
from handoff.harness import AgentLimitError, run_agents
from handoff.models import Capsule, Diagnosis, Manifest, PairedResult
from handoff.reproduction import EXPERIMENTS, Experiments, check_sil_simulator_run, conclude, sil_simulator_command
from handoff.resources import QUEUE_NAME, Services, object_key
from handoff.rules import diagnose_capsule
from handoff.db import CapsuleRecord, DiagnosisRecord, ExperimentRecord, HypothesisRecord

MAX_ATTEMPTS = 3


class MissingCapsule(RuntimeError):
    pass


class RejectedCapsule(ValueError):
    pass


class NotWaiting(RuntimeError):
    """The experiment is not at the step this decision or result belongs to."""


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
        experiments = Experiments(capsule)
        try:
            run = run_agents(capsule, services.provider, services.audit, experiments=experiments)
            agent, investigation, task_id, usage, stopped = run.diagnosis, run.investigation, run.task_id, run.usage, None
        except AgentLimitError as exc:
            agent, investigation, task_id, usage, stopped = None, exc.investigation, None, exc.usage, str(exc)
        _step(services, key, tenant, "AgentDiagnosis", f"failed: {stopped}" if agent is None else agent.primary_layer)
        found = experiments.finish()
        conclusion = conclude(capsule.result, found)
        _step(services, key, tenant, "RunExperiments", f"{conclusion.primary_layer}, {experiments.simulations} simulations")
        _save(session, row, "rules", rules)
        if investigation:
            # Not one of the diagnoses: these are guesses, and nothing is concluded from them.
            usage["investigation"] = {k: v for k, v in investigation.items() if k != "evidence"}
            services.objects.put_bytes(object_key(tenant, key, "investigation.json"), json.dumps(investigation, ensure_ascii=False).encode(), "application/json")
        _save(session, row, "agent", agent, task_id=task_id, meta=usage, stopped=stopped)
        _save(session, row, "experiments", conclusion, meta={"simulations": experiments.simulations, "simulator": experiments.backend})
        for name, item in found.items():
            session.add(ExperimentRecord(capsule_key=key, tenant_id=tenant, name=name, **item))
        row.status = "diagnosed"
    _step(services, key, tenant, "PersistHypotheses", "rules, agent, and experiment diagnoses stored")
    return {"capsule_key": key, "status": "diagnosed"}


def decide(services: Services, key: str, tenant: str, *, approved: bool, by: str) -> dict:
    """A person approves or declines the run on the test team's simulator. Nothing is started from here."""
    with _session(services, tenant) as session:
        row, waiting = _waiting(session, key, tenant, "waiting_for_approval")
        waiting.status = "waiting_for_result" if approved else "declined"
        waiting.evidence = {"command": sil_simulator_command(_load(services, row))} if approved else None
        waiting.decided_by = by
    _step(services, key, tenant, "Approval", f"{by}: {'approved' if approved else 'declined'}")
    return get_capsule(services, key, tenant)  # type: ignore[return-value]


def add_result(services: Services, key: str, tenant: str, run: dict) -> dict:
    """Take the approved run back in and make the conclusion again. ValueError when it is another run."""
    with _session(services, tenant) as session:
        row, waiting = _waiting(session, key, tenant, "waiting_for_result")
        checked = check_sil_simulator_run(_load(services, row), run)
        waiting.status, waiting.evidence = checked["status"], checked["evidence"]
        session.flush()
        found = {e.name: {"status": e.status, "evidence": e.evidence} for e in session.query(ExperimentRecord).filter(ExperimentRecord.capsule_key == key)}
        conclusion = conclude(PairedResult.model_validate(row.result), {name: found[name] for name in EXPERIMENTS})
        old = session.query(DiagnosisRecord).filter(DiagnosisRecord.capsule_key == key, DiagnosisRecord.source == "experiments").one()
        meta = old.meta
        session.query(HypothesisRecord).filter(HypothesisRecord.diagnosis_id == old.id).delete()
        session.delete(old)
        session.flush()
        _save(session, row, "experiments", conclusion, meta=meta)
        status = waiting.status
    _step(services, key, tenant, "SilSimulatorResult", f"{status}, conclusion {conclusion.primary_layer}")
    return get_capsule(services, key, tenant)  # type: ignore[return-value]


def _waiting(session, key: str, tenant: str, status: str) -> tuple[CapsuleRecord, ExperimentRecord]:
    row = session.get(CapsuleRecord, key)
    if row is None or row.tenant_id != tenant:
        raise MissingCapsule(key)
    found = (
        session.query(ExperimentRecord)
        .filter(ExperimentRecord.capsule_key == key, ExperimentRecord.name == "sil_simulator_local")
        .with_for_update()
        .one_or_none()
    )
    if found is None or found.status != status:
        raise NotWaiting(f"sil_simulator_local is {found.status if found else 'not part of this capsule'}, not {status}")
    return row, found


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


# Audit steps a person has to see. The screen turns these into notifications.
EVENT_STEPS = ("PersistHypotheses", "Approval", "SilSimulatorResult")


def list_events(services: Services, tenant: str, *, after: int = 0, limit: int = 50) -> list[dict]:
    """Steps that hand the case to the other team, newest first. The stand-in for NotifyCollaborators."""
    from handoff.db import AuditRecord

    with _session(services, tenant) as session:
        rows = (
            session.query(AuditRecord, CapsuleRecord.scenario, CapsuleRecord.parameter_value, CapsuleRecord.seed)
            .join(CapsuleRecord, CapsuleRecord.capsule_key == AuditRecord.capsule_key)
            .filter(AuditRecord.tenant_id == tenant, AuditRecord.tool_name.in_(EVENT_STEPS), AuditRecord.id > after)
            .order_by(AuditRecord.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": row.id,
                "capsule_key": row.capsule_key,
                "step": row.tool_name,
                "reason": row.reason,
                "scenario": scenario,
                "parameter_value": value,
                "seed": seed,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row, scenario, value, seed in rows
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


def _save(session, row: CapsuleRecord, source: str, diagnosis: Diagnosis | None, *, task_id: str | None = None,
          meta: dict | None = None, stopped: str | None = None) -> None:
    existing = (
        session.query(DiagnosisRecord)
        .filter(DiagnosisRecord.capsule_key == row.capsule_key, DiagnosisRecord.source == source)
        .one_or_none()
    )
    if existing is not None:
        return
    record = DiagnosisRecord(
        capsule_key=row.capsule_key,
        tenant_id=row.tenant_id,
        source=source,
        primary_layer=diagnosis.primary_layer if diagnosis else "failed",
        summary=diagnosis.summary if diagnosis else stopped or "",
        task_id=task_id,
        meta=meta or {},
    )
    session.add(record)
    session.flush()
    for rank, hypothesis in enumerate(diagnosis.hypotheses if diagnosis else [], start=1):
        session.add(HypothesisRecord(
            diagnosis_id=record.id,
            capsule_key=row.capsule_key,
            tenant_id=row.tenant_id,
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
            "meta": diagnosis.meta or {},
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
        "title": row.manifest["scenario"]["title"] or row.scenario,
        "parameter": row.manifest["scenario"]["parameter"],
        "parameter_value": row.parameter_value,
        "seed": row.seed,
        "backend": row.backend,
        "result": row.result,
        "investigation": body.get("agent", {}).get("meta", {}).get("investigation"),
        "diagnoses": body,
        "experiments": {
            item.name: {"claim": EXPERIMENTS[item.name][1], "status": item.status, "evidence": item.evidence, "decided_by": item.decided_by}
            for item in session.query(ExperimentRecord).filter(ExperimentRecord.capsule_key == row.capsule_key).order_by(ExperimentRecord.id)
        },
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
        "title": view["title"],
        "parameter": view["parameter"],
        "verdicts": {mode: (row.result.get(mode) or {}).get("verdict") for mode in ("local", "sil")},
        "simulators": {mode: (row.result.get(mode) or {}).get("simulator") for mode in ("local", "sil")},
        "sil_simulator": (view["experiments"].get("sil_simulator_local") or {}).get("status"),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
