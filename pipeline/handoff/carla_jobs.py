"""CARLA job queue: the server hands real CARLA runs to a runner process.

Today the runner is the test team's PC (GPU, CARLA 0.9.16): runner/carla_runner.py polls this API,
claims a job, runs that code with handoff.rerun_local --backend carla (which films the run) and
uploads the result JSON and MP4. A Linux GPU EC2 later runs the same runner unchanged.

Jobs come from two places:
* 코드 인계 (stage 1): the development team uploads a .py/.ipynb for a scene (POST /v1/handovers).
* a new case version (send_version / upload at stage 4): that version goes to CARLA too.

The runner endpoints need the shared token HANDOFF_RUNNER_TOKEN (env; Secrets Manager on AWS).
Without it they answer 503, so an unconfigured server never accepts runner traffic.
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import DateTime, Float, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from handoff import db
from handoff.db import Base, _now

TOKEN_ENV = "HANDOFF_RUNNER_TOKEN"
ONLINE_S = 20  # a runner is "connected" when its last heartbeat is newer than this
STALE_S = 180  # a running job with no word from its runner for this long has failed
RUNNER_LABEL = "CARLA 실행기: 사내 PC (GPU) · AWS GPU 서버 승인 후 이전 예정"
STATES = {"queued": "대기", "running": "실행 중", "done": "완료", "failed": "실패"}


class CarlaJobRecord(Base):
    __tablename__ = "carla_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    origin: Mapped[str] = mapped_column(String(16))  # handover | version
    capsule_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    by: Mapped[str] = mapped_column(String(64))
    scenario: Mapped[str] = mapped_column(String(64))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    seed: Mapped[int] = mapped_column(Integer)
    level: Mapped[str] = mapped_column(String(16), default="sil")
    code_sha: Mapped[str] = mapped_column(String(16), index=True)
    state: Mapped[str] = mapped_column(String(16), index=True, default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(Text, default="")
    runner_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CarlaRunnerRecord(Base):
    __tablename__ = "carla_runners"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(128))
    info: Mapped[dict] = mapped_column(JSON, default=dict)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


db.RLS_TABLES = tuple(db.RLS_TABLES) + ("carla_jobs", "carla_runners")


class JobError(ValueError):
    """A runner call that does not fit the job (unknown job, wrong runner, wrong state, wrong code)."""


# ---------------------------------------------------------------- helpers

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


def _log(row: CarlaJobRecord, text: str, *, who: str = "server") -> None:
    data = dict(row.data or {})
    log = list(data.get("log", []))
    if not log or log[-1]["text"] != text:
        log.append({"at": _now().isoformat(), "who": who, "text": text})
    data["log"] = log[-80:]
    row.data = data


def _platform_path() -> None:
    import sys

    from handoff import sandbox

    if str(sandbox.PLATFORM) not in sys.path:
        sys.path.insert(0, str(sandbox.PLATFORM))


def expected_frames(scenario: str, value) -> int:
    """Camera frames record_carla writes: one per tick plus its tail ticks (for the runner's progress bar)."""
    from handoff.xsim import service as xsim

    if xsim.S.is_xsim(scenario):
        return xsim.expected_frames(scenario, value)
    _platform_path()
    from fidelity.scenarios import DT_S, build

    from handoff.record_carla import TAIL_TICKS

    return round(build(scenario, value).duration_s / DT_S) + TAIL_TICKS


def baseline_sha() -> str:
    from handoff import codeflow

    return codeflow.digest(json.dumps({}))


# ---------------------------------------------------------------- queue

def enqueue(services, tenant: str, *, origin: str, scenario: str, value, seed: int, overrides: dict[str, str], by: str,
            capsule_key: str | None = None, version: str | None = None, extra: dict | None = None) -> dict:
    from handoff import codeflow

    sha = codeflow.digest(json.dumps(overrides, sort_keys=True))
    job_id = "cj_" + uuid.uuid4().hex[:12]
    session = _session(services, tenant)
    try:
        row = CarlaJobRecord(id=job_id, tenant_id=tenant, origin=origin, capsule_key=capsule_key, version=version, by=by, scenario=scenario,
                             value=None if value is None else float(value), seed=int(seed), level="sil", code_sha=sha, state="queued",
                             progress=0.0, message="실행기를 기다리는 중", data={"overrides": overrides, **(extra or {}), "log": []})
        what = f"{capsule_key} {version}" if capsule_key else (extra or {}).get("filename", "코드")
        _log(row, f"CARLA 작업 등록: {scenario} (값 {value}, seed {seed}) · {what} · 코드 {sha}")
        session.add(row)
        session.commit()
        return view(row)
    finally:
        session.close()


def cancel_queued(services, tenant: str, job_id: str, why: str) -> bool:
    """A job nobody has claimed yet is closed as failed so the runner never takes it. A running job is left alone."""
    session = _session(services, tenant)
    try:
        row = session.get(CarlaJobRecord, job_id)
        if row is None or row.tenant_id != tenant or row.state != "queued":
            return False
        row.state, row.finished_at, row.updated_at, row.message = "failed", _now(), _now(), why
        _log(row, why, who="server")
        session.commit()
        return True
    finally:
        session.close()


def enqueue_version(services, key: str, tenant: str, version: str, by: str) -> dict | None:
    """A new case version also goes to the CARLA runner (stage 5 then gets a real CARLA rerun)."""
    from handoff import codeflow
    from handoff.db import CapsuleRecord, CaseFlowRecord

    session = _session(services, tenant)
    try:
        row, record = session.get(CapsuleRecord, key), session.get(CaseFlowRecord, key)
        if row is None or record is None:
            return None
        data = record.data
        scenario = row.manifest["scenario"]
        value, seed = scenario.get("parameter_value"), int(row.manifest.get("seed", 0))
    finally:
        session.close()
    from handoff.workflow import run_overrides

    return enqueue(services, tenant, origin="version", scenario=scenario["key"], value=value, seed=seed,
                   overrides=run_overrides(services, tenant, key, data, version), by=by, capsule_key=key, version=version,
                   extra={"filename": f"{version} 코드"})


def handover(services, tenant: str, *, by: str, record_path: Path, filename: str, content: str) -> dict:
    """코드 인계: the development team's code for a recorded scene. Mapped onto the package, predicted in the Python world, queued for CARLA."""
    from handoff import codeflow, upload
    from handoff.reproduction import own_local_run
    from handoff.sandbox import run_in_process

    name, kind, chunks = upload.read_upload(filename, content)
    base = codeflow.base_sources()
    merged, mapping = upload.map_upload(name, kind, chunks, base)
    overrides = codeflow.overrides_with(merged, {})
    record = json.loads(record_path.read_text(encoding="utf-8"))
    _platform_path()
    _, value = own_local_run(record, "python")
    seed = int(record.get("seed", 0))
    changed = [{"path": p, "constants": upload.constants_changed(base[p], merged[p]), "symbols": upload.changed_symbols(base[p], merged[p]),
                "diff": codeflow.unified(p, base[p], merged[p])} for p in overrides]
    job = {"id": "sil", "scenario": record["scenario"], "value": value, "seed": seed, "realism": "sil", "backend": "python"}
    [out] = run_in_process(overrides, [job])
    predicted = {k: out["result"].get(k) for k in ("verdict", "contact_s", "contact_speed_mps", "min_gap_m", "brake_request_s")} if out["ok"] else None
    return enqueue(services, tenant, origin="handover", scenario=record["scenario"], value=value, seed=seed, overrides=overrides, by=by,
                   extra={"filename": name, "kind": kind, "mapping": mapping, "changed": changed, "predicted": predicted,
                          "record": record_path.name, "baseline": not overrides})


def _expire(session, tenant: str) -> None:
    cutoff = _now() - timedelta(seconds=STALE_S)
    for row in session.scalars(select(CarlaJobRecord).where(CarlaJobRecord.tenant_id == tenant, CarlaJobRecord.state == "running")).all():
        if _utc(row.updated_at) < cutoff:
            row.state, row.finished_at, row.updated_at = "failed", _now(), _now()
            row.message = f"실행기 응답이 {STALE_S // 60}분 넘게 없어서 실패로 처리했어요 (실행기 연결이 끊겼을 수 있어요)"
            _log(row, row.message)


def claim(services, tenant: str, runner_id: str) -> dict | None:
    session = _session(services, tenant)
    try:
        _expire(session, tenant)
        query = (select(CarlaJobRecord).where(CarlaJobRecord.tenant_id == tenant, CarlaJobRecord.state == "queued")
                 .order_by(CarlaJobRecord.created_at).limit(1).with_for_update(skip_locked=True))
        row = session.scalars(query).first()
        if row is None:
            session.commit()
            return None
        row.state, row.runner_id, row.claimed_at, row.updated_at = "running", runner_id, _now(), _now()
        row.progress, row.message = 0.02, "실행기가 작업을 가져갔어요"
        _log(row, f"실행기 {runner_id}가 작업을 가져감", who="runner")
        session.commit()
        bundle = {"capsule_key": row.capsule_key, "version": row.version, "code_sha": row.code_sha, "scenario": row.scenario,
                  "parameter_value": row.value, "seed": row.seed, "overrides": row.data.get("overrides", {})}
        from handoff.xsim import service as xsim

        if xsim.S.is_xsim(row.scenario):
            bundle.update(repeats=int(row.data.get("repeats") or xsim.JOB_REPEATS.get(row.scenario, 1)), label=row.data.get("filename") or row.version or "")
        return {"job": view(row), "bundle": bundle, "level": row.level, "expected_frames": expected_frames(row.scenario, row.value)}
    finally:
        session.close()


def _running(session, tenant: str, job_id: str, runner_id: str) -> CarlaJobRecord:
    row = session.get(CarlaJobRecord, job_id)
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
        row = session.get(CarlaRunnerRecord, runner_id)
        if row is None:
            row = CarlaRunnerRecord(id=runner_id, tenant_id=tenant, name=name[:128], info={})
            session.add(row)
        row.name, row.info, row.job_id, row.last_seen = name[:128], info, job_id, _now()
        if job_id:
            job = session.get(CarlaJobRecord, job_id)
            if job is not None and job.state == "running" and job.runner_id == runner_id:
                job.updated_at = _now()
        session.commit()
        return {"ok": True}
    finally:
        session.close()


def progress(services, tenant: str, job_id: str, runner_id: str, *, value: float, message: str, log: bool = True) -> dict:
    session = _session(services, tenant)
    try:
        row = _running(session, tenant, job_id, runner_id)
        row.progress, row.message, row.updated_at = max(0.0, min(0.99, float(value))), message[:500], _now()
        if log:
            _log(row, message[:500], who="runner")
        session.commit()
        return view(row)
    finally:
        session.close()


def fail(services, tenant: str, job_id: str, runner_id: str, reason: str) -> dict:
    session = _session(services, tenant)
    try:
        row = _running(session, tenant, job_id, runner_id)
        row.state, row.finished_at, row.updated_at, row.message = "failed", _now(), _now(), reason[:1000] or "실패 (이유를 받지 못했어요)"
        _log(row, "실패: " + row.message, who="runner")
        session.commit()
        return view(row)
    finally:
        session.close()


def handover_xsim(services, tenant: str, *, by: str, key: str, filename: str, content: str) -> dict:
    """코드 인계 for a cross-simulator scenario (handoff.xsim): the controller file is the whole code."""
    from handoff.xsim import service as xsim

    _, _, source = xsim.read_controller("controller.py", content)
    extra = xsim.handover_extra(key, filename, "zip", source)
    extra["title"] = xsim.S.build(key, None).title
    return enqueue(services, tenant, origin="handover", scenario=key, value=xsim.S.DEFAULT_VALUE.get(key), seed=0,
                   overrides={xsim.path_of(key): source}, by=by, extra=extra)


def complete(services, tenant: str, job_id: str, runner_id: str, run: dict) -> dict:
    """The runner's result: rerun_local's JSON with the MP4 inside (handoff_video). Checked against the job's code."""
    from handoff import videos

    session = _session(services, tenant)
    try:
        row = _running(session, tenant, job_id, runner_id)
        job = view(row)
    finally:
        session.close()
    clip = run.pop("handoff_video", None)
    tag = run.get("handoff_rerun") or {}
    try:
        if not clip:
            raise JobError("결과에 영상이 없어요 (rerun_local --backend carla가 녹화해야 해요)")
        meta = clip.get("meta") or {}
        if meta.get("code_sha") != job["code_sha"] or tag.get("code_sha") != job["code_sha"]:
            raise JobError(f"결과의 코드({meta.get('code_sha')})가 작업의 코드({job['code_sha']})와 달라요")
        if not str(run.get("simulator", "")).startswith("carla"):
            raise JobError(f"CARLA 결과가 아니에요 ({run.get('simulator')})")
        if run.get("scenario") != job["scenario"] or int(run.get("seed", -1)) != job["seed"]:
            raise JobError("결과의 장면·seed가 작업과 달라요")
        mp4 = base64.b64decode(clip["mp4_base64"])
        if not run.get("recording") and isinstance(clip.get("recording"), dict):
            run["recording"] = clip["recording"]  # rerun_local keeps the CARLA server/town/wall time next to the clip
    except (JobError, KeyError, ValueError) as exc:
        return fail(services, tenant, job_id, runner_id, f"결과를 받을 수 없어요: {exc}")
    video, case_note = None, None
    if job["capsule_key"]:
        video, case_note = _into_case(services, tenant, job, run, clip)
    if video is None:
        video = videos.save(services, tenant, mp4=mp4, meta=meta, run=run, source="carla_runner",
                            capsule_key=job["capsule_key"], version=job["version"])
    services.objects.put_bytes(f"{tenant}/carla_jobs/{job_id}/run.json", json.dumps(run).encode(), "application/json")
    from handoff.simadapters import registry

    carla = registry.get("carla")
    result = carla.result.summarize(run)  # = summarize(run), the job panel's numbers unchanged
    xs = None
    from handoff.xsim import service as xsim

    local_video = None
    if xsim.S.is_xsim(job["scenario"]):
        lines, xs = analysis(job, run, result), xsim.details(run)
        try:  # the local side's video next to CARLA's: same code in the local Python world, drawn from its trajectory
            local_video = xsim.local_video(services, tenant, {**job, "overrides": _overrides(services, tenant, job_id)})
        except Exception as exc:  # a video never fails the job
            local_video = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    else:
        lines = analysis(job, run, result)
    session = _session(services, tenant)
    try:
        row = session.get(CarlaJobRecord, job_id)
        data = dict(row.data or {})
        data.update(result=result, analysis=lines, video=_video_brief(video),
                    wall_s=(run.get("recording") or {}).get("wall_s"), server_version=(run.get("recording") or {}).get("server_version"),
                    town=(run.get("recording") or {}).get("town"), case_note=case_note,
                    adapter=carla.stamp(str(run.get("simulator") or "")).model_dump(), details=xs,
                    local_video=_video_brief(local_video))
        row.data = data
        row.state, row.progress, row.finished_at, row.updated_at = "done", 1.0, _now(), _now()
        row.message = (f"완료: FAIL · {result['contact_s']}초 충돌" if result["verdict"] == "FAIL" else f"완료: PASS · 최소 간격 {result['min_gap_m']} m")
        if xs and xs.get("repeats"):
            rp = xs["repeats"]
            row.message += f" · 반복 {rp['n']}번 중 FAIL {rp['fail']}번 (판정 불일치율 {round(100 * rp['disagreement_rate'], 1)}%)"
        _log(row, row.message + (f" · {case_note}" if case_note else ""), who="server")
        session.commit()
        return view(row)
    finally:
        session.close()


def _into_case(services, tenant: str, job: dict, run: dict, clip: dict) -> tuple[dict | None, str | None]:
    """A version job whose case waits at 재실행 for that version: the CARLA result is that rerun (same checks as the stage-5 upload)."""
    from handoff import videos, workflow

    if job.get("origin") == "capsule_run":  # the developer's own run of the capsule: shown with the case, never counted as the test team's rerun
        return None, f"개발팀 캡슐 실행 ({job['version']}) · 케이스 단계는 그대로예요"
    if job.get("origin") == "sweep":  # one point of the test team's boundary search: part of the draft capsule, not a rerun of a version
        return None, f"경계 탐색의 한 점 ({job['version']}) · 케이스 단계는 그대로예요"
    try:
        case = workflow.get_capsule(services, job["capsule_key"], tenant) or {}
        flow = case.get("flow") or {}
        if flow.get("state") != "rerun" or flow.get("current") != job["version"]:
            return None, f"케이스가 {job['version']} 재실행 단계가 아니라서 영상과 결과만 붙였어요"
        workflow.add_carla_rerun(services, job["capsule_key"], tenant, {**run, "handoff_video": clip}, by="CARLA 실행기")
        found = videos.lookup(services, tenant, job["scenario"], job["value"], job["seed"], "sil", "carla", job["code_sha"])
        return found, f"케이스 {job['version']} 재실행 결과로 반영했어요"
    except Exception as exc:  # the job still completes with its video
        return None, f"케이스에 반영하지 못했어요: {exc}"


def _overrides(services, tenant: str, job_id: str) -> dict:
    session = _session(services, tenant)
    try:
        row = session.get(CarlaJobRecord, job_id)
        return dict((row.data or {}).get("overrides") or {}) if row is not None else {}
    finally:
        session.close()


def _video_brief(video: dict | None) -> dict | None:
    if not video:
        return None
    if video.get("error"):
        return {"error": video["error"]}
    return {k: video.get(k) for k in ("id", "url", "simulator", "simulator_label", "duration_s", "bytes", "object_key", "t0", "verdict", "contact_s", "min_gap_m",
                                      "brake_request_s", "source", "source_label", "how", "level", "settings_label")}


# ---------------------------------------------------------------- what the test team reads

def summarize(run: dict) -> dict:
    ticks = run.get("ticks") or []
    contact = run.get("contact_s")
    ttc = None
    for tick in ticks:
        if contact is not None and tick["t"] >= contact:
            break
        for car in tick.get("cars", {}).values():
            closing = tick.get("ego_speed", 0.0) - car.get("speed", 0.0)
            if abs(car.get("lateral", 9)) < 1.8 and car.get("gap", -1) > 0 and closing > 0.1:
                value = car["gap"] / closing
                ttc = value if ttc is None else min(ttc, value)
    return {"verdict": run.get("verdict"), "contact_s": contact, "contact_speed_mps": run.get("contact_speed_mps"), "min_gap_m": run.get("min_gap_m"),
            "min_ttc_s": None if ttc is None else round(ttc, 2), "brake_request_s": run.get("brake_request_s"), "simulator": run.get("simulator"),
            "phantom_brake": bool(run.get("phantom_brake")), "ticks": len(ticks)}


def analysis(job: dict, run: dict, r: dict) -> list[str]:
    from handoff import codeflow, upload

    rec = run.get("recording") or {}
    real = run.get("realism") if isinstance(run.get("realism"), dict) else {}
    cond = (f"SIL 조건({real['road']}, 동기 모드 dt {real.get('dt')} s)" if real.get("road") else "SIL 조건(라이다 10 Hz, 가림, 제동 지연, 젖은 노면)")
    out = [f"실제 CARLA {rec.get('server_version', '')} {str(rec.get('town', '')).split('/')[-1]} · {cond} · "
           f"{job['scenario']} 값 {job['value']} · seed {job['seed']} · 시뮬레이션 {r['ticks']}틱"]
    if r["verdict"] == "FAIL":
        out.append(f"판정 FAIL: {r['contact_s']}초에 충돌 (충돌 순간 상대속도 {r['contact_speed_mps']} m/s)")
    else:
        out.append(f"판정 PASS: 끝까지 부딪히지 않음 · 최소 간격 {r['min_gap_m']} m")
    if r["min_ttc_s"] is not None:
        out.append(f"최소 TTC {r['min_ttc_s']}초 (내 차로 안의 차 기준, 충돌 전까지)")
    sources = codeflow.base_sources()
    sources.update(job.get("overrides") or {})
    from handoff.xsim.scenarios import is_xsim

    if not is_xsim(job["scenario"]):  # timing lines read the repository stack; a zip brings its own controller
        out += upload.timing(run.get("ticks") or [], codeflow.kpi(run), sources[codeflow.STACK])
    changes = [f"{c['path'].split('/')[-1]} {k['name']} {k['from']} → {k['to']}" for c in job.get("changed") or [] for k in c["constants"]]
    if job.get("origin") == "version":
        out.append(f"코드: 케이스 {job['version']} (코드 {job['code_sha']})")
    elif job.get("baseline", not job.get("overrides")):
        out.append(f"코드: 기준 코드(v1)와 같음 (코드 {job['code_sha']})")
    else:
        out.append("코드: " + (", ".join(changes) if changes else "함수 본문이 바뀜") + f" (코드 {job['code_sha']})")
    p = job.get("predicted")
    if p:
        said = f"FAIL {p['contact_s']}초 충돌" if p["verdict"] == "FAIL" else f"PASS 최소 간격 {p['min_gap_m']} m"
        real = f"FAIL {r['contact_s']}초 충돌" if r["verdict"] == "FAIL" else f"PASS 최소 간격 {r['min_gap_m']} m"
        same = "같은 판정이에요" if p["verdict"] == r["verdict"] else "판정이 달라요. 실제 CARLA 결과가 우선이에요"
        out.append(f"서버 Python 월드 예측: {said} → 실제 CARLA: {real} ({same})")
    if r["verdict"] == "FAIL" and job.get("origin") == "handover":
        out.append("다음: '케이스로 열기'를 누르면 이 CARLA 실행으로 케이스가 열리고 AI 분석(3단계)이 시작돼요" if job.get("baseline")
                   else "다음: 개발팀이 고쳐서 다시 인계하면 같은 장면으로 다시 돌려요")
    return out


def view(row: CarlaJobRecord) -> dict:
    d = row.data or {}
    created, finished = _utc(row.created_at), _utc(row.finished_at)
    return {"id": row.id, "origin": row.origin, "capsule_key": row.capsule_key, "version": row.version, "by": row.by, "scenario": row.scenario,
            "value": row.value, "seed": row.seed, "level": row.level, "code_sha": row.code_sha, "state": row.state, "state_label": STATES.get(row.state, row.state),
            "progress": round(row.progress or 0.0, 3), "message": row.message, "runner_id": row.runner_id,
            "created_at": _iso(created), "claimed_at": _iso(row.claimed_at), "finished_at": _iso(finished),
            "total_s": round((finished - created).total_seconds(), 1) if finished and created else None,
            "filename": d.get("filename"), "kind": d.get("kind"), "changed": d.get("changed") or [], "mapping": d.get("mapping") or [],
            "predicted": d.get("predicted"), "baseline": d.get("baseline", not d.get("overrides")), "result": d.get("result"),
            "analysis": d.get("analysis") or [], "video": d.get("video"), "log": d.get("log") or [], "case_key": d.get("case_key"),
            "case_note": d.get("case_note"), "wall_s": d.get("wall_s"), "server_version": d.get("server_version"), "town": d.get("town"),
            "overrides": d.get("overrides") or {}, "adapter": d.get("adapter"), "xsim_key": d.get("xsim_key"), "title": d.get("title"), "details": d.get("details"),
            "local_package": d.get("local_package"), "local_video": d.get("local_video")}


def status(services, tenant: str, *, capsule_key: str | None = None, limit: int = 12, origin: str | None = None) -> dict:
    """Runner state and recent jobs. Boundary-search points (origin "sweep") are not in the main list; ask for them with origin="sweep"."""
    session = _session(services, tenant)
    try:
        _expire(session, tenant)
        session.commit()
        query = select(CarlaJobRecord).where(CarlaJobRecord.tenant_id == tenant)
        if capsule_key:
            query = query.where(CarlaJobRecord.capsule_key == capsule_key)
        query = query.where(CarlaJobRecord.origin == origin) if origin else query.where(CarlaJobRecord.origin != "sweep")
        rows = session.scalars(query.order_by(CarlaJobRecord.created_at.desc()).limit(limit)).all()
        runners = session.scalars(select(CarlaRunnerRecord).where(CarlaRunnerRecord.tenant_id == tenant)
                                  .order_by(CarlaRunnerRecord.last_seen.desc())).all()
        now = _now()
        runner = None
        if runners:
            r = runners[0]
            age = (now - _utc(r.last_seen)).total_seconds()
            runner = {"id": r.id, "name": r.name, "info": r.info, "job_id": r.job_id, "last_seen": _iso(r.last_seen), "age_s": round(age, 1),
                      "online": age <= ONLINE_S}
        jobs = []
        for row in rows:
            item = view(row)
            item.pop("overrides", None)
            jobs.append(item)
        return {"label": RUNNER_LABEL, "token_configured": bool(os.environ.get(TOKEN_ENV)), "runner": runner, "online": bool(runner and runner["online"]),
                "queued": sum(1 for j in jobs if j["state"] == "queued"), "jobs": jobs}
    finally:
        session.close()


def get_job(services, tenant: str, job_id: str) -> dict | None:
    session = _session(services, tenant)
    try:
        row = session.get(CarlaJobRecord, job_id)
        return view(row) if row is not None and row.tenant_id == tenant else None
    finally:
        session.close()


def open_case(services, tenant: str, job_id: str, *, by: str = "테스트팀") -> dict:
    """A handover run that failed in CARLA becomes a case, like a SIL run pulled from SIMPHERA (then AI analysis)."""
    from handoff.convert import capsule_from_sil_run
    from handoff.workflow import submit

    job = get_job(services, tenant, job_id)
    if job is None:
        raise JobError("없는 작업이에요")
    if job["state"] != "done" or (job["result"] or {}).get("verdict") != "FAIL":
        raise JobError("CARLA에서 FAIL한 실행만 케이스로 열 수 있어요")
    if not job["baseline"]:
        raise JobError("케이스는 저장소 기준 코드(v1)로 돌린 실행만 열 수 있어요. 바뀐 코드는 케이스 안에서 새 버전으로 보내 주세요")
    if job["case_key"]:
        from handoff.workflow import start_draft

        start_draft(services, job["case_key"], tenant, by=by)
        return {"capsule_key": job["case_key"], "status": "exists"}
    from handoff.xsim.scenarios import is_xsim

    xsim_scene = is_xsim(job["scenario"])
    run = json.loads(services.objects.get_bytes(f"{tenant}/carla_jobs/{job_id}/run.json"))
    run.pop("handoff_rerun", None)
    with tempfile.TemporaryDirectory(prefix="handover-") as tmp:
        path = Path(tmp) / f"handover_{job_id}.json"
        path.write_text(json.dumps(run), encoding="utf-8")
        local = None
        if xsim_scene:  # the zip brought its own scene and code: its local run is that code in the local world
            from handoff.xsim import service as xsim

            local = xsim.local_run(job)
        accepted = submit(services, capsule_from_sil_run(path, tenant_id=tenant, local_run=local))
    session = _session(services, tenant)
    try:
        row = session.get(CarlaJobRecord, job_id)
        data = dict(row.data or {})
        data["case_key"] = accepted["capsule_key"]
        if xsim_scene:  # the case's local package is built from this CARLA run (handoff.xsim.package)
            from handoff.xsim import service as xsim

            xsim.capsule(services, tenant, job)
            services.objects.put_bytes(f"{tenant}/cases/{accepted['capsule_key']}/scene_package.json", json.dumps({"job_id": job_id}).encode(), "application/json")
        row.data = data
        _log(row, f"케이스로 열었어요: {accepted['capsule_key']} (AI 분석 시작 · 테스트팀이 캡슐을 확인하고 전송하면 개발팀에 가요)")
        session.commit()
    finally:
        session.close()
    # also when the same failure already had a case (same scene, value, seed, code -> same key): it must not skip the draft
    from handoff.workflow import start_draft

    start_draft(services, accepted["capsule_key"], tenant, by=by)
    return accepted


def ensure_local_video(services, tenant: str, job_id: str) -> dict:
    from handoff.xsim import service as xsim

    job = get_job(services, tenant, job_id)
    if job is None:
        raise JobError("없는 작업이에요")
    if not xsim.S.is_xsim(job["scenario"]):
        raise JobError("zip으로 인계한 시나리오의 작업만 로컬 궤적 영상을 그려요")
    if job["state"] != "done":
        raise JobError("끝난 작업만 로컬 영상을 그려요")
    if (job.get("local_video") or {}).get("url"):
        return job["local_video"]
    brief = _video_brief(xsim.local_video(services, tenant, job))
    session = _session(services, tenant)
    try:
        row = session.get(CarlaJobRecord, job_id)
        row.data = {**(row.data or {}), "local_video": brief}
        session.commit()
    finally:
        session.close()
    return brief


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
    log: bool = True

class Failure(BaseModel):
    runner_id: str
    reason: str = Field(max_length=2000)

class Result(BaseModel):
    runner_id: str
    run: dict

class Handover(BaseModel):
    by: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=128)
    filename: str = Field(min_length=1, max_length=200)
    content: str
    encoding: str = "text"  # "base64" for a .zip


def router(services, runs: Callable[[], dict[str, Path]]):
    from fastapi import APIRouter, Header, HTTPException
    from handoff.xsim import service as xsim

    from handoff.upload import UploadError

    api = APIRouter()

    def tenant_of(x_tenant: str | None) -> str:
        return x_tenant or services.settings.tenant

    def check(authorization: str | None) -> None:
        token = os.environ.get(TOKEN_ENV, "")
        if not token:
            raise HTTPException(status_code=503, detail="이 서버에는 CARLA 실행기 토큰(HANDOFF_RUNNER_TOKEN)이 설정되지 않았어요")
        given = (authorization or "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="실행기 토큰이 맞지 않아요")

    def guard(fn):
        try:
            return fn()
        except JobError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/v1/runner/heartbeat")
    def runner_heartbeat(body: Runner, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return heartbeat(services, tenant_of(x_tenant), body.runner_id, name=body.name or body.runner_id, info=body.info, job_id=body.job_id)

    @api.post("/v1/runner/claim")
    def runner_claim(body: Runner, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        tenant = tenant_of(x_tenant)
        heartbeat(services, tenant, body.runner_id, name=body.name or body.runner_id, info=body.info, job_id=None)
        return {"claimed": claim(services, tenant, body.runner_id)}

    @api.post("/v1/runner/jobs/{job_id}/progress")
    def runner_progress(job_id: str, body: Progress, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return guard(lambda: progress(services, tenant_of(x_tenant), job_id, body.runner_id, value=body.progress, message=body.message, log=body.log))

    @api.post("/v1/runner/jobs/{job_id}/fail")
    def runner_fail(job_id: str, body: Failure, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return guard(lambda: fail(services, tenant_of(x_tenant), job_id, body.runner_id, body.reason))

    @api.post("/v1/runner/jobs/{job_id}/result")
    def runner_result(job_id: str, body: Result, authorization: str | None = Header(default=None), x_tenant: str | None = Header(default=None)) -> dict:
        check(authorization)
        return guard(lambda: complete(services, tenant_of(x_tenant), job_id, body.runner_id, body.run))

    @api.get("/v1/carla/status")
    def carla_status(capsule_key: str | None = None, origin: str | None = None, limit: int = 12, x_tenant: str | None = Header(default=None)) -> dict:
        return status(services, tenant_of(x_tenant), capsule_key=capsule_key, origin=origin, limit=max(1, min(limit, 40)))

    @api.get("/v1/carla/jobs/{job_id}")
    def carla_job(job_id: str, x_tenant: str | None = Header(default=None)) -> dict:
        job = get_job(services, tenant_of(x_tenant), job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="없는 작업이에요")
        job.pop("overrides", None)
        return job

    @api.post("/v1/carla/jobs/{job_id}/case")
    def carla_case(job_id: str, by: str = "테스트팀", x_tenant: str | None = Header(default=None)) -> dict:
        return guard(lambda: open_case(services, tenant_of(x_tenant), job_id, by=by))

    @api.post("/v1/carla/jobs/{job_id}/local-video")
    def carla_local_video(job_id: str, x_tenant: str | None = Header(default=None)) -> dict:
        """The local side's video for a finished job that has none yet (jobs from before it was drawn automatically)."""
        return guard(lambda: ensure_local_video(services, tenant_of(x_tenant), job_id))

    @api.get("/v1/handovers/scenes")
    def handover_scenes() -> dict:
        scenes = []
        for run_id, path in runs().items():
            record = json.loads(path.read_text(encoding="utf-8"))
            scenes.append({"run_id": run_id, "scenario": record.get("scenario"), "seed": record.get("seed"), "simulator": record.get("simulator")})
        return {"scenes": scenes}

    @api.post("/v1/handovers")
    def new_handover(body: Handover, x_tenant: str | None = Header(default=None)) -> dict:
        if body.filename.lower().endswith(".zip"):  # a zip that carries its own scenario (package.json + controller.py)
            try:
                blob = base64.b64decode(body.content, validate=True) if body.encoding == "base64" else body.content.encode("latin-1")
                key, name, source = xsim.read_zip(blob)
                return handover_xsim(services, tenant_of(x_tenant), by=body.by, key=key, filename=body.filename, content=source)
            except (UploadError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        path = runs().get(body.run_id)
        if path is None:
            raise HTTPException(status_code=404, detail="없는 장면이에요")
        try:
            return handover(services, tenant_of(x_tenant), by=body.by, record_path=path, filename=body.filename, content=body.content)
        except UploadError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return api
