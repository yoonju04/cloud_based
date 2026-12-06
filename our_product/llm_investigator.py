"""Investigation agent driven by an OpenAI model with tool calls.

The model gets the failure and a set of evidence tools over the cloud run's
telemetry. It decides which tools to call and in what order, then submits a
classification (code defect / environment problem), a route, hypotheses and
the context window for the capsule. It is given no expected answer.

The model does not get the last word on routing. Its classification is
compared with the deterministic timing-budget check; when they disagree the
rule's route stands and the disagreement is recorded for a person to look at.
No API key, an HTTP error or a malformed answer all fall back to the
rule-based evidence agent, and the result says so.
"""

from __future__ import annotations

import json
import os
import time

import httpx

from our_product import signal_analyzer as sa
from our_product import timing_budget

DEFAULT_MODEL = "gpt-5.4-mini"
API_URL = "https://api.openai.com/v1/chat/completions"
MAX_TURNS = 10

SYSTEM = """너는 자율주행 SIL 실패 조사 에이전트다. 클라우드 SIL에서 난 실패의 실행 텔레메트리를 도구로 조사한다.
목표: 이 실패가 (a) 차량 ECU에서도 생길 수 있는 지연에 소프트웨어가 견디지 못한 '코드 결함'인지,
(b) 실제 차에서는 생기지 않을 클라우드 환경 지연이 만든 '환경 문제'인지 가르고, 누구에게 넘길지 정한다.
규칙:
- 숫자는 도구 결과에서만 인용한다. 추측한 수치를 쓰지 않는다.
- 순서: check_requirement로 실패 시각을 확인하고, 소비·지연·마감·제동 증거를 모은 뒤, get_planning_rows로 실패 직전 구간을 직접 본다.
  분류하기 전에 반드시 check_timing_budget을 호출한다.
- context_window는 첫 이상 징후 1초 전부터 실패 0.5초 후까지로, 도구 결과의 시각으로 정한다.
- 근본 원인을 확정하지 않는다. 가설과 근거만 낸다.
- 필요한 도구만 부르고, 끝나면 submit_findings를 한 번 호출한다.
- 모든 문장은 한국어, summary는 3문장 이내."""


def _tools() -> list[dict]:
    def fn(name, description, properties=None, required=None):
        return {"type": "function", "function": {"name": name, "description": description, "parameters": {
            "type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}}}

    return [
        fn("check_requirement", "요구사항 판정: 접촉 여부, 접촉 시각, 최소 간격, 충돌 속도"),
        fn("scan_consumption", "Planning이 새 메시지가 도착해 있는데도 이전 메시지를 소비한 실행을 찾는다"),
        fn("scan_deadlines", "Planning 마감 초과 실행"),
        fn("scan_latency", "Perception 결과 도착 지연 통계와 급증 구간"),
        fn("scan_braking", "제동이 필요했던 시각, 비상 제동 명령 시각, 실제 브레이크 적용 시각"),
        fn("check_timing_budget", "환경이 만든 지연(Perception 지연, Planning 시작 지연·실행 시간, 도착해 있던 최신 입력의 나이)과 "
                                  "소프트웨어가 소비한 입력의 나이를 차량 ECU 타이밍 예산과 비교한다"),
        fn("get_planning_rows", "구간 안 Planning 실행 기록 (최대 20행): 실행 시각, 최신 도착 메시지, 실제 소비 메시지, 데이터 나이, 목표 가속",
           {"t_start": {"type": "number"}, "t_end": {"type": "number"}}, ["t_start", "t_end"]),
        fn("submit_findings", "조사 결과 제출 (마지막에 한 번)", {
            "classification": {"type": "string", "enum": ["code_defect", "environment_problem", "undetermined"]},
            "route_to": {"type": "string", "enum": ["개발팀", "SIL 팀 (테스트 환경)"]},
            "summary": {"type": "string"},
            "hypotheses": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
                "module": {"type": "string", "enum": ["perception", "planning", "control", "environment"]},
                "statement": {"type": "string"},
                "confidence": {"type": "string", "enum": ["high", "medium", "low"]}},
                "required": ["module", "statement", "confidence"]}},
            "context_window": {"type": "object", "additionalProperties": False, "properties": {
                "t_start": {"type": "number"}, "t_end": {"type": "number"}}, "required": ["t_start", "t_end"]},
        }, ["classification", "route_to", "summary", "hypotheses", "context_window"]),
    ]


class _Toolbox:
    def __init__(self, run: dict):
        self.run = run

    def call(self, name: str, args: dict) -> dict:
        perception, planning, truth = self.run["perception"], self.run["planning"], self.run["truth"]
        if name == "check_requirement":
            return self.run["assertion"]
        if name == "scan_consumption":
            stale = sa.stale_consumption(planning)
            return {"count": len(stale), "first": stale[:5], "max_age_ms": max((s["data_age_ms"] or 0 for s in stale), default=0)}
        if name == "scan_deadlines":
            misses = sa.deadline_misses(planning)
            return {"count": len(misses), "first": misses[:5]}
        if name == "scan_latency":
            return sa.perception_latency(perception)
        if name == "scan_braking":
            return sa.braking_reaction(truth, planning)
        if name == "check_timing_budget":
            return timing_budget.check(perception, planning)
        if name == "get_planning_rows":
            t0, t1 = float(args["t_start"]), float(args["t_end"])
            rows = [r for r in planning if t0 <= r["execution_start"] <= t1][:20]
            return {"rows": [{"t": round(r["execution_start"], 3), "latest": r["state_snapshot"]["latest_available_id"],
                              "consumed": r["consumed_message_id"], "age_ms": r["state_snapshot"]["data_age_ms"],
                              "target_accel": r["output_payload"]["target_acceleration"]} for r in rows]}
        return {"error": f"unknown tool {name}"}


def _short(name: str, result: dict) -> str:
    if name == "check_requirement":
        return f"{result['verdict']} t={result['failure_time_s']}s"
    if name == "scan_consumption":
        return f"이전 메시지 소비 {result['count']}회, 최대 {result['max_age_ms']:.0f} ms"
    if name == "scan_deadlines":
        return f"마감 초과 {result['count']}회"
    if name == "scan_latency":
        return f"지연 중앙값 {result['median_ms']} ms, 최대 {result['max_ms']} ms"
    if name == "scan_braking":
        return f"제동 필요 {result['needed_t']}s, 명령 {result['commanded_t']}s"
    if name == "check_timing_budget":
        return f"{result['classification']} → {result['route_to']}"
    if name == "get_planning_rows":
        return f"{len(result.get('rows', []))}행"
    return json.dumps(result, ensure_ascii=False)[:80]


def investigate(run: dict, *, api_key: str | None = None, model: str | None = None, client: httpx.Client | None = None) -> dict:
    key = api_key or os.getenv("OPENAI_API_KEY")
    model = model or os.getenv("OPENAI_MODEL") or DEFAULT_MODEL
    if not key:
        return {"used": False, "model": None, "error": "OPENAI_API_KEY 없음"}
    box = _Toolbox(run)
    rule = timing_budget.check(run["perception"], run["planning"])
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"클라우드 SIL 실행에서 요구사항 {run['assertion']['requirement_id']} 실패가 보고됐다. "
                                            "도구로 조사하고 submit_findings로 결과를 내라."}]
    steps: list[dict] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    http = client or httpx.Client(timeout=90)
    started = time.perf_counter()
    try:
        for _ in range(MAX_TURNS):
            body = {"model": model, "messages": messages, "tools": _tools(), "tool_choice": "auto"}
            if model.startswith(("gpt-5", "o")):
                # chat completions accepts function tools on gpt-5.x only without reasoning
                body["reasoning_effort"] = "none"
            resp = http.post(API_URL, headers={"Authorization": f"Bearer {key}"}, json=body)
            if resp.status_code != 200:
                return {"used": False, "model": model, "error": f"HTTP {resp.status_code}: {resp.text[:200]}", "steps": steps}
            data = resp.json()
            for k in usage:
                usage[k] += data.get("usage", {}).get(k, 0)
            msg = data["choices"][0]["message"]
            messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls") and v is not None})
            calls = msg.get("tool_calls") or []
            if not calls:
                messages.append({"role": "user", "content": "조사를 마쳤으면 submit_findings를 호출하라."})
                continue
            for call in calls:
                name = call["function"]["name"]
                args = json.loads(call["function"]["arguments"] or "{}")
                if name == "submit_findings":
                    problem = _check_submission(args, steps, run["assertion"])
                    if problem is None:
                        return _finish(args, rule, steps, model, usage, started)
                    steps.append({"tool": "submit_findings", "args": {}, "summary": "반려: " + problem})
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps({"rejected": problem}, ensure_ascii=False)})
                    continue
                result = box.call(name, args)
                steps.append({"tool": name, "args": args, "summary": _short(name, result)})
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result, ensure_ascii=False)[:6000]})
        return {"used": False, "model": model, "error": f"{MAX_TURNS}턴 안에 submit_findings가 없었다", "steps": steps}
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        return {"used": False, "model": model, "error": f"{type(exc).__name__}: {exc}", "steps": steps}
    finally:
        if client is None:
            http.close()


REQUIRED_TOOLS = {"check_requirement", "check_timing_budget", "get_planning_rows"}


def _check_submission(args: dict, steps: list[dict], assertion: dict) -> str | None:
    used = {s["tool"] for s in steps}
    missing = REQUIRED_TOOLS - used
    if missing:
        return "아직 호출하지 않은 필수 도구: " + ", ".join(sorted(missing))
    if not ({"scan_consumption", "scan_latency", "scan_deadlines"} & used):
        return "소비·지연·마감 증거 도구를 하나 이상 호출해야 한다"
    window = args.get("context_window") or {}
    t0, t1 = window.get("t_start", 0), window.get("t_end", 0)
    failure = assertion.get("failure_time_s")
    if not t1 > t0 or (failure is not None and not t0 < failure <= t1):
        return f"context_window가 실패 시각 {failure}s를 포함하는 구간이어야 한다"
    return None


def _finish(args: dict, rule: dict, steps: list[dict], model: str, usage: dict, started: float) -> dict:
    agrees = args.get("classification") == rule["classification"]
    return {
        "used": True,
        "model": model,
        "steps": steps,
        "classification": args.get("classification"),
        "route_to": args.get("route_to"),
        "summary": args.get("summary", ""),
        "hypotheses": args.get("hypotheses", []),
        "context_window": args.get("context_window"),
        "rule_classification": rule["classification"],
        "agrees_with_rule": agrees,
        "note": None if agrees else f"모델 판정({args.get('classification')})이 타이밍 예산 규칙({rule['classification']})과 달라 규칙의 인계 경로를 유지했다.",
        "usage": usage,
        "seconds": round(time.perf_counter() - started, 1),
    }
