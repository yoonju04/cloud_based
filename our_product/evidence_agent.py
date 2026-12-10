"""Evidence agent: find the failure's execution context in the cloud telemetry.

No answer is given up front. The agent looks for the requirement failure,
then walks back through timing anomalies (stale consumption, deadline
misses, latency spikes, late braking) and decides which part of the run the
capsule must carry. It proposes hypotheses per module; it never confirms one.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from our_product import signal_analyzer as sa
from our_product import timing_budget

CONTEXT_BEFORE_S = 1.0
CONTEXT_AFTER_S = 0.5


@dataclass
class Finding:
    module: str
    key: str
    statement: str
    state: str  # proposed | rejected
    evidence: dict = field(default_factory=dict)


@dataclass
class EvidenceReport:
    failure: dict
    window: dict
    stale: list[dict]
    deadline_misses: list[dict]
    perception: dict
    braking: dict
    control: dict
    findings: list[Finding]
    steps: list[dict]
    budget: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def investigate(run: dict) -> EvidenceReport:
    perception, planning, truth = run["perception"], run["planning"], run["truth"]
    failure = run["assertion"]
    steps = [{"tool": "check_requirement", "summary": f"{failure['requirement_id']} {failure['verdict']}"
              + (f" · 접촉 t={failure['failure_time_s']}s, 충돌 속도 {failure['impact_speed_mps']} m/s" if failure["failure_time_s"] else "")}]
    stale = sa.stale_consumption(planning)
    misses = sa.deadline_misses(planning)
    perc = sa.perception_latency(perception)
    braking = sa.braking_reaction(truth, planning)
    control = sa.control_follows(truth)
    steps.append({"tool": "scan_consumption", "summary": f"새 메시지가 있는데 이전 메시지를 쓴 Planning 실행 {len(stale)}회"
                  + (f", 최대 데이터 나이 {max(s['data_age_ms'] or 0 for s in stale):.0f} ms" if stale else "")})
    steps.append({"tool": "scan_deadlines", "summary": f"Planning 마감 초과 {len(misses)}회"})
    steps.append({"tool": "scan_latency", "summary": f"Perception 지연 중앙값 {perc['median_ms']} ms, 최대 {perc['max_ms']} ms, 급증 {perc['spikes']}회"})
    steps.append({"tool": "scan_braking", "summary": (f"제동 필요 {braking['needed_t']}s → 비상 제동 명령 {braking['commanded_t']}s (지연 {braking['delay_s']}s)"
                                                       if braking["delay_s"] is not None else "제동 필요 시점 또는 명령을 찾지 못했다")})

    budget = timing_budget.check(perception, planning)
    over = [r for r in budget["rows"] if not r["within"]]
    steps.append({"tool": "check_timing_budget",
                  "summary": "ECU 타이밍 예산 대비: " + (", ".join(f"{r['label']} {r['observed']:.0f}/{r['budget']:.0f} ms 초과" for r in over) or "모두 예산 안")
                             + f" → {budget['route_to']}"})

    anomalies = [s["t"] for s in stale] + [m["t"] for m in misses]
    if perc["first_spike_t"] is not None:
        anomalies.append(perc["first_spike_t"])
    end = failure["failure_time_s"] or (truth[-1]["t"] if truth else 0.0)
    start = min(anomalies) if anomalies else end - 3.0
    window = {"t_start": round(max(0.0, start - CONTEXT_BEFORE_S), 2), "t_end": round(end + CONTEXT_AFTER_S, 2),
              "first_anomaly_t": round(start, 3) if anomalies else None}
    steps.append({"tool": "select_context", "summary": f"캡슐 맥락 구간 {window['t_start']}–{window['t_end']}s (첫 이상 {window['first_anomaly_t']}s)"})

    findings = []
    env_over = [r for r in budget["rows"] if r["side"] == "environment" and not r["within"]]
    findings.append(Finding(
        "environment", "environment_timing",
        ("클라우드 실행 환경의 지연이 차량 ECU 타이밍 예산을 넘었다: "
         + ", ".join(f"{r['label']} {r['observed']:.0f} ms (예산 {r['budget']:.0f})" for r in env_over)) if env_over else
        "클라우드 실행 환경의 지연은 차량 ECU 타이밍 예산 안이었다 (실제 차에서도 생길 수 있는 수준).",
        "proposed" if env_over else "rejected", {"rows": budget["rows"]}))
    if stale:
        run_len = _longest_run(stale)
        findings.append(Finding(
            "planning", "planning_input_staleness",
            f"Planning이 새 Perception 메시지가 도착했는데도 {stale[0]['consumed']}를 계속 소비했다 "
            f"(연속 {run_len}회, 최대 {max(s['data_age_ms'] or 0 for s in stale):.0f} ms 지난 데이터). 그 사이 비상 제동이 늦었다.",
            "proposed", {"first_t": stale[0]["t"], "count": len(stale), "longest_run": run_len}))
    if perc["spikes"]:
        findings.append(Finding(
            "perception", "perception_latency",
            f"Perception 결과 도착이 평소 {perc['median_ms']} ms에서 최대 {perc['max_ms']} ms로 늘었다. 메시지는 계속 발행됐다.",
            "proposed", perc))
    findings.append(Finding(
        "control", "control_tracking",
        "Control이 새 제동 명령을 바로 적용했는지" + (" — 늦은 적용 없음" if control["late"] == 0 else f" — 늦은 적용 {control['late']}회"),
        "rejected" if control["late"] == 0 else "proposed", control))
    findings.append(Finding(
        "planning", "planning_logic",
        "판단 로직 자체의 결함 (최신 입력에서도 늦게 제동)", "proposed",
        {"note": "로컬 정상 실행과 맥락 재생 실험으로 가른다"}))
    return EvidenceReport(failure, window, stale, misses, perc, braking, control, findings, steps, budget)


def _longest_run(stale: list[dict]) -> int:
    best = run = 0
    last = None
    for s in stale:
        run = run + 1 if s["consumed"] == last else 1
        last = s["consumed"]
        best = max(best, run)
    return best
