"""Cloud SIL timing failure: ingest, reproduce, diagnose, verify, hand off.

The capsule kind is "timing". The SIL run is the same stack under cloud-like
load (esmini + CloudContentionWorkload until the CARLA adapter records real
cloud timing). Everything after ingest only reads the capsule.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from our_product import capsule_builder, replay_engine, verification
from our_product.evidence_agent import investigate
from p1_investigation.diagnosis import ExperimentProposal
from sil_core.errors import PlatformError
from sil_core.orm import Capsule, Experiment, Hypothesis
from sil_core.rules import assert_transition
from p0_capsule.store import capsule_object_key

REPO = Path(__file__).resolve().parents[1]
CAPSULE_ROOT = REPO / "var" / "capsules"
LANES = [
    ("planning.data_age_ms", "Planning 입력 데이터 나이", "ms"),
    ("planning.skipped_messages", "건너뛴 최신 메시지 수", "개"),
    ("perception.latency_ms", "Perception 결과 도착 지연", "ms"),
    ("planning.target_accel", "Planning 목표 가속도", "m/s²"),
    ("world.gap_m", "앞차와 간격", "m"),
    ("world.ego_speed", "자차 속도", "m/s"),
]
VIEW_MODES = {
    "local": {"workload": "local"},
    "cloud": {"workload": "cloud_contention"},
    "replay": {"timeline": True},
    "replay-latest": {"timeline": True, "consumption": "latest"},
    "replay-guard": {"timeline": True, "staleness_guard": True},
}


def runner_for(service):
    from evaluation.scenario_runner import run, run_isolated

    if service.esmini is not None:
        home = str(service.esmini)
        return "esmini", (lambda **kw: run_isolated(home=home, **kw))
    return "kinematic", (lambda **kw: run(**kw))


WORKLOAD_LABELS = {
    "cloud_contention": "클라우드 부하 (로그 수집·모듈 경합)",
    "cloud_overload": "클라우드 과부하 (노드 기아)",
}


def ingest(service, session, *, tenant_id: str, project_id: str, actor: str, now, workload: str = "cloud_contention") -> Capsule:
    if workload not in WORKLOAD_LABELS:
        raise PlatformError("bad_workload", "workload는 " + ", ".join(WORKLOAD_LABELS), 400)
    simulator, runner = runner_for(service)
    cloud = runner(simulator=simulator, workload=workload)
    report = investigate(cloud)
    llm = None
    if service.llm is not None:
        from our_product import llm_investigator

        llm = llm_investigator.investigate(cloud, api_key=service.llm["api_key"], model=service.llm.get("model"))
    capsule_id = str(uuid.uuid4())
    run_id = f"RUN_{capsule_id[:6].upper()}"
    environment = {"label": f"AWS CARLA 대역 ({simulator} + {WORKLOAD_LABELS[workload]})", "simulator": simulator,
                   "workload": workload, "real_cloud": False}
    files = capsule_builder.build(cloud, report, run_id=run_id, environment=environment)
    folder = capsule_builder.write(CAPSULE_ROOT / f"capsule_{run_id}", files)
    document = _document(cloud, report, files, capsule_id=capsule_id, tenant_id=tenant_id, project_id=project_id,
                         run_id=run_id, folder=folder, simulator=simulator)
    object_key = capsule_object_key(tenant_id, capsule_id, 1)
    document["artifact_uris"] = {"capsule": service.store.uri(object_key), "folder": str(folder)}
    document["llm_investigation"] = llm
    service.store.put_json(object_key, document)
    capsule = Capsule(id=capsule_id, tenant_id=tenant_id, project_id=project_id, status="investigating", owner="sil-team",
                      baseline_run_id=run_id, current_revision=1, root_cause_hypothesis_id=None,
                      flow_state="DeliverPackage", raw_log_key=object_key, created_at=now)
    session.add(capsule)
    service._add_revision(session, capsule, document, object_key, now)
    session.add(Hypothesis(
        id=str(uuid.uuid4()), capsule_id=capsule_id, dedupe_key="initial:signal", revision=1, target_module="planning",
        statement=document["initial_hypothesis"]["statement"], prediction=None, state="proposed",
        rationale="증거 에이전트가 고른 검증 전 가설.", source="evidence_agent",
        evidence_topics=["planning.data_age_ms", "planning.skipped_messages"], created_at=now, updated_at=now))
    for state in ("IngestFailure", "SliceAndBacktrace", "BuildCapsule", "DeliverPackage"):
        service._audit(session, capsule_id, actor, state, {"source": "timing", "run_id": run_id})
    if llm is not None:
        service._audit(session, capsule_id, f"llm:{llm.get('model')}", "LLMInvestigation",
                       {"used": llm.get("used"), "agrees_with_rule": llm.get("agrees_with_rule"), "error": llm.get("error")})
    return capsule


def _document(cloud, report, files, *, capsule_id, tenant_id, project_id, run_id, folder, simulator) -> dict:
    from our_product.signal_analyzer import series

    a = cloud["assertion"]
    window = report.window
    failure = a["failure_time_s"] or window["t_end"]
    view = {"t_start": round(max(window["t_start"], failure - 4.0), 2), "t_end": round(failure + 0.5, 2)}
    data = series(cloud["perception"], cloud["planning"], cloud["truth"], view["t_start"], view["t_end"])
    stale = report.stale
    first = stale[0] if stale else None
    table = [
        {"t_ms": round(r["execution_start"] * 1000), "latest": r["state_snapshot"]["latest_available_id"],
         "consumed": r["consumed_message_id"], "age_ms": r["state_snapshot"]["data_age_ms"],
         "deadline_miss": r["state_snapshot"]["deadline_miss"],
         "target_accel": r["output_payload"]["target_acceleration"]}
        for r in cloud["planning"]
        if (first["t"] - 0.15 if first else (window["first_anomaly_t"] or failure - 2.5)) <= r["execution_start"]
        <= (first["t"] + 0.35 if first else (window["first_anomaly_t"] or failure - 2.5) + 0.5)
    ]
    budget = report.budget
    one_line = (f"t={failure}s 끼어든 차와 접촉 (충돌 속도 {a['impact_speed_mps']} m/s). "
                + (f"Planning이 새 메시지가 있는데 {first['consumed']}를 {len(stale)}회 소비했다. " if first else "")
                + f"판정: {'코드 결함' if budget['classification'] == 'code_defect' else '환경 문제' if budget['classification'] == 'environment_problem' else '미정'} → {budget['route_to']}")
    return {
        "capsule_id": capsule_id, "tenant_id": tenant_id, "project_id": project_id, "revision": 1, "status": "sealed",
        "owner": "sil-team", "baseline_run_id": run_id, "root_cause": None, "selection_tags": ["failure", "timing"],
        "source": {"kind": "timing", "simulator": f"cloud SIL · {simulator}", "sample": False,
                   "label": files["manifest.json"]["source_environment"]["label"]},
        "failure_context": {"scenario_id": files["manifest.json"]["scenario_id"], "requirement_id": a["requirement_id"],
                            "failure_time_s": failure, "failure_kind": "collision", "observed_behavior": one_line,
                            "expected_behavior": "끼어든 차와 접촉하지 않는다", "min_ttc_s": a["min_ttc_s"], "ttc_limit_s": a["ttc_limit_s"]},
        "window": view,
        "suspicious_window": {"t_start": window["first_anomaly_t"] or view["t_start"], "t_end": failure},
        "timing_budget": budget,
        "summary_card": {"failure_time_s": failure,
                         "priority_module": "Planning" if budget["classification"] != "environment_problem" else "Environment",
                         "priority_module_key": "planning" if budget["classification"] != "environment_problem" else "environment",
                         "route_to": budget["route_to"], "classification": budget["classification"],
                         "reproduction": "로컬 맥락 없이는 PASS", "revision_label": "01"},
        "failure_summary": (
            f"같은 커밋이 개발자 esmini에서는 통과하고 클라우드 SIL에서 t={failure}s 충돌했다. "
            + " ".join(s["summary"] + "." for s in report.steps[1:6])
        ),
        "trace": {"lanes": [{"topic": t, "label": l, "unit": u, "samples": [s for s in data[t] if s["v"] is not None]} for t, l, u in LANES],
                  "marker": {"t": failure, "label": "충돌"}},
        "timing_table": table,
        "evidence_steps": report.steps,
        "findings": [f.__dict__ for f in report.findings],
        "initial_hypothesis": {"target_module": "planning", "statement": budget["reason"]},
        "manifest": {**files["manifest.json"], "simulator": simulator, "seed": cloud["meta"]["seed"],
                     "scenario_file": "aeb_cutin_137.xosc", "ego_speed_kmh": 60.0, "cut_in_distance_m": 12.0, "lead_decel_mps2": 6.0},
        "capsule_files": files,
        "capsule_folder": str(folder),
    }


def _cached(runner):
    import json as _json

    memo: dict[str, dict] = {}

    def call(**kwargs):
        key = _json.dumps({k: v for k, v in kwargs.items() if v not in (None, False)}, sort_keys=True, default=str)
        if key not in memo:
            memo[key] = runner(**kwargs)
        return memo[key]

    return call


def reproduce(service, session, capsule, revision, actor: str):
    simulator, runner = runner_for(service)
    runner = _cached(runner)
    result = replay_engine.reproduce(revision.document["capsule_files"], runner, simulator=simulator)
    llm = None
    if service.llm is not None:
        from our_product import llm_reproducer

        llm = llm_reproducer.reproduce(revision.document["capsule_files"], runner, simulator=simulator,
                                       api_key=service.llm["api_key"], model=service.llm.get("model"))
    payload = {"summary": result.summary, "variability": "재현됨" if result.verdict == "reproduced" else "재현 안 됨",
               "implementation": result.implementation, "agent": "reproduction_agent",
               "reproduction_verdict": result.verdict, "rows": result.rows, "steps": result.steps, "fidelity": result.fidelity,
               "llm": llm}
    row = session.query(Experiment).filter_by(capsule_id=capsule.id, dedupe_key="repro:timing").one_or_none()
    verdict = "fail" if result.verdict == "reproduced" else None
    if row is None:
        session.add(Experiment(
            id=str(uuid.uuid4()), capsule_id=capsule.id, hypothesis_id=None, parent_experiment_id=None,
            snapshot_id=service._snapshot_id(session, revision), dedupe_key="repro:timing", name="capsule-context-replay",
            mode="open_loop", changeset={"kind": "timing", "consumption": "recorded"}, execution_status="succeeded",
            verdict=verdict, approval_status="not_required", task_token=None, result=payload, phase="P1", created_at=service_now()))
    else:
        row.verdict, row.result = verdict, payload
    capsule.flow_state = "Reproduce"
    service._audit(session, capsule.id, actor, "Reproduce", {"agent": "reproduction_agent", "verdict": result.verdict})
    if llm is not None:
        service._audit(session, capsule.id, f"llm:{llm.get('model')}", "LLMReproduction",
                       {"used": llm.get("used"), "agrees_with_rule": llm.get("agrees_with_rule"), "error": llm.get("error")})


def diagnose(service, session, capsule, revision, actor: str):
    from p1_investigation.diagnosis import Finding as DiagFinding

    now = service_now()
    repro = session.query(Experiment).filter_by(capsule_id=capsule.id, dedupe_key="repro:timing").one_or_none()
    naive_pass = bool(repro and any(r["run"].startswith("로컬 재실행") and r["verdict"] == "PASS" for r in repro.result.get("rows", [])))
    for f in revision.document["findings"]:
        state = f["state"]
        rationale = f["statement"]
        if f["key"] == "planning_logic" and naive_pass:
            state, rationale = "rejected", "같은 커밋이 최신 입력을 받는 로컬 실행에서 통과했다. 판단 로직 단독 결함으로 보기 어렵다."
        service._apply_finding(session, capsule, DiagFinding(
            module=f["module"], dedupe_key=f"cause:{f['key']}", statement=f["statement"], prediction=None, state=state,
            rationale=rationale, evidence_topics=["planning.data_age_ms", "perception.latency_ms"]), revision.revision, now)
    session.flush()
    for key, spec in verification.EXPERIMENTS.items():
        exists = session.query(Hypothesis).filter_by(capsule_id=capsule.id, dedupe_key=f"cause:{spec['hypothesis']}").one_or_none()
        if exists is None:
            continue
        service._ensure_proposal(session, capsule, revision, ExperimentProposal(
            dedupe_key=f"compare:{key}", name=spec["name"], mode="replay", hypothesis_key=f"cause:{spec['hypothesis']}",
            changeset={**spec["changeset"], "experiment": key}, prediction=spec["prediction"]), repro, now)
    capsule.flow_state = "WaitForGpuApproval"
    service._audit(session, capsule.id, actor, "Diagnose", {"modules": [f["module"] for f in revision.document["findings"]]})
    service._audit(session, capsule.id, actor, "DesignExperiment", {"count": len(verification.EXPERIMENTS)})


def run_experiment(service, session, capsule, experiment, actor: str):
    simulator, runner = runner_for(service)
    revision = service._revision(session, capsule)
    key = experiment.changeset["experiment"]
    outcome = verification.run_experiment(key, revision.document["capsule_files"], runner, simulator=simulator)
    experiment.execution_status, experiment.verdict = outcome["execution_status"], outcome["verdict"]
    experiment.result = {**(experiment.result or {}), **outcome}
    now = service_now()
    hyp = session.get(Hypothesis, experiment.hypothesis_id) if experiment.hypothesis_id else None
    if hyp is not None and outcome["verdict"] == "pass" and hyp.state in ("testing", "inconclusive"):
        assert_transition(hyp.state, "supported")
        hyp.state, hyp.rationale, hyp.updated_at = "supported", verification.EXPERIMENTS[key]["rationale"], now
    if key == "consume-latest" and outcome["verdict"] == "pass":
        perc = session.query(Hypothesis).filter_by(capsule_id=capsule.id, dedupe_key="cause:perception_latency").one_or_none()
        if perc is not None and perc.state in ("proposed", "testing", "inconclusive"):
            perc.state, perc.updated_at = "rejected", now
            perc.rationale = "Perception 지연을 그대로 두고 최신 메시지만 소비하게 하니 통과했다. 지연만으로는 실패하지 않는다."
    capsule.flow_state = "UpdateHypotheses"
    service._audit(session, capsule.id, actor, "RunSimulation", {"experiment_id": experiment.id, "implementation": outcome["implementation"]})
    service._audit(session, capsule.id, actor, "UpdateHypotheses", {"verdict": outcome["verdict"]})


def handoff_sections(document: dict, experiments: list) -> dict:
    done = {e.changeset.get("experiment"): e for e in experiments if e.changeset.get("kind") == "timing" and e.verdict
            and e.changeset.get("experiment")}
    repro = next((e for e in experiments if e.dedupe_key == "repro:timing"), None)
    evidence = "; ".join(f"{e.name}: {e.verdict.upper()}" for e in done.values()) or "검증 실험을 아직 돌리지 않았다."
    budget = document.get("timing_budget") or {}
    env = budget.get("classification") == "environment_problem"
    key = "environment_timing" if env else "planning_input_staleness"
    finding = next((f for f in document.get("findings", []) if f["key"] == key), None)
    supported = any(e.verdict == "pass" and verification.EXPERIMENTS[k]["hypothesis"] == key for k, e in done.items())
    common = ["root_cause는 받은 쪽이 확정하기 전까지 null이다.",
              "클라우드 실행은 실제 AWS CARLA가 아니라 esmini에 클라우드 워크로드를 건 대역이다. CARLA adapter가 같은 텔레메트리를 남기면 바꾼다.",
              f"타이밍 예산은 {budget.get('budget', {}).get('source', '데모 값')}이다. 프로젝트의 실제 ECU 사양으로 바꿔야 판정이 의미를 가진다."]
    if env:
        uncertainties = common + ["Planning 쪽 오래된 입력 감시가 있으면 이 환경에서도 통과했다. 환경을 고친 뒤에도 감시를 둘지는 개발팀과 정한다."]
        tasks = ["클라우드 노드에서 Perception을 굶긴 원인(로그 업로더, 이웃 작업, 인스턴스 크기)을 찾는다.",
                 "ECU 예산을 넘는 실행은 SIL 결과에서 '환경 무효'로 표시한다.",
                 "환경을 고친 뒤 같은 시나리오를 다시 돌린다."]
    else:
        uncertainties = common + ["Planning 입력 캐시가 왜 갱신되지 않았는지(스레드 기아, 락, 큐 정책)는 캡슐만으로 가를 수 없다."]
        tasks = ["Planning 입력을 읽는 경로(캐시 갱신 스레드, 메시지 큐 정책)를 개발자가 검토한다.",
                 "오래된 입력 감시(150 ms)를 넣을지, 소비 경로를 고칠지 정한다.",
                 "다른 부하 구간·시드에서 캡슐 재생을 반복한다."]
    return {
        "to_team": budget.get("route_to", "개발팀"),
        "to_module": "environment" if env else "planning",
        "classification": budget.get("classification"),
        "classification_reason": budget.get("reason"),
        "supported_hypothesis": {"state": "supported" if supported else "proposed", "state_label": "지지" if supported else "검증 전",
                                 "text": finding["statement"] if finding else budget.get("reason", "")},
        "experiment_evidence": evidence,
        "uncertainties": uncertainties,
        "remaining_tasks": tasks,
        "artifacts": [{"name": name, "present": True} for name in document["capsule_files"]]
        + [{"name": "로컬 재현 결과", "present": bool(repro)}],
    }


def open_viewer(service, document: dict, mode: str) -> dict:
    from evaluation.scenario_runner import open_viewer as spawn

    if mode not in VIEW_MODES:
        raise PlatformError("bad_mode", "mode는 " + ", ".join(VIEW_MODES), 400)
    spec = VIEW_MODES[mode]
    kwargs = {"home": str(service.esmini), "workload": spec.get("workload", "local"),
              "consumption": spec.get("consumption"), "staleness_guard": spec.get("staleness_guard", False)}
    command = f"py -m evaluation.scenario_runner --play --workload {kwargs['workload']}"
    if spec.get("timeline"):
        path = Path(document["capsule_folder"]) / "execution_timeline.json"
        kwargs["timeline_path"] = str(path)
        command = f"py -m evaluation.scenario_runner --play --timeline {path}"
        if spec.get("consumption"):
            command += f" --consumption {spec['consumption']}"
        if spec.get("staleness_guard"):
            command += " --staleness-guard"
    return {"pid": spawn(**kwargs), "command": command, "mode": mode}


def service_now():
    from backend.service import _now

    return _now()
