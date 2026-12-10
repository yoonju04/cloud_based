"""Verification experiments: change one thing, replay the same capsule context.

Each experiment keeps the cloud timing (late Perception, late Planning) and
changes a single factor, so a PASS says that factor was enough.
"""

from __future__ import annotations

from dataclasses import asdict

from our_product.timing_budget import DEFAULT_BUDGET

EXPERIMENTS = {
    "budget-clamp": {
        "name": "replay · 환경 지연을 ECU 예산 안으로",
        "hypothesis": "environment_timing",
        "changeset": {"kind": "timing", "clamp_to_budget": True},
        "prediction": "소프트웨어의 소비 선택은 그대로 두고 환경 지연만 ECU 예산 안으로 줄이면 충돌하지 않는다",
        "rationale": "환경 지연만 예산 안으로 줄였더니 통과: 실제 차에서는 생기지 않을 환경 조건이 실패를 만들었다.",
    },
    "consume-latest": {
        "name": "replay · Planning이 최신 메시지 소비",
        "hypothesis": "planning_input_staleness",
        "changeset": {"kind": "timing", "consumption": "latest"},
        "prediction": "Perception 지연과 Planning 지연은 그대로 두고 소비 메시지만 최신으로 바꾸면 충돌하지 않는다",
        "rationale": "지연은 그대로인데 최신 메시지를 쓰면 통과: 오래된 입력 소비가 실패를 만든다. Perception 지연만으로는 실패하지 않는다.",
    },
    "staleness-guard": {
        "name": "replay · Planning 오래된 입력 감시",
        "hypothesis": "planning_input_staleness",
        "changeset": {"kind": "timing", "staleness_guard": True},
        "prediction": "실행 맥락은 그대로 두고 Planning이 150 ms 넘은 입력을 의심하면 충돌하지 않는다",
        "rationale": "같은 오래된 입력에서도 감시를 넣은 Planning은 통과: 판단 쪽 완화책으로 쓸 수 있다.",
    },
}


def run_experiment(key: str, capsule: dict, runner, *, simulator: str) -> dict:
    spec = EXPERIMENTS[key]
    change = spec["changeset"]
    clamp = {k: v for k, v in asdict(DEFAULT_BUDGET).items() if k.endswith("_ms")} if change.get("clamp_to_budget") else None
    out = runner(simulator=simulator, timeline=capsule["execution_timeline.json"], clamp=clamp,
                 consumption=change.get("consumption"), staleness_guard=bool(change.get("staleness_guard")))
    a = out["assertion"]
    passed = a["verdict"] == "PASS"
    return {
        "execution_status": "succeeded",
        "verdict": "pass" if passed else "fail",
        "collision_time_s": a["failure_time_s"],
        "min_gap_m": a["min_gap_m"],
        "implementation": f"{out['meta']['simulator']} replay",
        "note": (f"{spec['prediction']} → {'PASS' if passed else 'FAIL'}"
                 + (f" (최소 간격 {a['min_gap_m']} m)" if passed else f" (t={a['failure_time_s']}s 충돌)")),
    }
