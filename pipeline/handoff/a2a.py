"""A2A between the test-team agent and the dev-team agent (Google A2A concepts, minimal).

Why: logs are big and scattered, so a developer digs by hand. Here each side has an agent that
knows its own records and answers the other side's request with exactly what was asked for,
with every claim pointing at the record it came from.

Two agents, each with an Agent Card and a JSON-RPC 2.0 endpoint:
  test  (테스트팀 증거 에이전트)  skill request_evidence: a window of a stored run (trace excerpt of the
        requested signals, the video of that exact code with the clip's timestamps, a Korean summary
        where every claim cites record file + field/row).
  dev   (개발팀 코드 변경 에이전트) skill explain_change: what changed between two code versions
        (diff, which parameters, where they are used, why the developer changed them).

  GET  /v1/a2a/agents                              both Agent Cards
  GET  /v1/a2a/{agent}/.well-known/agent.json      one Agent Card
  POST /v1/a2a/{agent}                             JSON-RPC: tasks/send, tasks/get
  GET  /v1/capsules/{key}/a2a/tasks                the stored exchanges of a case (request + response JSON)
  GET  /v1/a2a/tasks/{task_id}/artifacts/{name}    an artifact file (trace_excerpt.csv/.json, changes.diff)

The workflow sends these itself (workflow.py): a case opens or a rerun fails -> the dev agent asks
the test agent for evidence; a version is sent or a file uploaded -> the test agent asks the dev
agent to explain the change. Automatic calls go through handle(), the same code the HTTP endpoint runs.
Answers are built from stored records by code (deterministic, no LLM), so nothing is made up.
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from datetime import datetime, timezone

from handoff import codeflow, kpi_eval
from handoff import videos as video_index
from handoff.resources import object_key

PROTOCOL_VERSION = "0.2.5"
SIGNALS = ("ego_speed", "request", "gap", "lateral", "speed", "rel_speed", "ttc", "sensor_frame", "visible")
DEFAULT_SIGNALS = ("ego_speed", "request", "gap", "lateral", "rel_speed", "ttc", "sensor_frame")
SIGNAL_KO = {"ego_speed": "자차 속도(m/s)", "request": "가감속 요청(m/s²)", "gap": "앞차까지 간격(m)", "lateral": "옆 거리(m)", "speed": "상대 차 속도(m/s)",
             "rel_speed": "접근 속도(m/s)", "ttc": "TTC(초)", "sensor_frame": "라이다 프레임", "visible": "보이는 차"}
MAX_ROWS = 400
JSONRPC_PARSE, JSONRPC_INVALID, JSONRPC_METHOD, JSONRPC_PARAMS, TASK_NOT_FOUND = -32700, -32600, -32601, -32602, -32001

AGENTS = {
    "test": {
        "name": "테스트팀 SIL 증거 에이전트",
        "description": "테스트팀의 실행 기록(SIL 기록 파일, 서버 재실행, CARLA·esmini 녹화)을 알고 있어요. 요청한 케이스·코드 버전·시간 구간·신호만 골라 "
                       "트레이스 발췌, 그 코드의 영상 구간, 근거가 달린 한국어 요약으로 돌려줘요.",
        "skills": [{
            "id": "request_evidence", "name": "증거 요청",
            "description": "케이스와 코드 버전(또는 code_sha), 시간 구간(충돌·제동 요청 기준 앞뒤 몇 초), 필요한 신호를 받아 저장된 실행 기록에서 그 부분만 꺼내 줘요.",
            "tags": ["sil", "trace", "video", "evidence"],
            "examples": ["cut_in 케이스 v1 SIL 실행에서 충돌 2초 전부터 0.5초 뒤까지 자차 속도·간격·TTC만 줘"],
            "inputModes": ["application/json"], "outputModes": ["application/json", "text/csv", "text/plain"],
            "inputSchema": {"case_id": "capsule_key", "version": "v1 | v2 ... (없으면 지금 버전)", "code_sha": "선택: 이 코드 해시의 버전",
                            "run": "sil | local", "window": {"around": "contact | brake_request | min_gap", "before_s": 2.0, "after_s": 0.5},
                            "signals": list(SIGNALS)},
        }],
    },
    "dev": {
        "name": "개발팀 코드 변경 에이전트",
        "description": "개발팀이 보낸 코드 버전과 올린 파일을 알고 있어요. 두 버전 사이에 무엇이 바뀌었는지(diff, 바뀐 파라미터, 쓰이는 줄, 바꾼 이유)를 근거와 함께 돌려줘요.",
        "skills": [{
            "id": "explain_change", "name": "변경 설명",
            "description": "케이스와 두 코드 버전(또는 올린 파일)을 받아 바뀐 파일·줄·상수와 그 이유, 테스트팀이 볼 포인트를 줘요.",
            "tags": ["code", "diff", "parameters"],
            "examples": ["cut_in 케이스 v1 → v2에서 뭐가 바뀌었어?"],
            "inputModes": ["application/json"], "outputModes": ["application/json", "text/x-diff", "text/plain"],
            "inputSchema": {"case_id": "capsule_key", "from_version": "v1", "to_version": "v2", "upload_id": "선택: 올린 파일 id"},
        }],
    },
}
SKILL_OWNER = {"request_evidence": "test", "explain_change": "dev"}


class A2AError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def agent_card(agent: str, base_url: str = "") -> dict:
    spec = AGENTS[agent]
    return {
        "name": spec["name"], "description": spec["description"], "url": f"{base_url.rstrip('/')}/v1/a2a/{agent}", "version": "1.0.0",
        "protocolVersion": PROTOCOL_VERSION, "preferredTransport": "JSONRPC",
        "provider": {"organization": "NewEra-ADS handoff (" + ("테스트팀" if agent == "test" else "개발팀") + ")"},
        "capabilities": {"streaming": False, "pushNotifications": False, "stateTransitionHistory": True},
        "defaultInputModes": ["application/json", "text/plain"], "defaultOutputModes": ["application/json", "text/plain"],
        "skills": spec["skills"],
    }


# ---------------------------------------------------------------- JSON-RPC

def handle(services, tenant: str, agent: str, body, *, trigger: str = "api") -> dict:
    """One JSON-RPC request to one agent -> the JSON-RPC response. Every tasks/send is stored."""
    rid = body.get("id") if isinstance(body, dict) else None
    try:
        if agent not in AGENTS:
            raise A2AError(JSONRPC_METHOD, f"no agent {agent}")
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
            raise A2AError(JSONRPC_INVALID, "JSON-RPC 2.0 요청이 아니에요")
        params = body.get("params") or {}
        if body["method"] in ("tasks/send", "message/send"):
            return {"jsonrpc": "2.0", "id": rid, "result": _send(services, tenant, agent, body, params, trigger)}
        if body["method"] == "tasks/get":
            task = get_task(services, tenant, str(params.get("id") or ""))
            if task is None:
                raise A2AError(TASK_NOT_FOUND, "task not found")
            return {"jsonrpc": "2.0", "id": rid, "result": task["response"].get("result")}
        raise A2AError(JSONRPC_METHOD, f"method not found: {body['method']}")
    except A2AError as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": exc.code, "message": str(exc)}}


def _parts(message: dict) -> tuple[dict, str]:
    data, text = {}, []
    for part in message.get("parts") or []:
        kind = part.get("type") or part.get("kind")
        if kind == "data" and isinstance(part.get("data"), dict):
            data.update(part["data"])
        elif kind == "text":
            text.append(str(part.get("text") or ""))
    return data, " ".join(text).strip()


def _send(services, tenant: str, agent: str, body: dict, params: dict, trigger: str) -> dict:
    message = params.get("message") or {}
    data, text = _parts(message)
    skill = data.get("skill") or (params.get("metadata") or {}).get("skill")
    if skill not in SKILL_OWNER:
        raise A2AError(JSONRPC_PARAMS, f"skill이 없어요. 이 에이전트의 skill: {', '.join(s['id'] for s in AGENTS[agent]['skills'])}")
    if SKILL_OWNER[skill] != agent:
        raise A2AError(JSONRPC_PARAMS, f"{skill}은(는) {AGENTS[SKILL_OWNER[skill]]['name']}의 skill이에요")
    case_id = data.get("case_id") or params.get("sessionId")
    if not case_id:
        raise A2AError(JSONRPC_PARAMS, "case_id가 필요해요")
    task_id = str(params.get("id") or "task-" + uuid.uuid4().hex[:12])
    if get_task(services, tenant, task_id) is not None:
        raise A2AError(JSONRPC_PARAMS, f"task id {task_id}는 이미 있어요")
    sender = (params.get("metadata") or {}).get("from_agent") or "external"
    history = [{**message, "role": message.get("role") or "user"}]
    try:
        out = (request_evidence if skill == "request_evidence" else explain_change)(services, tenant, task_id, {**data, "case_id": case_id})
        state, reply, artifacts, meta = "completed", out["summary"], out["artifacts"], out["meta"]
    except LookupError as exc:  # the records do not have it (yet): say so instead of guessing
        state, reply, artifacts, meta = "failed", str(exc), [], {}
    status_message = {"role": "agent", "parts": [{"type": "text", "text": reply}]}
    task = {"id": task_id, "sessionId": case_id, "status": {"state": state, "message": status_message, "timestamp": now()},
            "artifacts": artifacts, "history": history, "metadata": {"skill": skill, "from_agent": sender, "to_agent": agent, "trigger": trigger, **meta}}
    response = {"jsonrpc": "2.0", "id": body.get("id"), "result": task}
    _store(services, tenant, task_id, case_id, sender, agent, skill, state, trigger, body, response, reply)
    return task


def send(services, tenant: str, *, sender: str, to: str, skill: str, data: dict, text: str, trigger: str) -> dict:
    """An agent of this app calls the other one: the JSON-RPC request it would POST, run through handle()."""
    body = {"jsonrpc": "2.0", "id": "rpc-" + uuid.uuid4().hex[:8], "method": "tasks/send",
            "params": {"id": "task-" + uuid.uuid4().hex[:12], "sessionId": data.get("case_id"),
                       "message": {"role": "user", "parts": [{"type": "text", "text": text}, {"type": "data", "data": {"skill": skill, **data}}]},
                       "metadata": {"from_agent": sender, "skill": skill}}}
    return handle(services, tenant, to, body, trigger=trigger)


# ---------------------------------------------------------------- storage

def _store(services, tenant, task_id, case_id, sender, agent, skill, state, trigger, request, response, summary) -> None:
    from handoff.db import A2ATaskRecord

    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        session.add(A2ATaskRecord(id=task_id, tenant_id=tenant, capsule_key=str(case_id)[:64], from_agent=str(sender)[:32], to_agent=agent, skill=skill,
                                  state=state, trigger=trigger[:64], request=json.loads(json.dumps(request, default=str)),
                                  response=json.loads(json.dumps(response, default=str)), summary=summary[:4000]))
        session.commit()
    finally:
        session.close()


def _row(row) -> dict:
    return {"id": row.id, "capsule_key": row.capsule_key, "from_agent": row.from_agent, "to_agent": row.to_agent, "skill": row.skill, "state": row.state,
            "trigger": row.trigger, "summary": row.summary, "request": row.request, "response": row.response,
            "created_at": row.created_at.isoformat() if row.created_at else None}


def get_task(services, tenant: str, task_id: str) -> dict | None:
    from handoff.db import A2ATaskRecord

    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        row = session.get(A2ATaskRecord, task_id)
        return _row(row) if row is not None and row.tenant_id == tenant else None
    finally:
        session.close()


def list_tasks(services, tenant: str, capsule_key: str) -> list[dict]:
    from handoff.db import A2ATaskRecord

    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        rows = session.query(A2ATaskRecord).filter(A2ATaskRecord.tenant_id == tenant, A2ATaskRecord.capsule_key == capsule_key).order_by(A2ATaskRecord.created_at).all()
        return [_row(r) for r in rows]
    finally:
        session.close()


ARTIFACT_TYPES = {"trace_excerpt.csv": "text/csv", "trace_excerpt.json": "application/json", "changes.diff": "text/x-diff"}


def artifact(services, tenant: str, task_id: str, name: str) -> tuple[bytes, str] | None:
    task = get_task(services, tenant, task_id)
    if task is None or name not in ARTIFACT_TYPES:
        return None
    try:
        return services.objects.get_bytes(object_key(tenant, task["capsule_key"], f"a2a/{task_id}/{name}")), ARTIFACT_TYPES[name]
    except Exception:
        return None


def _put(services, tenant: str, case_id: str, task_id: str, name: str, data: bytes) -> dict:
    services.objects.put_bytes(object_key(tenant, case_id, f"a2a/{task_id}/{name}"), data, ARTIFACT_TYPES[name])
    return {"type": "file", "file": {"name": name, "mimeType": ARTIFACT_TYPES[name], "uri": f"/v1/a2a/tasks/{task_id}/artifacts/{name}", "bytes": len(data)}}


# ---------------------------------------------------------------- case data

def _case(services, tenant: str, case_id: str):
    from handoff.db import CapsuleRecord, CaseFlowRecord
    from handoff.workflow import _load

    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        row = session.get(CapsuleRecord, case_id)
        if row is None or row.tenant_id != tenant:
            raise LookupError(f"케이스 {case_id}가 없어요")
        record = session.get(CaseFlowRecord, case_id)
        flow = record.data if record is not None else {"versions": [{"version": "v1", "files": {}}], "current": "v1", "reruns": [], "analyses": []}
        return row, flow, _load(services, row)
    finally:
        session.close()


def _version(flow: dict, version: str | None, sha: str | None) -> str:
    if sha:
        for item in flow["versions"]:
            if codeflow.code_sha(flow, item["version"]) == sha:
                return item["version"]
        raise LookupError(f"code_sha {sha}인 버전이 이 케이스에 없어요")
    version = version or flow.get("current") or "v1"
    if version not in {v["version"] for v in flow["versions"]}:
        raise LookupError(f"{version} 버전이 이 케이스에 없어요")
    return version


def _run_record(services, tenant: str, row, flow: dict, capsule, version: str, run: str) -> dict:
    """{"ticks", "kpi", "source", "label"}: the stored record of that version's run, the newest first."""
    from handoff.api import simphera_runs

    if version == "v1":
        sources = row.manifest.get("sources") or {}
        name = sources.get(run)
        path = simphera_runs().get(name[:-5]) if name and name.endswith(".json") else None
        if path is not None:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("ticks"):
                return {"ticks": record["ticks"], "kpi": record, "source": f"fidelity/records/{path.name}",
                        "label": f"v1 {run.upper()} 원본 기록 ({record.get('simulator')})"}
        side = capsule.result.sil if run == "sil" else capsule.result.local
        ticks = [t.model_dump() for t in (capsule.sil_ticks if run == "sil" else capsule.local_ticks)]
        return {"ticks": ticks, "kpi": side.model_dump(), "source": object_key(tenant, row.capsule_key, f"telemetry/{run}.csv"),
                "label": f"v1 {'SIL' if run == 'sil' else '로컬'} 실행 ({side.simulator})"}
    entries = [r for r in flow.get("reruns") or [] if r["version"] == version and run in (r.get("kpi") or {})]
    if not entries:
        raise LookupError(f"{version}의 {'SIL' if run == 'sil' else '로컬'} 실행 기록이 아직 없어요. 테스트팀이 {version}를 재실행하면 생겨요.")
    entry = entries[-1]
    key = object_key(tenant, row.capsule_key, f"reruns/{entry['id']}.json")
    stored = json.loads(services.objects.get_bytes(key).decode())
    return {"ticks": stored["ticks"][run], "kpi": entry["kpi"][run], "source": f"reruns/{entry['id']}.json",
            "label": f"{version} {'서버 재실행' if entry['source'] == 'server' else 'CARLA 재실행'} ({entry['simulator']}, {'SIL' if run == 'sil' else '로컬'} 조건)"}


def _anchor(rec: dict, around: str) -> tuple[float, str]:
    k = rec["kpi"]
    if around == "brake_request" and k.get("brake_request_s") is not None:
        return float(k["brake_request_s"]), "brake_request_s"
    if around in ("contact", "brake_request") and k.get("contact_s") is not None:
        return float(k["contact_s"]), "contact_s"
    if k.get("brake_request_s") is not None and around != "min_gap":
        return float(k["brake_request_s"]), "brake_request_s"
    best = min(range(len(rec["ticks"])), key=lambda i: min([c["gap"] for c in rec["ticks"][i]["cars"].values() if kpi_eval.in_path(c)] or [1e9]))
    return float(rec["ticks"][best]["t"]), f"ticks[{best}].t (최소 간격)"


def _cite(text: str, file: str, pointer: str) -> dict:
    return {"text": text, "source": {"file": file, "pointer": pointer}}


def _summary(claims: list[dict]) -> str:
    return " ".join(f"{c['text']} [{i}]" for i, c in enumerate(claims, start=1))


# ---------------------------------------------------------------- skill: request_evidence (test agent)

def request_evidence(services, tenant: str, task_id: str, data: dict) -> dict:
    row, flow, capsule = _case(services, tenant, data["case_id"])
    version = _version(flow, data.get("version"), data.get("code_sha"))
    run = data.get("run") or "sil"
    if run not in ("sil", "local"):
        raise A2AError(JSONRPC_PARAMS, "run은 sil 또는 local이에요")
    signals = [s for s in (data.get("signals") or DEFAULT_SIGNALS) if s in SIGNALS] or list(DEFAULT_SIGNALS)
    window = data.get("window") or {}
    rec = _run_record(services, tenant, row, flow, capsule, version, run)
    ticks, src, k = rec["ticks"], rec["source"], rec["kpi"]
    if "from_s" in window and "to_s" in window:
        t0, t1, anchor, anchor_field = float(window["from_s"]), float(window["to_s"]), None, "요청한 구간"
    else:
        anchor, anchor_field = _anchor(rec, window.get("around") or "contact")
        t0, t1 = anchor - float(window.get("before_s", 2.0)), anchor + float(window.get("after_s", 0.5))
    idx = [i for i, t in enumerate(ticks) if t0 - 1e-9 <= t["t"] <= t1 + 1e-9][:MAX_ROWS]
    if not idx:
        raise LookupError(f"{t0:.2f}~{t1:.2f}초 구간에 기록이 없어요 (기록은 {ticks[0]['t']}~{ticks[-1]['t']}초)")
    cars = sorted({n for i in idx for n in ticks[i]["cars"]})
    columns, rows = ["row", "t"], []
    for s in signals:
        if s in ("ego_speed", "request", "sensor_frame", "ttc"):
            columns.append(s)
        elif s == "visible":
            columns.append("visible")
        else:
            columns += [f"{c}.{s}" for c in cars]
    for i in idx:
        tick = ticks[i]
        out = {"row": i, "t": tick["t"]}
        for s in signals:
            if s in ("ego_speed", "request", "sensor_frame"):
                out[s] = tick.get(s)
            elif s == "visible":
                out["visible"] = ";".join(tick.get("visible") or [])
            elif s == "ttc":
                found = kpi_eval.ttc_of(tick)
                out["ttc"] = None if found is None else round(found[0], 3)
            else:
                for c in cars:
                    car = tick["cars"].get(c) or {}
                    out[f"{c}.{s}"] = round(tick["ego_speed"] - car["speed"], 3) if s == "rel_speed" and car else car.get(s)
        rows.append(out)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    csv_part = _put(services, tenant, row.capsule_key, task_id, "trace_excerpt.csv", buf.getvalue().encode())
    json_part = _put(services, tenant, row.capsule_key, task_id, "trace_excerpt.json",
                     json.dumps({"source": src, "row_index": "ticks 배열의 인덱스", "columns": columns, "rows": rows}, ensure_ascii=False).encode())

    claims: list[dict] = []
    if k.get("contact_s") is not None:
        claims.append(_cite(f"{rec['label']}은(는) {k['contact_s']}초에 상대속도 {k.get('contact_speed_mps')} m/s로 충돌했어요(FAIL).", src, "contact_s, contact_speed_mps"))
    else:
        claims.append(_cite(f"{rec['label']}은(는) 충돌하지 않았어요(최소 간격 {k.get('min_gap_m')} m).", src, "verdict, min_gap_m"))
    if k.get("brake_request_s") is not None:
        lead = f", 충돌 {round(k['contact_s'] - k['brake_request_s'], 3)}초 전" if k.get("contact_s") is not None else ""
        claims.append(_cite(f"제동 요청은 {k['brake_request_s']}초에 나왔어요{lead}.", src, "brake_request_s" + (", contact_s" if lead else "")))
    else:
        claims.append(_cite("이 실행에서는 제동 요청이 한 번도 없었어요.", src, "brake_request_s = null"))
    claims.append(_cite(f"요청 구간은 {t0:.3f}~{t1:.3f}초({anchor_field} 기준), 기록 {len(idx)}틱(행 {idx[0]}~{idx[-1]})이에요.", src, f"ticks[{idx[0]}..{idx[-1]}].t"))
    gaps = [(ticks[i]["cars"][c]["gap"], i, c) for i in idx for c in ticks[i]["cars"] if kpi_eval.in_path(ticks[i]["cars"][c])]
    if gaps:
        g, i, c = min(gaps)
        claims.append(_cite(f"구간 안에서 내 앞길의 차({c})와 가장 가까웠던 간격은 {g} m예요(t={ticks[i]['t']}초).", src, f"ticks[{i}].cars.{c}.gap"))
    ttcs = [(kpi_eval.ttc_of(ticks[i]), i) for i in idx]
    ttcs = [(v[0], v[1], i) for v, i in ttcs if v is not None]
    if ttcs:
        v, c, i = min(ttcs)
        tk = ticks[i]
        claims.append(_cite(f"구간 최소 TTC는 {round(v, 3)}초예요(t={tk['t']}초, {c}: 간격 {tk['cars'][c]['gap']} m ÷ 접근 속도 {round(tk['ego_speed'] - tk['cars'][c]['speed'], 3)} m/s).",
                            src, f"ticks[{i}].cars.{c}.gap / (ticks[{i}].ego_speed − ticks[{i}].cars.{c}.speed)"))
    a, b = idx[0], idx[-1]
    claims.append(_cite(f"자차 속도는 구간 처음 {ticks[a]['ego_speed']} m/s에서 끝 {ticks[b]['ego_speed']} m/s로 바뀌었어요.", src, f"ticks[{a}].ego_speed, ticks[{b}].ego_speed"))
    if k.get("brake_request_s") is not None:
        slow = next((i for i in range(1, len(ticks)) if ticks[i]["t"] > k["brake_request_s"] and ticks[i]["ego_speed"] < ticks[i - 1]["ego_speed"] - 0.02), None)
        if slow is not None:
            claims.append(_cite(f"실제 감속은 {ticks[slow]['t']}초에 시작됐어요(제동 요청 뒤 {round(ticks[slow]['t'] - k['brake_request_s'], 3)}초).",
                                src, f"ticks[{slow - 1}].ego_speed → ticks[{slow}].ego_speed"))
    frames = [i for i in idx if ticks[i].get("sensor_frame")]
    if frames:
        claims.append(_cite(f"구간 {len(idx)}틱 중 라이다 프레임은 {len(frames)}개예요(약 {round(len(frames) / max(1e-9, (len(idx)) * 0.025), 1)} Hz).",
                            src, f"ticks[{idx[0]}..{idx[-1]}].sensor_frame"))

    sha = codeflow.code_sha(flow, version)
    m = capsule.manifest
    clip, video_part = None, None
    for kind in ("carla", "esmini"):
        found = video_index.lookup(services, tenant, m.scenario.key, m.scenario.parameter_value, m.seed, run, kind, sha)
        if found:
            start = max(0.0, round(t0 - float(found.get("t0") or 0.0), 3))
            end = max(start, round(t1 - float(found.get("t0") or 0.0), 3))
            clip = {"video_id": found["id"], "url": found.get("url") or f"/v1/videos/{found['id']}", "simulator_label": found.get("simulator_label"),
                    "code_sha": sha, "level": run, "clip_from_s": start, "clip_to_s": min(end, float(found.get("duration_s") or end)),
                    "sim_from_s": round(t0, 3), "sim_to_s": round(t1, 3), "video_verdict": found.get("verdict"), "video_contact_s": found.get("contact_s")}
            hit = f"FAIL({found['contact_s']}초 충돌)" if found.get("contact_s") is not None else f"PASS(최소 간격 {found.get('min_gap_m')} m)"
            claims.append(_cite(f"같은 코드(code_sha {sha})의 {found.get('simulator_label')} 녹화가 있어요: 영상 {start}~{clip['clip_to_s']}초가 이 구간이고, 그 녹화의 판정은 {hit}이에요.",
                                f"videos/{found['id']}", "meta.code_sha, meta.t0, meta.contact_s"))
            video_part = {"name": "video_clip", "description": "이 코드 버전의 녹화에서 요청 구간의 위치", "index": 2, "parts": [{"type": "data", "data": clip}]}
            break
    if clip is None:
        claims.append(_cite(f"이 코드(code_sha {sha})로 찍은 {run.upper()} 녹화는 아직 없어요.", "videos", f"code_sha = {sha}, level = {run}"))

    summary = _summary(claims)
    artifacts = [
        {"name": "trace_excerpt", "description": f"{rec['label']} · {t0:.2f}~{t1:.2f}초 · 신호: " + ", ".join(SIGNAL_KO[s] for s in signals),
         "index": 0, "parts": [csv_part, json_part, {"type": "data", "data": {"source": src, "columns": columns, "rows": rows[:60], "rows_total": len(rows)}}]},
        {"name": "summary_ko", "description": "근거가 달린 한국어 요약 ([n]은 아래 근거 번호)", "index": 1,
         "parts": [{"type": "text", "text": summary}, {"type": "data", "data": {"claims": claims}}]},
    ]
    if video_part:
        artifacts.append(video_part)
    return {"summary": summary, "artifacts": artifacts,
            "meta": {"version": version, "code_sha": sha, "run": run, "window": {"from_s": round(t0, 3), "to_s": round(t1, 3), "anchor": anchor_field}, "signals": signals, "source": src}}


# ---------------------------------------------------------------- skill: explain_change (dev agent)

UPPER = re.compile(r"^([A-Z][A-Z0-9_]*)\s*=\s*([^#\n]+?)\s*(#.*)?$", re.M)


def _constants(source: str) -> dict[str, tuple[int, str]]:
    out = {}
    for number, line in enumerate(source.splitlines(), start=1):
        found = UPPER.match(line)
        if found and found.group(1) not in out:
            out[found.group(1)] = (number, found.group(2).strip())
    return out


def explain_change(services, tenant: str, task_id: str, data: dict) -> dict:
    row, flow, capsule = _case(services, tenant, data["case_id"])
    versions = {v["version"]: (i, v) for i, v in enumerate(flow["versions"])}
    upload = None
    if data.get("upload_id"):
        upload = next((u for u in flow.get("uploads") or [] if u["id"] == data["upload_id"]), None)
        if upload is None:
            raise LookupError(f"올린 파일 {data['upload_id']}을(를) 찾지 못했어요")
        frm = data.get("from_version") or upload.get("version") or flow["current"]
        before = codeflow.sources_of(flow, frm)
        after = {**before, **(upload.get("files") or {})}
        to_label, record_file = f"올린 파일 {upload['filename']}", f"case_flows.uploads[{upload['id']}]"
    else:
        to = data.get("to_version") or flow["current"]
        if to not in versions:
            raise LookupError(f"{to} 버전이 이 케이스에 없어요")
        frm = data.get("from_version") or versions[to][1].get("based_on") or "v1"
        if frm not in versions:
            raise LookupError(f"{frm} 버전이 이 케이스에 없어요")
        before, after = codeflow.sources_of(flow, frm), codeflow.sources_of(flow, to)
        to_label, record_file = to, f"case_flows.versions[{versions[to][0]}]"
    changed = [p for p in after if after[p] != before.get(p)]
    claims: list[dict] = []
    if upload is None:
        v = versions[to][1]
        claims.append(_cite(f"{to}는 {v.get('by')}이(가) 보냈고, 적은 이유는 '{v.get('why')}'예요.", record_file, "by, why, at"))
        if v.get("origin") and v["origin"] != "editor":
            claims.append(_cite(f"{to}는 화면 편집기가 아니라 '{v['origin']}'에서 왔어요.", record_file, "origin"))
    else:
        claims.append(_cite(f"{upload.get('by') or '개발팀'}이(가) {upload['filename']}({upload['kind']})을(를) 올렸고, {frm} 코드에 합쳐서 봤어요.", record_file, "filename, kind, mapping"))
    if not changed:
        claims.append(_cite(f"{frm}와 {to_label}의 코드는 똑같아요.", record_file, "files"))
    params, diff = [], ""
    for path in changed:
        diff += codeflow.unified(path, before[path], after[path])
        lines = codeflow.changed_lines(before[path], after[path])
        file = path.split("/")[-1]
        claims.append(_cite(f"{file}에서 {len(lines)}줄이 바뀌었어요({', '.join(map(str, lines[:12]))}번째 줄).", f"{record_file} · changes.diff", f"{path}:{','.join(map(str, lines[:12]))}"))
        a, b = _constants(before[path]), _constants(after[path])
        for name, (line, value) in b.items():
            if name in a and a[name][1] != value:
                uses = codeflow.usages(after[path], name)
                params.append({"path": path, "name": name, "from": a[name][1], "to": value, "line": line, "used_at": uses})
                claims.append(_cite(f"{file}의 {name}이(가) {a[name][1]} → {value}로 바뀌었어요({line}번째 줄).", f"{path}@{to_label}", f"line {line}"))
                if uses:
                    used = after[path].splitlines()[uses[0] - 1].strip()
                    claims.append(_cite(f"{name}은(는) {file} {', '.join(map(str, uses))}번째 줄에서 쓰여요: '{used[:120]}'.", f"{path}@{to_label}", f"line {', '.join(map(str, uses))}"))
    for i, analysis in enumerate(flow.get("analyses") or []):
        s = analysis.get("suggestion") or {}
        hit = next((p for p in params if p["path"] == s.get("path") and p["name"] == s.get("name") and p["to"] == s.get("to")), None)
        if hit:
            sil = (s.get("result") or {}).get("sil") or {}
            claims.append(_cite(f"이 변경은 {analysis['version']} AI 분석이 제안한 것과 같아요. 분석이 미리 돌려 본 SIL 결과는 {sil.get('verdict')}, 최소 간격 {sil.get('min_gap_m')} m였어요({sil.get('simulator')}).",
                                f"case_flows.analyses[{i}].suggestion", "name, to, result.sil"))
            break
    watch = []
    for p in params:
        watch.append(f"{p['name']}이(가) 쓰이는 판단이 바뀌어 제동 요청 시점(brake_request_s)과 최소 간격(min_gap_m)이 달라질 거예요.")
    diff_part = _put(services, tenant, row.capsule_key, task_id, "changes.diff", (diff or "# no change\n").encode())
    summary = _summary(claims)
    artifacts = [
        {"name": "changes", "description": f"{frm} → {to_label} diff", "index": 0, "parts": [diff_part]},
        {"name": "changed_parameters", "description": "바뀐 상수와 쓰이는 줄", "index": 1,
         "parts": [{"type": "data", "data": {"from": frm, "to": to_label, "files": changed, "parameters": params, "watch": watch}}]},
        {"name": "summary_ko", "description": "근거가 달린 한국어 요약 ([n]은 아래 근거 번호)", "index": 2,
         "parts": [{"type": "text", "text": summary}, {"type": "data", "data": {"claims": claims}}]},
    ]
    return {"summary": summary, "artifacts": artifacts,
            "meta": {"from_version": frm, "to": to_label, "files": changed, "parameters": [f"{p['name']} {p['from']}→{p['to']}" for p in params]}}


# ---------------------------------------------------------------- automatic exchanges at workflow steps

def evidence_on_failure(services, tenant: str, key: str, version: str, trigger: str) -> dict | None:
    """The dev agent asks the test agent for the evidence around the SIL failure of a version."""
    try:
        return send(services, tenant, sender="dev", to="test", skill="request_evidence", trigger=trigger,
                    data={"case_id": key, "version": version, "run": "sil", "window": {"around": "contact", "before_s": 2.0, "after_s": 0.5},
                          "signals": list(DEFAULT_SIGNALS)},
                    text=f"{version} SIL 실행에서 충돌(없으면 제동 요청) 2초 전부터 0.5초 뒤까지 자차 속도, 가감속 요청, 간격, 옆 거리, 접근 속도, TTC, 라이다 프레임만 주세요. 영상 구간도요.")
    except Exception as exc:  # an exchange must never break the case
        print(f"a2a evidence skipped: {type(exc).__name__}: {exc}", flush=True)
        return None


def explain_on_change(services, tenant: str, key: str, *, to_version: str | None = None, upload_id: str | None = None, trigger: str) -> dict | None:
    """The test agent asks the dev agent what changed in a new version (or an uploaded file)."""
    data = {"case_id": key, **({"upload_id": upload_id} if upload_id else {"to_version": to_version})}
    what = f"올린 파일({upload_id})" if upload_id else to_version
    try:
        return send(services, tenant, sender="test", to="dev", skill="explain_change", trigger=trigger, data=data,
                    text=f"{what}에서 무엇이 바뀌었는지(파일, 줄, 파라미터, 이유) 알려 주세요. 재실행에서 무엇을 봐야 할지도요.")
    except Exception as exc:
        print(f"a2a explain skipped: {type(exc).__name__}: {exc}", flush=True)
        return None
