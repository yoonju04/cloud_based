"""재현 에이전트 — the developer side.

Given only the capsule, it shows two things on the developer's own esmini:

1. rerunning the scenario normally does NOT bring the failure back
   (that is why the developer could not reproduce it), and
2. replaying the capsule's execution context does, at the same time.

It also checks the replay is faithful: Planning consumed the same message
ids as in the cloud, and the object states it saw match the recorded ones.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

TOLERANCE_S = 0.1


@dataclass
class Reproduction:
    verdict: str  # reproduced | not_reproduced
    summary: str
    rows: list[dict]
    steps: list[dict]
    fidelity: dict = field(default_factory=dict)
    implementation: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def reproduce(capsule: dict, runner, *, simulator: str) -> Reproduction:
    """`capsule` maps file names to content; `runner(**kwargs)` runs the scenario and returns a run dict."""
    cloud = capsule["failure_assertion.json"]
    timeline = capsule["execution_timeline.json"]
    window = capsule["manifest.json"]["context_window"]
    steps = [{"tool": "inspect_capsule",
              "summary": f"클라우드 실패 {cloud['verdict']} t={cloud['failure_time_s']}s · 맥락 {window['t_start']}–{window['t_end']}s · "
                         f"Planning 실행 {len(timeline['planning'])}개, Perception 메시지 {len(timeline['perception'])}개"}]

    naive = runner(simulator=simulator, workload="local")
    na = naive["assertion"]
    steps.append({"tool": "rerun_locally",
                  "summary": f"같은 시나리오·같은 커밋을 맥락 없이 로컬에서 실행 → {na['verdict']}"
                             + (f" (최소 간격 {na['min_gap_m']} m)" if na["verdict"] == "PASS" else f" t={na['failure_time_s']}s")})

    replay = runner(simulator=simulator, timeline=timeline)
    ra = replay["assertion"]
    steps.append({"tool": "replay_context",
                  "summary": f"캡슐의 실행 맥락(메시지 도착·실행 시각·실제 소비 메시지)으로 재생 → {ra['verdict']}"
                             + (f" t={ra['failure_time_s']}s" if ra["failure_time_s"] else "")})

    fidelity = _fidelity(capsule["planning_inputs.json"], replay["planning"])
    steps.append({"tool": "check_fidelity",
                  "summary": f"소비 메시지 일치 {fidelity['consumed_match']}/{fidelity['compared']}, "
                             f"입력 거리 최대 차이 {fidelity['max_distance_diff_m']} m"})

    shift = None if ra["failure_time_s"] is None or cloud["failure_time_s"] is None else round(ra["failure_time_s"] - cloud["failure_time_s"], 3)
    reproduced = ra["verdict"] == "FAIL" and shift is not None and abs(shift) <= TOLERANCE_S
    rows = [
        {"run": "클라우드 SIL", "where": capsule["manifest.json"]["source_environment"].get("label", "cloud"),
         "verdict": cloud["verdict"], "failure_time_s": cloud["failure_time_s"], "min_gap_m": cloud["min_gap_m"]},
        {"run": "로컬 재실행 (맥락 없음)", "where": naive["meta"]["simulator"], "verdict": na["verdict"],
         "failure_time_s": na["failure_time_s"], "min_gap_m": na["min_gap_m"]},
        {"run": "로컬 재생 (캡슐 맥락)", "where": replay["meta"]["simulator"], "verdict": ra["verdict"],
         "failure_time_s": ra["failure_time_s"], "min_gap_m": ra["min_gap_m"]},
    ]
    if reproduced:
        summary = (f"로컬 {replay['meta']['simulator']}에서 맥락 없이 돌리면 {na['verdict']}, 캡슐 맥락으로 재생하면 "
                   f"t={ra['failure_time_s']}s FAIL (클라우드 {cloud['failure_time_s']}s, Δ {shift:+.2f}s). 원본 문제 행동 재현 성공.")
    else:
        summary = f"캡슐 맥락 재생 결과 {ra['verdict']}" + (f" (Δ {shift:+.2f}s)" if shift is not None else "") + ". 재현되지 않았다."
    return Reproduction("reproduced" if reproduced else "not_reproduced", summary, rows, steps, fidelity,
                        implementation=f"{replay['meta']['simulator']} replay of capsule execution context")


def _fidelity(recorded: list[dict], replayed: list[dict]) -> dict:
    by_id = {r["message_id"]: r for r in replayed}
    compared = match = 0
    worst = 0.0
    for row in recorded:
        other = by_id.get(row["message_id"])
        if other is None:
            continue
        compared += 1
        match += row["consumed_message_id"] == other["consumed_message_id"]
        a = (row["input_payload"] or {}).get("object_state") or {}
        b = (other["input_payload"] or {}).get("object_state") or {}
        if a and b:
            worst = max(worst, abs(a["distance"] - b["distance"]))
    return {"compared": compared, "consumed_match": match, "max_distance_diff_m": round(worst, 3)}
