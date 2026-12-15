"""esmini job queue: a case version runs in esmini on the developer's own PC, started from the case page.

The developer presses "내 PC esmini로 돌리기" on the case page. The server queues a job with that version's
code (as is, or with the AI suggestion), and runner/esmini_runner.py on the developer's PC polls this API,
claims it, runs handoff.rerun_local --backend esmini under local conditions (ideal) and SIL conditions, and
uploads both results. The page then shows them next to the cloud SIL record: no zip, no terminal.

Same pattern and the same shared token (HANDOFF_RUNNER_TOKEN) as handoff.carla_jobs, but its own tables
and endpoints, so the CARLA runner never takes an esmini job and the other way around.
"""

from __future__ import annotations

import hmac
import os
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import DateTime, Float, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from handoff import db
from handoff.db import Base, _now

TOKEN_ENV = "HANDOFF_RUNNER_TOKEN"
ONLINE_S = 20
STALE_S = 180
LEVELS = ("local", "sil")
LEVEL_KO = {"local": "로컬 조건(이상적)", "sil": "SIL 조건(현실적)"}
STATES = {"queued": "대기", "running": "실행 중", "done": "완료", "failed": "실패"}


class EsminiJobRecord(Base):
    __tablename__ = "esmini_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    capsule_key: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[str] = mapped_column(String(16))
    variant: Mapped[str] = mapped_column(String(64), default="as_is")
    by: Mapped[str] = mapped_column(String(64))
    scenario: Mapped[str] = mapped_column(String(64))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    seed: Mapped[int] = mapped_column(Integer)
    code_sha: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), index=True, default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(Text, default="")
    runner_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EsminiRunnerRecord(Base):
    __tablename__ = "esmini_runners"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(128))
    info: Mapped[dict] = mapped_column(JSON, default=dict)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


db.RLS_TABLES = tuple(db.RLS_TABLES) + ("esmini_jobs", "esmini_runners")


class JobError(ValueError):
    pass


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    value = _utc(value)
    return value.isoformat() if value else None


def _session(services, tenant: str):
    session = services.sessions()
    session.info["tenant"] = tenant
    return session


def _log(row: EsminiJobRecord, text: str, *, who: str = "server") -> None:
    data = dict(row.data or {})
    log = list(data.get("log", []))
    if not log or log[-1]["text"] != text:
        log.append({"at": _now().isoformat(), "who": who, "text": text})
    data["log"] = log[-60:]
    row.data = data


# ---------------------------------------------------------------- queue

def enqueue(services, tenant: str, capsule_key: str, *, by: str, version: str | None = None, variant: str | None = None) -> dict:
    from handoff import localpkg, workflow

    case = workflow.get_capsule(services, capsule_key, tenant)
    if case is None or not case.get("flow"):
        raise JobError("케이스를 찾지 못했어요")
    try:
        code = localpkg.resolve(case["flow"], version, variant)
    except localpkg.PackageError as exc:
        raise JobError(str(exc)) from exc
    bundle = workflow.code_bundle(services, capsule_key, tenant, code["version"])
    recorded = (case.get("result") or {}).get("sil") or {}
    job_id = "ej_" + uuid.uuid4().hex[:12]
    session = _session(services, tenant)
    try:
        row = EsminiJobRecord(id=job_id, tenant_id=tenant, capsule_key=capsule_key, version=code["version"], variant=code["variant"], by=by,
                              scenario=bundle["scenario"], value=bundle["parameter_value"], seed=int(bundle["seed"]), code_sha=code["code_sha"],
                              state="queued", progress=0.0, message="내 PC 실행기를 기다리는 중",
                              data={"overrides": code["overrides"], "label": code["label"], "recorded": {k: recorded.get(k) for k in
                                    ("verdict", "simulator", "contact_s", "contact_speed_mps", "min_gap_m", "brake_request_s")}, "log": []})
        _log(row, f"esmini 작업 등록: {code['label']} · {bundle['scenario']} (값 {bundle['parameter_value']}, seed {bundle['seed']}) · 코드 {code['code_sha']}")
        session.add(row)
        session.commit()
        return view(row)
    finally:
        session.close()


def _expire(session, tenant: str) -> None:
    cutoff = _now() - timedelta(seconds=STALE_S)
    for row in session.scalars(select(EsminiJobRecord).where(EsminiJobRecord.tenant_id == tenant, EsminiJobRecord.state == "running")).all():
        if _utc(row.updated_at) < cutoff:
            row.state, row.finished_at, row.updated_at = "failed", _now(), _now()
            row.message = f"실행기 응답이 {STALE_S // 60}분 넘게 없어서 실패로 처리했어요 (실행기 연결이 끊겼을 수 있어요)"
            _log(row, row.message)


def claim(services, tenant: str, runner_id: str) -> dict | None:
    session = _session(services, tenant)
    try:
        _expire(session, tenant)
        query = (select(EsminiJobRecord).where(EsminiJobRecord.tenant_id == tenant, EsminiJobRecord.state == "queued")
                 .order_by(EsminiJobRecord.created_at).limit(1).with_for_update(skip_locked=True))
        row = session.scalars(query).first()
        if row is None:
            session.commit()
            return None
        row.state, row.runner_id, row.updated_at = "running", runner_id, _now()
        row.progress, row.message = 0.05, "내 PC 실행기가 작업을 가져갔어요"
        _log(row, f"실행기 {runner_id}가 작업을 가져감", who="runner")
        session.commit()
        bundle = {"capsule_key": row.capsule_key, "version": row.version, "code_sha": row.code_sha, "scenario": row.scenario,
                  "parameter_value": row.value, "seed": row.seed, "overrides": (row.data or {}).get("overrides", {})}
        return {"job": view(row), "bundle": bundle, "levels": list(LEVELS)}
    finally:
        session.close()


def _running(session, tenant: str, job_id: str, runner_id: str) -> EsminiJobRecord:
    row = session.get(EsminiJobRecord, job_id)
    if row is None or row.tenant_id != tenant:
        raise JobError("없는 작업이에요")
    if row.runner_id != runner_id:
        raise JobError("이 실행기가 가져간 작업이 아니에요")
    if row.state != "running":
        raise JobError(f"이미 끝난 작업이에요 ({STATES.get(row.state, row.state)})")
    return row


def heartbeat(services, tenant: str, runner_id: str, *, name: str, info: dict, job_id: str | None) -> dict:
    session = _session(services, tenant)
    try:
        row = session.get(EsminiRunnerRecord, runner_id)
        if row is None:
            row = EsminiRunnerRecord(id=runner_id, tenant_id=tenant, name=name[:128], info={})
            session.add(row)
        row.name, row.info, row.job_id, row.last_seen = name[:128], info, job_id, _now()
        if job_id:
            job = session.get(EsminiJobRecord, job_id)
            if job is not None and job.state == "running" and job.runner_id == runner_id:
                job.updated_at = _now()
        session.commit()
        return {"ok": True}
    finally:
        session.close()


def progress(services, tenant: str, job_id: str, runner_id: str, *, value: float, message: str) -> dict:
    session = _session(services, tenant)
    try:
        row = _running(session, tenant, job_id, runner_id)
        row.progress, row.message, row.updated_at = max(0.0, min(0.99, float(value))), message[:500], _now()
        _log(row, message[:500], who="runner")
        session.commit()
        return view(row)
    finally:
        session.close()


def fail(services, tenant: str, job_id: str, runner_id: str, reason: str) -> dict:
    session = _session(services, tenant)
    try:
        row = _running(session, tenant, job_id, runner_id)
        row.state, row.finished_at, row.updated_at = "failed", _now(), _now()
        row.message = reason[:1000] or "실패 (이유를 받지 못했어요)"
        _log(row, "실패: " + row.message, who="runner")
        session.commit()
        return view(row)
    finally:
        session.close()


def _check(job: dict, level: str, run: dict) -> None:
    tag = run.get("handoff_rerun") or {}
    if tag.get("code_sha") != job["code_sha"]:
        raise JobError(f"{LEVEL_KO[level]} 결과의 코드({tag.get('code_sha')})가 작업의 코드({job['code_sha']})와 달라요")
    if not str(run.get("simulator", "")).startswith("esmini"):
        raise JobError(f"{LEVEL_KO[level]} 결과가 esmini 결과가 아니에요 ({run.get('simulator')})")
    if run.get("scenario") != job["scenario"] or int(run.get("seed", -1)) != job["seed"]:
        raise JobError(f"{LEVEL_KO[level]} 결과의 장면·seed가 작업과 달라요")


def complete(services, tenant: str, job_id: str, runner_id: str, runs: dict, info: dict | None = None) -> dict:
    """The runner's results: {"local": run, "sil": run}, each rerun_local --backend esmini JSON."""
    from handoff.carla_jobs import summarize

    session = _session(services, tenant)
    try:
        job = view(_running(session, tenant, job_id, runner_id))
    finally:
        session.close()
    try:
        missing = [lv for lv in LEVELS if lv not in runs]
        if missing:
            raise JobError("결과가 빠졌어요: " + ", ".join(LEVEL_KO[m] for m in missing))
        for level in LEVELS:
            _check(job, level, runs[level])
    except JobError as exc:
        return fail(services, tenant, job_id, runner_id, f"결과를 받을 수 없어요: {exc}")
    results = {level: summarize(runs[level]) for level in LEVELS}
    lines = analysis(job, results, info or {})
    session = _session(services, tenant)
    try:
        row = session.get(EsminiJobRecord, job_id)
        data = dict(row.data or {})
        data.update(results=results, analysis=lines, machine=info or {})
        row.data = data
        row.state, row.progress, row.finished_at, row.updated_at = "done", 1.0, _now(), _now()
        sil = results["sil"]
        row.message = (f"완료: SIL 조건 FAIL · {sil['contact_s']}초 충돌 (내 PC에서 재현됨)" if sil["verdict"] == "FAIL"
                       else f"완료: SIL 조건 PASS · 최소 간격 {sil['min_gap_m']} m")
        _log(row, row.message)
        session.commit()
        return view(row)
    finally:
        session.close()


def _said(r: dict) -> str:
    return f"FAIL {r['contact_s']}초 충돌" if r["verdict"] == "FAIL" else f"PASS 최소 간격 {r['min_gap_m']} m"


def analysis(job: dict, results: dict, info: dict) -> list[str]:
    local, sil, recorded = results["local"], results["sil"], job.get("recorded") or {}
    where = info.get("host") or "내 PC"
    out = [f"{where} esmini {info.get('esmini', '')} · {job['scenario']} 값 {job['value']} · seed {job['seed']} · {job.get('label') or job['version']}".replace("  ", " "),
           f"{LEVEL_KO['local']}: {_said(local)}",
           f"{LEVEL_KO['sil']}: {_said(sil)}"]
    if recorded.get("verdict"):
        line = f"클라우드 SIL 기록({recorded.get('simulator') or 'SIL'}): {_said(recorded)}"
        if sil["verdict"] == recorded["verdict"] == "FAIL" and sil.get("contact_s") is not None and recorded.get("contact_s") is not None:
            line += f" → 내 PC 충돌 시각과 {sil['contact_s'] - recorded['contact_s']:+.3f}초 차이"
        out.append(line)
    if local["verdict"] == "PASS" and sil["verdict"] == "FAIL":
        out.append("같은 코드가 로컬 조건에선 통과하고 SIL 조건에선 부딪혀요. 클라우드에서만 나던 실패가 내 PC에서 다시 일어났어요")
    elif sil["verdict"] == "PASS":
        out.append("SIL 조건에서도 통과해요. 이 코드로 테스트팀 재실행을 요청할 수 있어요")
    return out


# ---------------------------------------------------------------- what the page reads

def view(row: EsminiJobRecord) -> dict:
    d = row.data or {}
    created, finished = _utc(row.created_at), _utc(row.finished_at)
    return {"id": row.id, "capsule_key": row.capsule_key, "version": row.version, "variant": row.variant, "label": d.get("label"), "by": row.by,
            "scenario": row.scenario, "value": row.value, "seed": row.seed, "code_sha": row.code_sha, "state": row.state,
            "state_label": STATES.get(row.state, row.state), "progress": round(row.progress or 0.0, 3), "message": row.message,
            "runner_id": row.runner_id, "created_at": _iso(created), "finished_at": _iso(finished),
            "total_s": round((finished - created).total_seconds(), 1) if finished and created else None,
            "results": d.get("results"), "recorded": d.get("recorded"), "analysis": d.get("analysis") or [], "log": d.get("log") or [],
            "machine": d.get("machine") or {}}


def status(services, tenant: str, *, capsule_key: str | None = None, limit: int = 6) -> dict:
    session = _session(services, tenant)
    try:
        _expire(session, tenant)
        session.commit()
        query = select(EsminiJobRecord).where(EsminiJobRecord.tenant_id == tenant)
        if capsule_key:
            query = query.where(EsminiJobRecord.capsule_key == capsule_key)
        rows = session.scalars(query.order_by(EsminiJobRecord.created_at.desc()).limit(limit)).all()
        last = session.scalars(select(EsminiRunnerRecord).where(EsminiRunnerRecord.tenant_id == tenant)
                               .order_by(EsminiRunnerRecord.last_seen.desc()).limit(1)).first()
        runner = None
        if last is not None:
            age = (_now() - _utc(last.last_seen)).total_seconds()
            runner = {"id": last.id, "name": last.name, "info": last.info, "job_id": last.job_id, "age_s": round(age, 1), "online": age <= ONLINE_S}
        return {"token_configured": bool(os.environ.get(TOKEN_ENV)), "runner": runner, "online": bool(runner and runner["online"]),
                "jobs": [view(r) for r in rows]}
    finally:
        session.close()


# ---------------------------------------------------------------- HTTP

from pydantic import BaseModel, Field  # noqa: E402


class Runner(BaseModel):
    runner_id: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=128)
    info: dict = Field(default_factory=dict)
    job_id: str | None = None


class Progress(BaseModel):
    runner_id: str
    progress: float
    message: str = Field(max_length=500)


class Failure(BaseModel):
    runner_id: str
    reason: str = Field(max_length=2000)


class Result(BaseModel):
    runner_id: str
    runs: dict
    info: dict = Field(default_factory=dict)


class Start(BaseModel):
    by: str = Field(min_length=1, max_length=64)
    version: str | None = None
    variant: str | None = None


def router(services):
    from fastapi import APIRouter, Header, HTTPException

    api = APIRouter()

    def tenant_of(x_tenant: str | None) -> str:
        return x_tenant or services.settings.tenant

    def check(authorization: str | None) -> None:
        token = os.environ.get(TOKEN_ENV, "")
        if not token:
            raise HTTPException(status_code=503, detail="이 서버에는 실행기 토큰(HANDOFF_RUNNER_TOKEN)이 설정되지 않았어요")
        given = (authorization or "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="실행기 토큰이 맞지 않아요")

    def guard(fn):
        try:
            return fn()
        except JobError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/v1/esmini-runner/heartbeat")
    def runner_heartbeat(body: Runner, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return heartbeat(services, tenant_of(x_tenant), body.runner_id, name=body.name or body.runner_id, info=body.info, job_id=body.job_id)

    @api.post("/v1/esmini-runner/claim")
    def runner_claim(body: Runner, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        tenant = tenant_of(x_tenant)
        heartbeat(services, tenant, body.runner_id, name=body.name or body.runner_id, info=body.info, job_id=None)
        return {"claimed": claim(services, tenant, body.runner_id)}

    @api.post("/v1/esmini-runner/jobs/{job_id}/progress")
    def runner_progress(job_id: str, body: Progress, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return guard(lambda: progress(services, tenant_of(x_tenant), job_id, body.runner_id, value=body.progress, message=body.message))

    @api.post("/v1/esmini-runner/jobs/{job_id}/fail")
    def runner_fail(job_id: str, body: Failure, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return guard(lambda: fail(services, tenant_of(x_tenant), job_id, body.runner_id, body.reason))

    @api.post("/v1/esmini-runner/jobs/{job_id}/result")
    def runner_result(job_id: str, body: Result, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return guard(lambda: complete(services, tenant_of(x_tenant), job_id, body.runner_id, body.runs, body.info))

    @api.get("/v1/esmini/status")
    def esmini_status(capsule_key: str | None = None, x_tenant: str | None = Header(default=None)) -> dict:
        return status(services, tenant_of(x_tenant), capsule_key=capsule_key)

    @api.post("/v1/capsules/{capsule_key}/esmini-jobs")
    def esmini_start(capsule_key: str, body: Start, x_tenant: str | None = Header(default=None)) -> dict:
        return guard(lambda: enqueue(services, tenant_of(x_tenant), capsule_key, by=body.by, version=body.version, variant=body.variant))

    return api
