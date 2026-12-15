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
from handoff.db import CapsuleRecord, CaseDispatchRecord, CaseFlowRecord, DiagnosisRecord, ExperimentRecord, HypothesisRecord
from handoff import a2a, codeflow, render, videos as video_index
from handoff.upload import UploadError, analyse_upload
from handoff.simadapters.registry import provenance as simadapters_provenance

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
        flow = _start_flow(services, capsule, found)  # before any write in this transaction: it runs simulations
        _save(session, row, "rules", rules)
        if investigation:
            # Not one of the diagnoses: these are guesses, and nothing is concluded from them.
            usage["investigation"] = {k: v for k, v in investigation.items() if k != "evidence"}
            services.objects.put_bytes(object_key(tenant, key, "investigation.json"), json.dumps(investigation, ensure_ascii=False).encode(), "application/json")
        _save(session, row, "agent", agent, task_id=task_id, meta=usage, stopped=stopped)
        _save(session, row, "experiments", conclusion, meta={"simulations": experiments.simulations, "simulator": experiments.backend})
        for name, item in found.items():
            session.add(ExperimentRecord(capsule_key=key, tenant_id=tenant, name=name, **item))
        session.merge(CaseFlowRecord(capsule_key=key, tenant_id=tenant, state=flow["state"], data=flow))
        row.status = "diagnosed"
    _step(services, key, tenant, "PersistHypotheses", "rules, agent, and experiment diagnoses stored")
    if investigation:
        _say(services, key, tenant, "sender", "receiver", "a2a.handoff", investigation.get("summary") or "",
             {"task_id": task_id, "kind": "handoff", "payload": {k: v for k, v in investigation.items() if k != "evidence"},
              "evidence_ids": [e.get("evidence_id") for e in investigation.get("evidence") or []]})
    if agent is not None:
        _say(services, key, tenant, "receiver", "dev_team", "a2a.hypothesis", agent.summary, {"task_id": task_id, "kind": "hypothesis", "payload": agent.model_dump()})
    first = flow["analyses"][-1]
    _say(services, key, tenant, "analysis_agent", "dev_team", "analysis", first["headline"], _analysis_brief(first))
    _step(services, key, tenant, "AnalysisReady", f"v1 · {first['headline']}")
    _film(services, key, tenant, capsule, flow, "v1")
    _evidence_once_sent(services, tenant, key, "case_opened")  # the dev agent asks for the evidence, only once the capsule was sent
    return {"capsule_key": key, "status": "diagnosed"}


# ---------------------------------------------------------------- the dev <-> test code loop (codeflow.py)

def _start_flow(services: Services, capsule: Capsule, found: dict) -> dict:
    pkg = codeflow.package(capsule)
    flow = {
        "package": pkg, "current": "v1", "state": "dev_fix", "round": 1,
        "versions": [{"version": "v1", "commit": pkg["commit"], "label": pkg["label"], "files": {}, "patch": "", "changed": [],
                      "by": "개발팀", "why": "기준 버전", "at": codeflow.now()}],
        "reruns": [], "analyses": [],
    }
    try:
        analysis = codeflow.analyse(flow, capsule, experiments=found)
        _carla_check(services, capsule, flow, analysis)
    except Exception as exc:  # the case must still say what to do next
        analysis = _fallback_analysis(capsule, f"{type(exc).__name__}: {exc}")
    text = codeflow.narrate(services.provider, analysis)
    if text:
        analysis["narrative"], analysis["author"] = text, f"{getattr(services.provider, 'name', 'LLM')} (같은 근거로 설명만 작성)"
    flow["analyses"].append(analysis)
    return flow


def _carla_check(services: Services, capsule: Capsule, data: dict, analysis: dict) -> None:
    """Hold the suggestion against a real CARLA run of exactly that code, when the CARLA runner has one."""
    s = analysis.get("suggestion")
    if not s:
        return
    m = capsule.manifest
    current = codeflow.sources_of(data)
    over = codeflow.overrides_with(current, {s["path"]: codeflow.with_constant(current[s["path"]], s["name"], s["to"])})
    found = video_index.lookup(services, m.tenant_id, m.scenario.key, m.scenario.parameter_value, m.seed, "sil", "carla", video_index.code_sha(over))
    codeflow.note_carla(analysis, found)
    for alt in analysis.get("alternatives") or []:
        over = codeflow.overrides_with(current, {alt["path"]: codeflow.with_constant(current[alt["path"]], alt["name"], alt["to"])})
        hit = video_index.lookup(services, m.tenant_id, m.scenario.key, m.scenario.parameter_value, m.seed, "sil", "carla", video_index.code_sha(over))
        if hit:
            alt["carla"] = {k: hit.get(k) for k in ("verdict", "contact_s", "min_gap_m", "simulator_label", "id")}


def _fallback_analysis(capsule: Capsule, why: str) -> dict:
    return {"version": "v1", "at": codeflow.now(), "author": "규칙 기반 분석 (mock LLM)", "evidence_from": "SIL 기록",
            "headline": "제동 판단 코드(planning.py의 TTC_THRESHOLD_S, stack.py의 IN_PATH_M)부터 확인하세요",
            "timeline": [], "divergence": None, "conditions": [], "cause": {"kind": "unknown", "text": f"자동 분석을 끝내지 못했어요({why}). 아래 파일부터 보세요."},
            "proofs": [], "suspect": {"path": codeflow.PLANNING, "symbol": "TTC_THRESHOLD_S", "lines": [], "definition_line": 1}, "suggestion": None,
            "alternatives": [], "kpi": {"local": codeflow.kpi(capsule.result.local.model_dump()), "sil": codeflow.kpi(capsule.result.sil.model_dump())}}


def _analysis_brief(analysis: dict) -> dict:
    s = analysis.get("suggestion") or {}
    return {"version": analysis["version"], "headline": analysis["headline"], "cause": analysis["cause"], "suspect": analysis.get("suspect"),
            "suggestion": {k: s.get(k) for k in ("path", "name", "from", "to", "passes")}, "proofs": analysis.get("proofs")}


def _flow(session, key: str, tenant: str) -> tuple[CapsuleRecord, CaseFlowRecord]:
    row = session.get(CapsuleRecord, key)
    if row is None or row.tenant_id != tenant:
        raise MissingCapsule(key)
    flow = session.query(CaseFlowRecord).filter(CaseFlowRecord.capsule_key == key).with_for_update().one_or_none()
    if flow is None:
        raise NotWaiting("이 케이스는 아직 AI 분석이 끝나지 않았어요")
    return row, flow


def _put(record: CaseFlowRecord, data: dict) -> None:
    record.data = json.loads(json.dumps(data))  # a new object, so the JSON column is written
    record.state = data["state"]


def send_version(services: Services, key: str, tenant: str, *, by: str, why: str, files: dict[str, str], origin: str | None = None,
                 previous: dict[str, str] | None = None) -> dict:
    """The development team's edit becomes the next version and goes to the test team."""
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        data = dict(record.data)
        if data["state"] != "dev_fix":
            raise NotWaiting(f"지금은 개발팀이 새 버전을 보낼 단계가 아니에요 ({data['state']})")
        _require_sent(session, key)
        if not why.strip():
            raise ValueError("무엇을 왜 고쳤는지 한 줄 적어 주세요")
        unknown = sorted(set(files) - set(codeflow.SUT_FILES) - set(previous or {}))
        if unknown:
            raise ValueError(f"이 파일은 고칠 수 없어요: {', '.join(unknown)}")
        before = {**(previous or {}), **codeflow.sources_of(data)}
        edited = {p: s.replace("\r\n", "\n") for p, s in files.items() if s.replace("\r\n", "\n") != before[p]}
        if not edited:
            raise ValueError("바뀐 코드가 없어요. 코드 칸에서 고친 다음 보내 주세요")
        for path, source in edited.items():
            try:
                compile(source, path, "exec")
            except SyntaxError as exc:
                raise ValueError(f"{path.split('/')[-1]} {exc.lineno}번째 줄 문법 오류: {exc.msg}") from exc
        number = len(data["versions"]) + 1
        version = f"v{number}"
        patch = "".join(codeflow.unified(p, before[p], s) for p, s in edited.items())
        data["versions"].append({
            "version": version, "commit": "patch-" + codeflow.digest(patch), "label": why.strip()[:120], "files": edited, "patch": patch,
            "changed": [{"path": p, "lines": codeflow.changed_lines(before[p], s)} for p, s in edited.items()],
            "by": by, "why": why.strip(), "at": codeflow.now(), "based_on": data["current"], "origin": origin or "editor",
        })
        data["current"], data["state"] = version, "rerun"
        _put(record, data)
    _say(services, key, tenant, "dev_team", "test_team", "version", f"{version}: {why.strip()}", {"version": version, "by": by, "patch": patch[:4000]})
    _step(services, key, tenant, "VersionSent", f"{by}: {version} · {why.strip()[:80]}")
    _queue_carla(services, key, tenant, version, by)
    a2a.explain_on_change(services, tenant, key, to_version=version, trigger="version_sent")  # the test agent asks what changed
    return get_capsule(services, key, tenant)  # type: ignore[return-value]


def _queue_carla(services: Services, key: str, tenant: str, version: str, by: str) -> None:
    """Every new version also goes to the CARLA runner (handoff.carla_jobs). A queue problem never blocks the case."""
    try:
        from handoff import carla_jobs

        job = carla_jobs.enqueue_version(services, key, tenant, version, by)
        if job:
            _say(services, key, tenant, "dev_team", "carla_runner", "carla_job", f"{version} → CARLA 실행기 대기열 ({job['id']})", {"job": job["id"], "code_sha": job["code_sha"]})
    except Exception as exc:
        _say(services, key, tenant, "dev_team", "carla_runner", "carla_job", f"{version} CARLA 작업을 등록하지 못했어요: {exc}", None)


def run_overrides(services: Services, tenant: str, key: str, data: dict, version: str) -> dict[str, str]:
    """The code a CARLA or local run of this version executes: the flow's edits over, for a case handed over as a zip with its own scene,
    that zip's controller (v1 has no files of its own: its controller is the scene job's). Cases without a scene are unchanged."""
    scene = _scene_job(services, tenant, key)
    base = dict((scene or {}).get("overrides") or {})
    base.update(codeflow.overrides_of(data, version))
    return base


def _scene_job(services: Services, tenant: str, key: str) -> dict | None:
    """The CARLA job a case was opened from, when that job's code came as a zip with its own scene (handoff.xsim)."""
    pointer = f"{tenant}/cases/{key}/scene_package.json"
    if not services.objects.exists(pointer):
        return None
    from handoff import carla_jobs

    return carla_jobs.get_job(services, tenant, json.loads(services.objects.get_bytes(pointer))["job_id"])


def upload_scene_zip(services: Services, key: str, tenant: str, *, filename: str, content: str, by: str) -> dict:
    """개발팀 수정 as a zip that carries its own scenario: the zip's controller becomes the next version and goes to CARLA."""
    import base64
    import binascii

    from handoff.upload import UploadError
    from handoff.xsim import service as xsim

    job = _scene_job(services, tenant, key)
    if job is None:
        raise UploadError("이 케이스는 zip으로 인계한 시나리오의 케이스가 아니에요. .py 또는 .ipynb를 올려 주세요")
    try:
        blob = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError):
        raise UploadError("zip 파일을 읽을 수 없어요") from None
    scenario, _root, source = xsim.read_zip(blob)
    if scenario != job["scenario"]:
        raise UploadError(f"이 케이스는 {job['scenario']} 시나리오예요. zip의 시나리오는 {scenario}예요")
    path = xsim.path_of(scenario)
    previous = {path: (job.get("overrides") or {}).get(path, "")}
    with _session(services, tenant) as session:
        _, record = _flow(session, key, tenant)
        if codeflow.sources_of(record.data).get(path, previous[path]).strip() == source.strip():
            raise UploadError("지금 버전과 같은 코드예요. 고친 controller.py가 든 zip을 올려 주세요")
    return send_version(services, key, tenant, by=by, why=f"{filename} 업로드", files={path: source}, origin="zip", previous=previous)


def upload_code(services: Services, key: str, tenant: str, *, filename: str, content: str, by: str) -> dict:
    """A .py or .ipynb from the development team: mapped onto the package, run, and explained (handoff.upload)."""
    if filename.lower().endswith(".zip"):
        return upload_scene_zip(services, key, tenant, filename=filename, content=content, by=by)
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        data = dict(record.data)
        if data["state"] != "dev_fix":
            raise NotWaiting(f"코드 파일은 개발팀 수정 단계에서 올릴 수 있어요 (지금: {data['state']})")
        _require_sent(session, key)
        capsule = _load(services, row)
    m = capsule.manifest
    find = lambda level, kind, sha: video_index.lookup(services, tenant, m.scenario.key, m.scenario.parameter_value, m.seed, level, kind, sha)  # noqa: E731
    result = analyse_upload(data, capsule, filename, content, find_video=find)  # outside the session: it runs simulations
    result["by"] = by
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        data = dict(record.data)
        data["uploads"] = [u for u in data.get("uploads", []) if u["id"] != result["id"]][-4:] + [result]
        _put(record, data)
    a = result["analysis"]
    _say(services, key, tenant, "dev_team", "ai", "code_upload", f"{by}: {result['filename']} 업로드 → {', '.join(sorted({m['path'].split('/')[-1] for m in result['mapping']}))}",
         {"filename": result["filename"], "kind": result["kind"], "mapping": result["mapping"], "changed": [{k: f[k] for k in ("path", "lines", "symbols", "constants")} for f in result["changed"]]})
    _say(services, key, tenant, "ai", "dev_team", "upload_analysis", a["headline"],
         {"kpi": result["kpi"], "explain": a["explain"], "suggestion": {k: (a["suggestion"] or {}).get(k) for k in ("path", "name", "from", "to", "passes")}})
    a2a.explain_on_change(services, tenant, key, upload_id=result["id"], trigger="code_uploaded")
    return result


def videos(services: Services, key: str, tenant: str) -> dict:
    """Recorded simulator videos per version, found by lookup on the code that version ran (handoff.videos)."""
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        record = session.get(CaseFlowRecord, key)
        scenario = row.manifest["scenario"]
        value, seed = scenario.get("parameter_value"), int(row.manifest.get("seed", 0))
        data = record.data if record else {"versions": [{"version": "v1", "files": {}}], "current": "v1"}
    out = {}
    scene = _scene_job(services, tenant, key)  # a zip's own scene: its v1 code is the handed-over controller, recorded under that job's code_sha
    for item in data["versions"]:
        sha = codeflow.code_sha(data, item["version"])
        shas = [sha] + ([scene["code_sha"]] if scene and item["version"] == "v1" and scene["code_sha"] != sha else [])

        def find(level: str, kind: str, shas=shas):
            for one in shas:
                hit = video_index.lookup(services, tenant, scenario["key"], value, seed, level, kind, one)
                if hit:
                    return hit
            return None
        out[item["version"]] = {"code_sha": sha, "sil_carla": find("sil", "carla"), "sil_esmini": find("sil", "esmini"), "local_esmini": find("local", "esmini"),
                                "local_python": find("local", "python")}
    return {"capsule_key": key, "scenario": scenario["key"], "value": value, "seed": seed, "versions": out, "renderer": render.status(key),
            "note": "모든 실행이 영상을 자동으로 남겨요: CARLA 실행은 CARLA 러너(지금은 테스트 PC)가 찍어 올리고, esmini 영상은 서버가 케이스가 열릴 때와 재실행 뒤마다 같은 코드를 esmini로 다시 돌려 찍어요. 영상은 객체 저장소(AWS에서는 S3)에 있어요."}


def rerun(services: Services, key: str, tenant: str, *, by: str) -> dict:
    """The test team reruns the current version on the same scenario and seed, on the server."""
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        data = dict(record.data)
        if data["state"] != "rerun":
            raise NotWaiting(f"지금은 재실행할 단계가 아니에요 ({data['state']})")
        capsule = _load(services, row)
        version = data["current"]
        if not any(r["id"] == "v1-server" for r in data["reruns"]):  # the before, on the same simulator as the after
            base = codeflow.rerun_version(data, capsule, "v1")
            data["reruns"].append(_store_rerun(services, row, "v1-server", base, by="자동(비교 기준)", source="server"))
        result = codeflow.rerun_version(data, capsule, version)
        entry = _store_rerun(services, row, f"{version}-server", result, by=by, source="server")
        data["reruns"].append(entry)
        _close_round(services, data, capsule, result, entry)
        _put(record, data)
    _after_rerun(services, key, tenant, entry, data)
    _film(services, key, tenant, capsule, data, "v1")  # no-op when v1 was filmed already
    _film(services, key, tenant, capsule, data, version)
    return get_capsule(services, key, tenant)  # type: ignore[return-value]


def add_carla_rerun(services: Services, key: str, tenant: str, run: dict, *, by: str) -> dict:
    """The CARLA rerun made on the test PC (handoff.rerun_local). Same checks and the same next step."""
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        data = dict(record.data)
        if data["state"] != "rerun":
            raise NotWaiting(f"지금은 재실행 결과를 받을 단계가 아니에요 ({data['state']})")
        capsule = _load(services, row)
        clip = run.pop("handoff_video", None) if isinstance(run, dict) else None
        result = codeflow.check_carla_upload(data, capsule, run)
        version = data["current"]
        entry = _store_rerun(services, row, f"{version}-carla", result, by=by, source="carla_pc")
        data["reruns"] = [r for r in data["reruns"] if r["id"] != entry["id"]] + [entry]
        _close_round(services, data, capsule, result, entry)
        _put(record, data)
    _after_rerun(services, key, tenant, entry, data)
    if clip:
        _keep_carla_video(services, key, tenant, data, version, clip, run)
    return get_capsule(services, key, tenant)  # type: ignore[return-value]


def _store_rerun(services: Services, row: CapsuleRecord, run_id: str, result: dict, *, by: str, source: str) -> dict:
    services.objects.put_bytes(object_key(row.tenant_id, row.capsule_key, f"reruns/{run_id}.json"),
                               json.dumps({"ticks": result["ticks"], "realism": result.get("realism")}).encode(), "application/json")
    sil = result["kpi"]["sil"]
    ok = codeflow.passed(sil) and codeflow.passed(result["kpi"].get("local") or {"verdict": "PASS"})
    return {"id": run_id, "version": result["version"], "source": source, "simulator": result["simulator"], "kpi": result["kpi"],
            "verdict": "PASS" if ok else "FAIL", "by": by, "at": codeflow.now()}


def _close_round(services: Services, data: dict, capsule: Capsule, result: dict, entry: dict) -> None:
    if entry["verdict"] == "PASS":
        data["state"] = "passed"
        return
    previous = next((r["kpi"]["sil"] for r in reversed(data["reruns"][:-1]) if r["version"] != entry["version"]), None) or codeflow.kpi(capsule.result.sil.model_dump())
    try:
        analysis = codeflow.analyse(data, capsule, rerun={**result, "previous": previous}) if "local" in result["kpi"] else None
    except Exception as exc:
        analysis = None
        data.setdefault("notes", []).append(f"재분석 실패: {exc}")
    if analysis is None:  # a CARLA-only upload has no local side: reuse the last suggestion, with this run as evidence
        analysis = {**data["analyses"][-1], "version": entry["version"], "at": codeflow.now(),
                    "evidence_from": f"{entry['version']} CARLA 재실행", "kpi": {**data["analyses"][-1]["kpi"], "sil": entry["kpi"]["sil"]}}
    text = codeflow.narrate(services.provider, analysis)
    if text:
        analysis["narrative"] = text
    data["analyses"].append(analysis)
    data["state"], data["round"] = "dev_fix", data.get("round", 1) + 1


def _film(services: Services, key: str, tenant: str, capsule: Capsule, data: dict, version: str) -> None:
    """esmini videos of a version, made in the background by the server (handoff.render)."""
    m = capsule.manifest

    def done(made: list[dict]) -> None:
        _say(services, key, tenant, "video_renderer", "test_team", "video", f"{version} esmini 영상 {len(made)}개 자동 녹화 · 저장소에 올림",
             {"videos": [{k: v.get(k) for k in ("id", "level", "simulator_label", "verdict", "contact_s", "min_gap_m", "object_key")} for v in made]})

    try:
        render.schedule(services, tenant, key, scenario=m.scenario.key, value=m.scenario.parameter_value, seed=m.seed, version=version,
                        overrides=codeflow.overrides_of(data, version), on_done=done)
    except Exception:
        pass


def _after_rerun(services: Services, key: str, tenant: str, entry: dict, data: dict) -> None:
    sil = entry["kpi"]["sil"]
    gap = f"충돌 {sil['contact_s']}초" if sil["collision"] else f"최소 간격 {sil['min_gap_m']} m"
    _say(services, key, tenant, "test_team", "dev_team", "rerun", f"{entry['version']} 재실행 {entry['verdict']} ({entry['simulator']}, {gap})", entry)
    if entry["verdict"] != "PASS":
        last = data["analyses"][-1]
        _say(services, key, tenant, "analysis_agent", "dev_team", "analysis", last["headline"], _analysis_brief(last))
    _step(services, key, tenant, "RerunDone", f"{entry['version']} {entry['verdict']} · {gap}")
    if entry["verdict"] != "PASS":  # back to the developer: the dev agent asks for the evidence of this failure
        a2a.evidence_on_failure(services, tenant, key, entry["version"], "rerun_failed")


def _keep_carla_video(services: Services, key: str, tenant: str, data: dict, version: str, clip: dict, run: dict) -> None:
    """The video the CARLA runner filmed during the uploaded rerun goes to the store with it."""
    import base64

    meta = clip.get("meta") or {}
    try:
        if meta.get("code_sha") != codeflow.code_sha(data, version):
            raise ValueError("영상의 코드가 이 버전과 달라요")
        made = video_index.save(services, tenant, mp4=base64.b64decode(clip["mp4_base64"]), meta=meta, run=run, source="carla_runner",
                                capsule_key=key, version=version)
        _say(services, key, tenant, "carla_runner", "test_team", "video", f"{version} CARLA 재실행 영상 저장 ({made['simulator_label']}, {made['verdict']})",
             {k: made.get(k) for k in ("id", "object_key", "verdict", "contact_s", "min_gap_m", "duration_s", "bytes")})
    except Exception as exc:
        _say(services, key, tenant, "carla_runner", "test_team", "video", f"{version} CARLA 영상을 저장하지 못했어요: {exc}", None)


def replay(services: Services, key: str, tenant: str) -> dict:
    """Ticks of every run of the case, for the shared-timeline replay."""
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        record = session.get(CaseFlowRecord, key)
        capsule = _load(services, row)
        result = capsule.result
        runs = [
            {"id": "local", "version": "v1", "label": "로컬 (이상 조건)", "simulator": result.local.simulator, "kpi": codeflow.kpi(result.local.model_dump()),
             "ticks": [t.model_dump() for t in capsule.local_ticks]},
            {"id": "sil", "version": "v1", "label": "클라우드 SIL", "simulator": result.sil.simulator, "kpi": codeflow.kpi(result.sil.model_dump()),
             "ticks": [t.model_dump() for t in capsule.sil_ticks]},
        ]
        for entry in (record.data.get("reruns") if record else []) or []:
            stored = json.loads(services.objects.get_bytes(object_key(row.tenant_id, key, f"reruns/{entry['id']}.json")).decode())
            for side, ticks in stored["ticks"].items():
                runs.append({"id": f"{entry['id']}-{side}", "version": entry["version"], "source": entry["source"],
                             "label": f"{entry['version']} {'SIL 조건' if side == 'sil' else '이상 조건'}", "simulator": entry["simulator"],
                             "kpi": entry["kpi"][side], "ticks": ticks})
        return {"capsule_key": key, "event_s": row.manifest["scenario"].get("event_s"), "runs": runs}


def code(services: Services, key: str, tenant: str, version: str | None = None) -> dict:
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        record = session.get(CaseFlowRecord, key)
        if record is None:
            raise NotWaiting("이 케이스는 아직 AI 분석이 끝나지 않았어요")
        sources = codeflow.sources_of(record.data, version)
        return {"version": version or record.data["current"], "files": sources, "editable": list(codeflow.SUT_FILES)}


def local_package(services: Services, key: str, tenant: str, *, version: str | None = None, variant: str | None = None) -> tuple[str, bytes]:
    """로컬 실행 패키지 (esmini): this case at that code version as a zip that runs on the developer's PC."""
    from handoff import localpkg

    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        record = session.get(CaseFlowRecord, key)
        if row is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        if record is None:
            raise NotWaiting("이 케이스는 아직 AI 분석이 끝나지 않았어요")
        data, capsule = record.data, _load(services, row)
    job = _scene_job(services, tenant, key)
    if job is not None:  # a case opened from a handed-over zip that carried its own scene: that version's controller
        from handoff.xsim import service as xsim

        source = codeflow.overrides_of(data, version or data["current"]).get(xsim.path_of(job["scenario"]))
        return xsim.package(services, tenant, job, source=source, version=version or data["current"])
    m = capsule.manifest
    find = lambda level, kind, sha: video_index.lookup(services, tenant, m.scenario.key, m.scenario.parameter_value, m.seed, level, kind, sha)  # noqa: E731
    name, blob, _case = localpkg.build_zip(data, capsule, version=version, variant=variant, find_video=find)
    return name, blob


def code_bundle(services: Services, key: str, tenant: str, version: str | None = None) -> dict:
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        record = session.get(CaseFlowRecord, key)
        if row is None or record is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        return codeflow.bundle(record.data, _load(services, row), version or record.data["current"])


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


def _ensure_flow(services: Services, key: str, tenant: str) -> None:
    """A case diagnosed before workflow-v2 gets its code loop the first time it is opened."""
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant or row.status != "diagnosed" or session.get(CaseFlowRecord, key) is not None:
            return
        capsule = _load(services, row)
        found = {e.name: {"status": e.status, "evidence": e.evidence} for e in session.query(ExperimentRecord).filter(ExperimentRecord.capsule_key == key)}
    flow = _start_flow(services, capsule, found)
    with _session(services, tenant) as session:
        if session.get(CaseFlowRecord, key) is None:
            session.add(CaseFlowRecord(capsule_key=key, tenant_id=tenant, state=flow["state"], data=flow))
    _step(services, key, tenant, "AnalysisReady", f"v1 · {flow['analyses'][-1]['headline']}")
    _evidence_once_sent(services, tenant, key, "case_opened")


def get_capsule(services: Services, key: str, tenant: str) -> dict | None:
    _ensure_flow(services, key, tenant)
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            return None
        out = _view(session, row)
    out["llm"] = {"provider": services.settings.llm_provider, "real": services.settings.llm_provider not in ("mock", "", None)}
    return out


# ---------------------------------------------------------------- capsule bundling: the test team edits, then 전송 (send) to the dev team

SEVERITIES = {"high": "높음", "medium": "보통", "low": "낮음"}
RUN_TARGETS = ("carla", "local", "both")
OPTIONAL_EVIDENCE = ("cloud_video", "local_video", "telemetry", "run_log", "local_package")


class DispatchError(ValueError):
    pass


def _default_dispatch(by: str) -> dict:
    return {"notes": "", "severity": "medium", "exclude_files": [], "evidence": {k: True for k in OPTIONAL_EVIDENCE},
            "created_by": by, "created_at": codeflow.now(), "history": [], "runs": []}


def start_draft(services: Services, key: str, tenant: str, *, by: str) -> dict:
    """A case the test team just made stays with them as a draft capsule until they press 전송."""
    with _session(services, tenant) as session:
        row = session.get(CaseDispatchRecord, key)
        if row is None:
            row = CaseDispatchRecord(capsule_key=key, tenant_id=tenant, state="draft", data=_default_dispatch(by))
            session.add(row)
        return _dispatch_view(row)


def _dispatch_view(row: CaseDispatchRecord | None) -> dict | None:
    if row is None:
        return None
    return {"state": row.state, **(row.data or {})}


def _dispatch_of(session, key: str) -> dict:
    """The case's capsule as the test team bundles it. No row (an older case, or a case reopened by another run) is a draft:
    nothing reaches the dev team until the test engineer presses 전송."""
    found = _dispatch_view(session.get(CaseDispatchRecord, key))
    return found if found is not None else {"state": "draft", **_default_dispatch("테스트팀"), "created_at": None}


def _is_sent(session, key: str) -> bool:
    row = session.get(CaseDispatchRecord, key)
    return row is not None and row.state == "sent"


def _require_sent(session, key: str) -> None:
    if not _is_sent(session, key):
        raise NotWaiting("테스트팀이 아직 캡슐을 전송하지 않았어요")


def _evidence_once_sent(services: Services, tenant: str, key: str, trigger: str) -> None:
    """The dev agent asks the test agent for the failure's evidence only once the capsule has been sent (it is the dev side acting)."""
    with _session(services, tenant) as session:
        sent = _is_sent(session, key) and session.get(CaseFlowRecord, key) is not None
    if sent:
        a2a.evidence_on_failure(services, tenant, key, "v1", trigger)


def _dispatch_row(session, key: str, tenant: str) -> CaseDispatchRecord:
    cap = session.get(CapsuleRecord, key)
    if cap is None or cap.tenant_id != tenant:
        raise MissingCapsule(key)
    row = session.get(CaseDispatchRecord, key)
    if row is None:  # an older case or one reopened by another run: it starts its draft now
        row = CaseDispatchRecord(capsule_key=key, tenant_id=tenant, state="draft", data=_default_dispatch("테스트팀"))
        session.add(row)
        session.flush()
    return row


TRIAGE = {"product_defect": "제품 결함 (개발팀 수정 필요)", "sim_difference": "시뮬레이터·환경 차이", "test_issue": "테스트 문제 (시나리오·설정 오류)", "undecided": "판단 보류 (추가 확인 필요)"}
REPORT_TEXT = {"title": 120, "expected": 600, "actual": 800, "frequency": 300}
REPRO_FIELDS = ("scenario", "version", "seed", "simulator", "parameter")


def _side_line(label: str, side) -> str | None:
    """One real run as a sentence: only the numbers the run really has."""
    if side is None or side.verdict not in ("PASS", "FAIL"):
        return None
    parts = [f"{label}: {side.verdict}"]
    if side.verdict == "FAIL" and side.contact_s is not None:
        parts.append(f"{side.contact_s}초에 충돌" + (f" (충돌 순간 속도 {side.contact_speed_mps} m/s)" if side.contact_speed_mps is not None else ""))
    if side.min_gap_m is not None:
        parts.append(f"최소 간격 {side.min_gap_m} m")
    if side.brake_request_s is not None:
        parts.append(f"제동 요청 {side.brake_request_s}초")
    if side.phantom_brake:
        parts.append("불필요한 제동(phantom brake) 있음")
    return " · ".join(parts)


def report_prefill(services: Services, key: str, tenant: str) -> dict:
    """What the defect report can say before the test engineer writes anything: only values stored with the case, marked auto-filled.

    A field with no data stays empty. The expected result is the platform's own verdict rule (no collision), not a guess."""
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        record = session.get(CaseFlowRecord, key)
        version = (record.data or {}).get("current") if record is not None else None
        capsule = _load(services, row)
    m, res = capsule.manifest, capsule.result
    value = m.scenario.parameter_value
    repro = {"scenario": m.scenario.key if (m.scenario.title or m.scenario.key) == m.scenario.key else f"{m.scenario.title} ({m.scenario.key})", "version": version or "v1", "seed": str(m.seed),
             "simulator": res.sil.simulator or "", "parameter": f"{m.scenario.parameter} = {value}" if value is not None else ""}
    actual = [x for x in (_side_line(f"클라우드 SIL({res.sil.simulator})" if res.sil.simulator else "클라우드 SIL", res.sil),
                          _side_line(f"로컬({res.local.simulator})" if res.local.simulator else "로컬", res.local)) if x]
    expected = "충돌 없이 끝까지 주행해야 해요 (지금 판정 기준: 충돌 여부)" if any(s.verdict in ("PASS", "FAIL") for s in (res.sil, res.local)) else ""
    sil_line = _side_line("SIL", res.sil)
    title = f"{m.scenario.title or m.scenario.key}: {sil_line[len('SIL: '):]}" if sil_line else ""
    fields = {"title": title, "expected": expected, "actual": "\n".join(actual), "frequency": "", "repro": repro}
    auto = {k: bool(v) for k, v in fields.items() if k != "repro"}
    auto["repro"] = {k: bool(v) for k, v in repro.items()}
    return {**fields, "auto": auto}


def _clean_report(report: dict, old: dict | None) -> dict:
    """Validate the test engineer's defect report. Unknown keys are dropped; every text has a length cap."""
    out = {}
    for name, cap in REPORT_TEXT.items():
        text = str(report.get(name) or "")
        if len(text) > cap:
            raise DispatchError(f"결함 보고서 '{name}'은 {cap}자까지 쓸 수 있어요")
        out[name] = text
    repro = report.get("repro") or {}
    out["repro"] = {}
    for name in REPRO_FIELDS:
        text = str(repro.get(name) or "")
        if len(text) > 200:
            raise DispatchError("재현 조건 항목은 200자까지 쓸 수 있어요")
        out["repro"][name] = text
    auto = report.get("auto") or {}
    out["auto"] = {**{k: bool(auto.get(k)) for k in REPORT_TEXT}, "repro": {k: bool((auto.get("repro") or {}).get(k)) for k in REPRO_FIELDS}}
    return out


def update_dispatch(services: Services, key: str, tenant: str, *, by: str, changes: dict) -> dict:
    """The test engineer's edits to the capsule before 전송: notes, severity, enclosed files/evidence (older rows may still carry run settings: ignored)."""
    with _session(services, tenant) as session:
        row = _dispatch_row(session, key, tenant)
        if row.state != "draft":
            raise DispatchError("이미 개발팀에 전송한 캡슐이에요. 전송한 뒤에는 고칠 수 없어요")
        data = json.loads(json.dumps(row.data or {}))
        what = []
        if "notes" in changes:
            notes = str(changes["notes"] or "")
            if len(notes) > 2000:
                raise DispatchError("메모는 2000자까지 쓸 수 있어요")
            if notes != data.get("notes"):
                data["notes"] = notes
                what.append("메모")
        if "severity" in changes:
            if changes["severity"] not in SEVERITIES:
                raise DispatchError("심각도는 높음 · 보통 · 낮음 중 하나예요")
            if changes["severity"] != data.get("severity"):
                data["severity"] = changes["severity"]
                what.append("심각도 " + SEVERITIES[changes["severity"]])
        if "triage" in changes and changes["triage"] is not None:
            tri = changes["triage"] or {}
            verdict = tri.get("verdict") or None
            if verdict is not None and verdict not in TRIAGE:
                raise DispatchError("실패 판정은 제품 결함 · 시뮬레이터·환경 차이 · 테스트 문제 · 판단 보류 중 하나예요")
            reason = str(tri.get("reason") or "")
            if len(reason) > 1000:
                raise DispatchError("판정 근거는 1000자까지 쓸 수 있어요")
            new = {"verdict": verdict, "reason": reason}
            if new != data.get("triage"):
                data["triage"] = new
                what.append("실패 판정" + (f" ({TRIAGE[verdict]})" if verdict else ""))
        if "report" in changes and changes["report"] is not None:
            rep = _clean_report(changes["report"], data.get("report"))
            if rep != data.get("report"):
                data["report"] = rep
                what.append("결함 보고서")
        if "exclude_files" in changes:
            files = sorted({str(f) for f in changes["exclude_files"] or []} - {"manifest.json", "result.json"})  # the capsule's identity always goes
            if files != data.get("exclude_files"):
                data["exclude_files"] = files
                what.append("동봉 파일")
        if "evidence" in changes:
            ev = {k: bool((changes["evidence"] or {}).get(k, data.get("evidence", {}).get(k, True))) for k in OPTIONAL_EVIDENCE}
            if ev != data.get("evidence"):
                data["evidence"] = ev
                what.append("동봉 증거")
        if what:
            data.setdefault("history", []).append({"at": codeflow.now(), "by": by, "what": ", ".join(what)})
            data["history"] = data["history"][-30:]
        row.data = data
        return _dispatch_view(row)


def send_dispatch(services: Services, key: str, tenant: str, *, by: str) -> dict:
    """전송: the capsule goes to the dev team (their inbox shows it from now on, with the AI analysis)."""
    with _session(services, tenant) as session:
        row = _dispatch_row(session, key, tenant)
        if row.state == "sent":
            return _dispatch_view(row)
        data = json.loads(json.dumps(row.data or {}))
        data.update(sent_by=by, sent_at=codeflow.now())
        data.setdefault("history", []).append({"at": data["sent_at"], "by": by, "what": "개발팀에 전송"})
        row.data, row.state = data, "sent"
        out = _dispatch_view(row)
    sev = SEVERITIES.get(out.get("severity"), "")
    _say(services, key, tenant, "test_team", "dev_team", "capsule_sent", f"{by}: 캡슐 전송 (심각도 {sev})" + (f" · {out['notes'][:300]}" if out.get("notes") else ""),
         {"severity": out.get("severity"), "triage": out.get("triage"), "report_title": (out.get("report") or {}).get("title"), "notes": out.get("notes"), "exclude_files": out.get("exclude_files"), "evidence": out.get("evidence"), "run": out.get("run")})
    _step(services, key, tenant, "CapsuleSent", f"{by} · 심각도 {sev}")
    _evidence_once_sent(services, tenant, key, "capsule_sent")
    return out


SWEEP_MAX_POINTS, SWEEP_MIN_POINTS, SWEEP_KEEP = 9, 3, 6


def judge(result: dict | None, criteria: list | None = None) -> dict | None:
    """Pass/fail of one point. For now the existing verdict logic (no collision, no phantom brake; codeflow.passed).
    `criteria` is the hook for test-defined pass/fail rules: they would replace this verdict later without touching the sweep."""
    if not result or result.get("verdict") not in ("PASS", "FAIL"):
        return None
    return {"passed": codeflow.passed(result), "basis": "기존 판정 (충돌 여부)"}


def sweep_parameters(services: Services, key: str, tenant: str) -> dict:
    """The scenario parameters a sweep can vary: the capsule's own swept parameter (from its scenario), with its current value."""
    with _session(services, tenant) as session:
        row = session.get(CapsuleRecord, key)
        if row is None or row.tenant_id != tenant:
            raise MissingCapsule(key)
        scenario = row.manifest["scenario"]
    label = scenario.get("parameter") or "parameter"
    from handoff.xsim import scenarios as xs

    if xs.is_xsim(scenario["key"]):
        label = xs.build(scenario["key"], scenario.get("parameter_value")).value_label
    value = scenario.get("parameter_value")
    return {"capsule_key": key, "scenario": scenario["key"], "parameters": [{"name": scenario.get("parameter") or "parameter", "label": label, "value": value}],
            "mode": "carla", "max_points": SWEEP_MAX_POINTS, "min_points": SWEEP_MIN_POINTS, "default_points": 5,
            "note": "한 점마다 CARLA 작업 1개가 테스트 PC 실행기로 가요. 작업마다 CARLA를 비우고 시작해요."}


def _point_view(services: Services, tenant: str, point: dict) -> dict:
    from handoff import carla_jobs

    job = carla_jobs.get_job(services, tenant, point["job_id"]) if point.get("job_id") else None
    out = {"value": point["value"], "job_id": point.get("job_id"), "state": job["state"] if job else "failed", "state_label": job["state_label"] if job else "작업 없음",
           "progress": job["progress"] if job else 0.0, "message": job["message"] if job else "", "verdict": None, "passed": None, "min_gap_m": None,
           "contact_s": None, "min_ttc_s": None, "video": None}
    result = (job or {}).get("result")
    if job and job["state"] == "done" and result:
        judged = judge(result)
        out.update(verdict=result.get("verdict"), passed=judged["passed"] if judged else None, min_gap_m=result.get("min_gap_m"), contact_s=result.get("contact_s"),
                   min_ttc_s=result.get("min_ttc_s"), video=(job.get("video") or {}).get("url"), basis=judged["basis"] if judged else None)
    return out


def boundary_of(points: list[dict]) -> list[dict]:
    """Where the result flips between neighbouring judged points. The boundary lies inside the interval, not at a measured value."""
    judged = sorted((p for p in points if p.get("passed") is not None), key=lambda p: p["value"])
    out = []
    for a, b in zip(judged, judged[1:]):
        if a["passed"] != b["passed"]:
            between = [p for p in points if a["value"] < p["value"] < b["value"]]  # points that failed to run or are still running
            out.append({"from": a["value"], "to": b["value"], "from_passed": a["passed"], "to_passed": b["passed"], "unjudged_between": len(between)})
    return out


def sweeps_view(services: Services, key: str, tenant: str) -> dict:
    """The sweeps attached to the capsule, with each point's real CARLA job result as far as it has finished."""
    with _session(services, tenant) as session:
        cap = session.get(CapsuleRecord, key)
        if cap is None or cap.tenant_id != tenant:
            raise MissingCapsule(key)
        disp = session.get(CaseDispatchRecord, key)
        stored = json.loads(json.dumps(((disp.data or {}).get("sweeps") if disp is not None else None) or []))
    out = []
    for sweep in stored:
        points = [_point_view(services, tenant, p) for p in sweep["points"]]
        finished = [p for p in points if p["state"] in ("done", "failed")]
        out.append({**{k: v for k, v in sweep.items() if k != "points"}, "points": points, "boundary": boundary_of(points),
                    "finished": len(finished), "total": len(points), "done": len(finished) == len(points),
                    "judged": sum(1 for p in points if p["passed"] is not None), "failed": sum(1 for p in points if p["state"] == "failed")})
    return {"capsule_key": key, "sweeps": out}


def run_sweep(services: Services, key: str, tenant: str, *, by: str, parameter: str, start: float, end: float, steps: int) -> dict:
    """경계 탐색: queue one real CARLA job per value between start and end (same code, same seed); the PC runner empties CARLA before each job.

    Only while the capsule is still a draft: the sweep is part of what the test team sends. Each point is judged by `judge` (the existing verdict)."""
    import math
    import uuid

    from handoff import carla_jobs

    params = sweep_parameters(services, key, tenant)["parameters"]
    if parameter not in [p["name"] for p in params]:
        raise DispatchError("이 장면에서 바꿀 수 있는 값이 아니에요: " + str(parameter))
    start, end, steps = float(start), float(end), int(steps)
    if not (math.isfinite(start) and math.isfinite(end)) or not start < end:
        raise DispatchError("범위는 시작값 < 끝값이어야 해요")
    if not SWEEP_MIN_POINTS <= steps <= SWEEP_MAX_POINTS:
        raise DispatchError(f"점 개수는 {SWEEP_MIN_POINTS}~{SWEEP_MAX_POINTS}개예요 (점마다 CARLA 실행이 한 번씩 돌아요)")
    if any(not s["done"] for s in sweeps_view(services, key, tenant)["sweeps"]):
        raise DispatchError("아직 돌고 있는 경계 탐색이 있어요. 끝나거나 지운 다음에 새로 시작하세요")
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        disp = _dispatch_row(session, key, tenant)
        if disp.state != "draft":
            raise DispatchError("이미 개발팀에 전송한 캡슐이에요. 전송한 뒤에는 경계 탐색을 추가할 수 없어요")
        data = dict(record.data)
        scenario = row.manifest["scenario"]
        seed = int(row.manifest.get("seed", 0))
        version = data["current"]
    overrides = run_overrides(services, tenant, key, data, version)
    sweep_id = "sw_" + uuid.uuid4().hex[:8]
    values = [round(start + (end - start) * i / (steps - 1), 4) for i in range(steps)]
    points = []
    for i, value in enumerate(values):
        job = carla_jobs.enqueue(services, tenant, origin="sweep", scenario=scenario["key"], value=value, seed=seed, overrides=overrides, by=by, capsule_key=key,
                                 version=version, extra={"filename": f"경계 탐색 {i + 1}/{steps} · {parameter} {value}", "sweep_id": sweep_id, "sweep_index": i, "repeats": 1})
        points.append({"value": value, "job_id": job["id"]})
    label = next(p["label"] for p in params if p["name"] == parameter)
    entry = {"id": sweep_id, "parameter": parameter, "label": label, "start": start, "end": end, "steps": steps, "version": version, "seed": seed,
             "mode": "carla", "by": by, "at": codeflow.now(), "points": points}
    with _session(services, tenant) as session:
        disp = _dispatch_row(session, key, tenant)
        d = json.loads(json.dumps(disp.data or {}))
        d["sweeps"] = (d.get("sweeps") or [])[-(SWEEP_KEEP - 1):] + [entry]
        d.setdefault("history", []).append({"at": entry["at"], "by": by, "what": f"경계 탐색 시작 ({label} {start}~{end}, {steps}점, CARLA)"})
        disp.data = d
    return next(s for s in sweeps_view(services, key, tenant)["sweeps"] if s["id"] == sweep_id)


def delete_sweep(services: Services, key: str, tenant: str, *, by: str, sweep_id: str) -> dict:
    """Take a sweep out of the draft capsule. Points still waiting for the runner are cancelled; one already running is left to finish."""
    from handoff import carla_jobs

    with _session(services, tenant) as session:
        disp = _dispatch_row(session, key, tenant)
        if disp.state != "draft":
            raise DispatchError("이미 개발팀에 전송한 캡슐이에요. 전송한 뒤에는 지울 수 없어요")
        d = json.loads(json.dumps(disp.data or {}))
        gone = [s for s in d.get("sweeps") or [] if s["id"] == sweep_id]
        if not gone:
            raise DispatchError("그런 경계 탐색이 없어요")
        d["sweeps"] = [s for s in d["sweeps"] if s["id"] != sweep_id]
        d.setdefault("history", []).append({"at": codeflow.now(), "by": by, "what": "경계 탐색 지움"})
        disp.data = d
    for point in gone[0]["points"]:
        carla_jobs.cancel_queued(services, tenant, point["job_id"], "경계 탐색을 지워서 취소했어요")
    return sweeps_view(services, key, tenant)


def run_capsule(services: Services, key: str, tenant: str, *, by: str, target: str) -> dict:
    """The dev engineer runs the capsule they received: the current version on CARLA (runner queue) and/or in the local Python world.

    Nothing about the case's stage changes: these runs are for the developer to see the failure themselves.
    """
    if target not in RUN_TARGETS:
        raise DispatchError("실행 대상은 carla · local · both 중 하나예요")
    with _session(services, tenant) as session:
        row, record = _flow(session, key, tenant)
        disp = session.get(CaseDispatchRecord, key)
        if disp is None or disp.state != "sent":
            raise DispatchError("테스트팀이 아직 이 캡슐을 전송하지 않았어요")
        data = dict(record.data)
        scenario = row.manifest["scenario"]
        value, seed = scenario.get("parameter_value"), int(row.manifest.get("seed", 0))
        version = data["current"]
        capsule = _load(services, row)
    overrides = run_overrides(services, tenant, key, data, version)
    made = []
    if target in ("carla", "both"):
        from handoff import carla_jobs

        extra = {"filename": f"{version} 캡슐 실행 (개발팀)", "capsule_run": True, "repeats": 1}  # one run; repeat checks are not part of the capsule run
        job = carla_jobs.enqueue(services, tenant, origin="capsule_run", scenario=scenario["key"], value=value, seed=seed, overrides=overrides, by=by,
                                 capsule_key=key, version=version, extra=extra)
        made.append({"id": job["id"], "target": "carla", "version": version, "by": by, "at": codeflow.now(), "job_id": job["id"], "state": "queued"})
        _say(services, key, tenant, "dev_team", "carla_runner", "carla_job", f"{by}: 캡슐 {version} → CARLA 실행기 대기열 ({job['id']})", {"job": job["id"], "code_sha": job["code_sha"]})
    if target in ("local", "both"):
        made.append(_run_local(services, tenant, key, capsule, data, version, scenario["key"], value, seed, overrides, by))
    with _session(services, tenant) as session:
        disp = session.get(CaseDispatchRecord, key)
        d = json.loads(json.dumps(disp.data or {}))
        d["runs"] = (d.get("runs") or [])[-18:] + made
        disp.data = d
    return {"runs": made}


def _run_local(services: Services, tenant: str, key: str, capsule: Capsule, data: dict, version: str, scenario: str, value, seed: int,
               overrides: dict, by: str) -> dict:
    """The local side of the capsule, on the server: the zip's own scene in the local Python world (with its video), else the stack's Python world."""
    import uuid

    from handoff.xsim import service as xsim

    run_id = "lr_" + uuid.uuid4().hex[:10]
    entry = {"id": run_id, "target": "local", "version": version, "by": by, "at": codeflow.now()}
    try:
        if xsim.S.is_xsim(scenario):
            job = {"scenario": scenario, "value": value, "seed": seed, "overrides": overrides, "code_sha": codeflow.digest(json.dumps(overrides, sort_keys=True)),
                   "filename": f"{version} 캡슐 실행 (개발팀)"}
            run = xsim.local_run(job)
            entry.update(simulator=run.get("simulator"), verdict=run.get("verdict"), contact_s=run.get("contact_s"), min_gap_m=run.get("min_gap_m"),
                         fail_reason=run.get("fail_reason"), state="done")
            try:
                video = xsim.local_video(services, tenant, job, run=run)
                entry["video"] = {k: video.get(k) for k in ("id", "url", "simulator_label", "duration_s", "source_label", "how")}
            except Exception as exc:
                entry["video_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        else:
            result = codeflow.rerun_version(data, capsule, version)
            local = (result.get("kpi") or {}).get("local") or {}
            entry.update(simulator=result.get("simulator"), verdict=local.get("verdict"), contact_s=local.get("contact_s"), min_gap_m=local.get("min_gap_m"), state="done")
    except Exception as exc:
        entry.update(state="failed", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    _say(services, key, tenant, "dev_team", "local_sim", "capsule_local_run",
         f"{by}: 캡슐 {version} 로컬 실행 → {entry.get('verdict') or entry.get('error')}", {k: v for k, v in entry.items() if k != "video"})
    return entry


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
EVENT_STEPS = ("PersistHypotheses", "Approval", "SilSimulatorResult", "AnalysisReady", "VersionSent", "RerunDone", "CapsuleSent")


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


def _say(services: Services, capsule_key: str, tenant: str, sender: str, to: str, kind: str, summary: str, raw: dict | None) -> None:
    """A message between agents or teams. The case page shows these as the A2A timeline."""
    services.audit.write(capsule_key=capsule_key, task_id="", actor=sender, tool_name=kind, arguments={"to": to}, decision="sent",
                         reason=summary[:2000], result=json.loads(json.dumps(raw, default=str)) if raw is not None else None, tenant_id=tenant)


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
    record = session.get(CaseFlowRecord, row.capsule_key)
    flow = record.data if record is not None else None
    if flow is not None:
        capsule_scenario = row.manifest["scenario"]["key"]
        flow = {**flow, "carla": {"file": f"{capsule_scenario}_sil_carla_{flow['current']}.json", "bundle": f"{capsule_scenario}_{flow['current']}_code.json",
                                  "command": f"python -m handoff.rerun_local {capsule_scenario}_{flow['current']}_code.json --backend carla --level sil -o {capsule_scenario}_sil_carla_{flow['current']}.json"}}
    dispatch = _dispatch_of(session, row.capsule_key)
    stage = codeflow.stage_of(row.status, record.data if record is not None else None)
    if dispatch["state"] == "draft":
        stage = {"index": 2, "state": "draft", "turn": "test", "label": "캡슐 동봉 중 (테스트팀)", "tone": "warning"}
    return {
        "flow": flow,
        "dispatch": dispatch,
        "stage": stage,
        "sources": row.manifest.get("sources") or {},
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
        "adapters": simadapters_provenance(row.manifest, row.result),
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
        "stage": view["stage"],
        "version": (view["flow"] or {}).get("current"),
        "round": (view["flow"] or {}).get("round"),
        "sources": view["sources"],
        "kpi": {mode: codeflow.kpi(row.result.get(mode) or {}) for mode in ("local", "sil")},
        "headline": ((view["flow"] or {}).get("analyses") or [{}])[-1].get("headline"),
        "dispatch": ({**{k: (view["dispatch"] or {}).get(k) for k in ("state", "severity", "sent_by", "sent_at")}, "triage": ((view["dispatch"] or {}).get("triage") or {}).get("verdict")}
                     if view["dispatch"] else None),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
