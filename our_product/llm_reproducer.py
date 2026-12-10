"""재현 에이전트 (LLM). An OpenAI model reproduces the cloud failure from the capsule.

Tools run real simulator jobs on the developer's machine: a normal local
rerun, and replays of the capsule's execution context (as recorded, or with
one factor changed). The model decides which to run and explains why the
plain local rerun did or did not fail. Its verdict is checked against the
numeric rule (replay FAIL within 0.1 s of the cloud failure); on mismatch
the rule's verdict stands and the disagreement is shown.
"""

from __future__ import annotations

from dataclasses import asdict

import httpx

from our_product.llm_agent import run_tool_agent, tool
from our_product.replay_engine import TOLERANCE_S, _fidelity

SYSTEM = """너는 개발자 PC에서 클라우드 SIL 실패를 재현하는 재현 에이전트다. 캡슐에는 클라우드 전체 환경이 아니라
실패에 영향을 준 실행 맥락(메시지 도착 시각, 모듈 실행 시각, Planning이 실제로 소비한 메시지)만 있다.
목표: (1) 맥락 없이 로컬에서 그냥 돌리면 어떻게 되는지, (2) 캡슐 맥락을 재생하면 클라우드와 같은 실패가 나는지,
(3) 재생이 충실한지(소비 메시지 일치)를 확인하고 재현 여부를 판정한다.
규칙:
- 숫자는 도구 결과에서만 인용한다.
- rerun_locally, replay_context(consumption="recorded"), check_fidelity를 반드시 호출한다.
- 필요하면 한 요소만 바꾼 재생(consumption="latest", staleness_guard, clamp_to_budget)으로 왜 로컬에서 안 났는지 확인해도 된다.
- 근본 원인을 확정하지 않는다. 한국어로 쓴다. summary는 3문장 이내."""


def _tools() -> list[dict]:
    return [
        tool("inspect_capsule", "캡슐 내용: 클라우드 실패 판정·시각, 맥락 구간, 실행 기록 수, 원래 실행 환경"),
        tool("rerun_locally", "같은 커밋·같은 시나리오를 맥락 없이 이 PC의 시뮬레이터로 실행한다"),
        tool("replay_context", "캡슐의 실행 맥락으로 이 PC의 시뮬레이터에서 재생한다. 한 요소만 바꿔 재생할 수 있다", {
            "consumption": {"type": "string", "enum": ["recorded", "latest"],
                            "description": "recorded: 클라우드에서 실제 소비한 메시지 그대로, latest: 그 시각 최신 메시지"},
            "staleness_guard": {"type": "boolean", "description": "Planning에 150 ms 넘은 입력 감시를 켠다"},
            "clamp_to_budget": {"type": "boolean", "description": "환경 지연만 ECU 예산 안으로 줄인다"},
        }, ["consumption", "staleness_guard", "clamp_to_budget"]),
        tool("check_fidelity", "마지막 recorded 재생에서 Planning이 소비한 메시지·입력값이 클라우드 기록과 같은지"),
        tool("submit_reproduction", "재현 판정 제출 (마지막에 한 번)", {
            "verdict": {"type": "string", "enum": ["reproduced", "not_reproduced"]},
            "summary": {"type": "string"},
            "why_local_passed": {"type": "string", "description": "맥락 없는 로컬 실행 결과가 클라우드와 다른 이유"},
            "failure_time_shift_s": {"type": "number", "description": "재생 실패 시각 - 클라우드 실패 시각"},
        }, ["verdict", "summary", "why_local_passed", "failure_time_shift_s"]),
    ]


class _Toolbox:
    def __init__(self, capsule: dict, runner, simulator: str):
        self.capsule, self.runner, self.simulator = capsule, runner, simulator
        self.recorded_replay = None
        self.local = None

    def call(self, name: str, args: dict) -> dict:
        c = self.capsule
        if name == "inspect_capsule":
            m = c["manifest.json"]
            return {"cloud_assertion": c["failure_assertion.json"], "context_window": m["context_window"],
                    "planning_executions": len(c["execution_timeline.json"]["planning"]),
                    "perception_messages": len(c["execution_timeline.json"]["perception"]),
                    "source_environment": m["source_environment"], "local_simulator": self.simulator}
        if name == "rerun_locally":
            self.local = self.runner(simulator=self.simulator, workload="local")
            return {"assertion": self.local["assertion"], "simulator": self.local["meta"]["simulator"]}
        if name == "replay_context":
            from our_product.timing_budget import DEFAULT_BUDGET

            clamp = {k: v for k, v in asdict(DEFAULT_BUDGET).items() if k.endswith("_ms")} if args.get("clamp_to_budget") else None
            consumption = args.get("consumption", "recorded")
            out = self.runner(simulator=self.simulator, timeline=c["execution_timeline.json"],
                              consumption=None if consumption == "recorded" else consumption,
                              staleness_guard=bool(args.get("staleness_guard")), clamp=clamp)
            if consumption == "recorded" and not args.get("staleness_guard") and not clamp:
                self.recorded_replay = out
            return {"assertion": out["assertion"], "settings": args}
        if name == "check_fidelity":
            if self.recorded_replay is None:
                return {"error": "replay_context(consumption='recorded', 변경 없음)을 먼저 호출해야 한다"}
            return _fidelity(c["planning_inputs.json"], self.recorded_replay["planning"])
        return {"error": f"unknown tool {name}"}


def _short(name: str, result: dict) -> str:
    if "error" in result:
        return "오류: " + result["error"]
    if name == "inspect_capsule":
        a = result["cloud_assertion"]
        return f"클라우드 {a['verdict']} t={a['failure_time_s']}s, Planning 실행 {result['planning_executions']}개"
    if name in ("rerun_locally", "replay_context"):
        a = result["assertion"]
        return f"{a['verdict']}" + (f" t={a['failure_time_s']}s" if a["failure_time_s"] else f" (최소 간격 {a['min_gap_m']} m)")
    if name == "check_fidelity":
        return f"소비 메시지 일치 {result['consumed_match']}/{result['compared']}, 거리 최대 차이 {result['max_distance_diff_m']} m"
    return ""


REQUIRED = {"rerun_locally", "check_fidelity"}


def reproduce(capsule: dict, runner, *, simulator: str, api_key: str | None = None, model: str | None = None,
              client: httpx.Client | None = None) -> dict:
    box = _Toolbox(capsule, runner, simulator)
    cloud = capsule["failure_assertion.json"]

    def check(args, steps):
        used = {s["tool"] for s in steps}
        missing = REQUIRED - used
        if missing:
            return "아직 호출하지 않은 필수 도구: " + ", ".join(sorted(missing))
        if box.recorded_replay is None:
            return "replay_context(consumption='recorded', 다른 변경 없음)을 호출해야 한다"
        return None

    out = run_tool_agent(system=SYSTEM, task=f"클라우드 SIL에서 {cloud['requirement_id']} 실패 캡슐을 받았다. 이 PC에서 재현하고 submit_reproduction으로 판정하라.",
                         tools=_tools(), call_tool=box.call, short=_short, submit="submit_reproduction", check=check,
                         api_key=api_key, model=model, client=client, max_turns=12)
    if not out["ok"]:
        return {"used": False, "model": out["model"], "error": out["error"], "steps": out["steps"]}
    ra = box.recorded_replay["assertion"]
    shift = None if ra["failure_time_s"] is None or cloud["failure_time_s"] is None else round(ra["failure_time_s"] - cloud["failure_time_s"], 3)
    rule = "reproduced" if ra["verdict"] == "FAIL" and shift is not None and abs(shift) <= TOLERANCE_S else "not_reproduced"
    answer = out["answer"]
    agrees = answer["verdict"] == rule
    return {
        "used": True, "model": out["model"], "steps": out["steps"], "usage": out["usage"], "seconds": out["seconds"],
        "verdict": answer["verdict"], "summary": answer["summary"], "why_local_passed": answer["why_local_passed"],
        "rule_verdict": rule, "agrees_with_rule": agrees,
        "note": None if agrees else f"모델 판정({answer['verdict']})이 수치 규칙({rule})과 달라 규칙 판정을 유지했다.",
    }
