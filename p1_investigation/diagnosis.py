"""원인 분석 에이전트. 진단 오케스트레이터와 인지·판단·제어·환경 협력 에이전트.

Each collaborator is a deterministic signal check. The orchestrator does
not set root_cause. A supported hypothesis is still only an initial
candidate until a person confirms it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sim_stack.aeb import (
    A2A_EXTRA_LOOKBACK_S,
    DELAY_NORMAL_LIMIT_MS,
    PERCEPTION_TOLERANCE_M,
    REFERENCE_DIGEST,
    SENSOR_DELAY_S,
)


@dataclass
class Finding:
    module: str
    dedupe_key: str
    statement: str
    prediction: str | None
    state: str
    rationale: str
    evidence_topics: list[str]


@dataclass
class ExperimentProposal:
    dedupe_key: str
    name: str
    mode: str
    hypothesis_key: str
    changeset: dict
    prediction: str


@dataclass
class DiagnosisReport:
    findings: list[Finding]
    proposals: list[ExperimentProposal] = field(default_factory=list)
    root_cause: None = None
    implementation: str = "deterministic-collaborators"


class PerceptionCollaborator:
    module = "perception"

    def assess(self, document: dict) -> Finding:
        error = _compensated_distance_error(document["signals"])
        state = "rejected" if error <= PERCEPTION_TOLERANCE_M else "proposed"
        return Finding(
            module=self.module,
            dedupe_key="cause:perception",
            statement="인지 모듈이 선행 차량의 거리·감속을 오인식했다",
            prediction="인지 출력을 정답으로 바꿔도 판단 버그가 남으면 충돌은 유지된다",
            state=state,
            rationale=f"지연 {SENSOR_DELAY_S:.2f}s를 보정한 거리 오차 최대 {error:.2f} m. 정답 일치."
            if state == "rejected"
            else f"보정 후에도 거리 오차 {error:.2f} m",
            evidence_topics=["perception.lead_distance_m", "sim.gt.lead_distance_m"],
        )


class PlanningCollaborator:
    module = "planning"

    def assess(self, document: dict) -> Finding:
        planned, required = _sustained_pair(document["signals"])
        gap = abs(planned - required)
        state = "proposed" if gap >= 1.0 else "rejected"
        return Finding(
            module=self.module,
            dedupe_key="cause:planning",
            statement="판단 모듈이 15m 미만·급감속 구간에서 목표 감속을 과소 계산했다",
            prediction="판단 모듈만 참조 버전으로 교체하면 REQ-AEB-012가 통과한다",
            state=state,
            rationale=f"필요 {required:.1f} m/s²인데 계획 {planned:.1f} m/s². 초기 원인 후보."
            if state == "proposed"
            else "목표 감속과 필요 감속이 같다",
            evidence_topics=["planning.target_decel_mps2", "sim.required_decel_mps2"],
        )


class ControlCollaborator:
    module = "control"

    def assess(self, document: dict) -> Finding:
        gap = _paired_gap(
            document["signals"], "control.brake_decel_mps2", "planning.target_decel_mps2", absolute=True
        )
        state = "rejected" if gap <= 0.05 else "proposed"
        return Finding(
            module=self.module,
            dedupe_key="cause:control",
            statement="제어 모듈이 목표 감속을 추종하지 못했다",
            prediction=None,
            state=state,
            rationale="브레이크 명령이 판단 목표와 같다. 계획대로."
            if state == "rejected"
            else f"브레이크와 목표의 차이 {gap:.2f}",
            evidence_topics=["control.brake_decel_mps2", "planning.target_decel_mps2"],
        )


class EnvironmentCollaborator:
    module = "environment"

    def assess(self, document: dict) -> Finding:
        failure = float(document["failure_context"]["failure_time_s"])
        samples = [
            (float(message["t"]), float(message["value"]))
            for message in document["signals"]
            if message["topic"] == "environment.sensor_delay_ms"
        ]
        needed = failure - A2A_EXTRA_LOOKBACK_S
        if not samples or min(time for time, _value in samples) > needed + 1e-6:
            state = "inconclusive"
            rationale = "앞 10초 구간이 캡슐에 없어 지연이 더 일찍 시작됐는지 아직 모른다"
        else:
            worst = max(value for _time, value in samples)
            state = "rejected" if worst <= DELAY_NORMAL_LIMIT_MS else "proposed"
            rationale = (
                f"확장 구간 최대 지연 {worst:.0f} ms. 기준 {DELAY_NORMAL_LIMIT_MS:.0f} ms 안이라 지연 정상."
                if state == "rejected"
                else f"지연 {worst:.0f} ms가 기준을 넘는다"
            )
        return Finding(
            module=self.module,
            dedupe_key="cause:environment",
            statement="센서 지연 또는 맵·타이밍이 충돌을 유발했다",
            prediction=None,
            state=state,
            rationale=rationale,
            evidence_topics=["environment.sensor_delay_ms", "environment.map_id"],
        )


class DiagnosisOrchestrator:
    def __init__(self, collaborators=None):
        self.collaborators = collaborators or [
            PerceptionCollaborator(),
            PlanningCollaborator(),
            ControlCollaborator(),
            EnvironmentCollaborator(),
        ]

    def run(self, document: dict) -> DiagnosisReport:
        findings = [collaborator.assess(document) for collaborator in self.collaborators]
        proposals: list[ExperimentProposal] = []
        planning = next(item for item in findings if item.module == "planning")
        if planning.state == "proposed":
            proposals.append(
                ExperimentProposal(
                    dedupe_key="compare:planning-reference",
                    name="planning-reference-swap",
                    mode="closed_loop",
                    hypothesis_key=planning.dedupe_key,
                    changeset={"module": "planning", "image": "reference", "digest": REFERENCE_DIGEST},
                    prediction=planning.prediction or "",
                )
            )
        return DiagnosisReport(findings=findings, proposals=proposals, root_cause=None)


def _series(signals: list[dict], topic: str) -> dict[float, float]:
    rows = {}
    for message in signals:
        if message["topic"] == topic and isinstance(message["value"], (int, float)):
            rows[round(float(message["t"]), 3)] = float(message["value"])
    return rows


def _compensated_distance_error(signals: list[dict]) -> float:
    perceived = _series(signals, "perception.lead_distance_m")
    truth = _series(signals, "sim.gt.lead_distance_m")
    worst = 0.0
    for timestamp, value in perceived.items():
        expected = _lookup(truth, timestamp - SENSOR_DELAY_S)
        if expected is None:
            continue
        worst = max(worst, abs(value - expected))
    return worst


def _lookup(series: dict[float, float], t_query: float) -> float | None:
    found = None
    for timestamp in sorted(series):
        if timestamp <= t_query + 1e-9:
            found = series[timestamp]
        else:
            break
    return found


def _sustained_pair(signals: list[dict]) -> tuple[float, float]:
    planned = _series(signals, "planning.target_decel_mps2")
    required = _series(signals, "sim.required_decel_mps2")
    active = []
    for timestamp, req in required.items():
        if req > 0 and timestamp in planned:
            active.append((timestamp, planned[timestamp], req))
    if not active:
        return 0.0, 0.0
    active.sort()
    opened = active[0][0]
    sustained = [item for item in active if item[0] >= opened + 0.2 - 1e-9] or active
    _timestamp, plan, req = max(sustained, key=lambda item: abs(item[1] - item[2]))
    return plan, req


def _paired_gap(signals: list[dict], left: str, right: str, absolute: bool) -> float:
    a = _series(signals, left)
    b = _series(signals, right)
    worst = 0.0
    for timestamp, value in a.items():
        if timestamp in b:
            other = b[timestamp]
            worst = max(worst, abs(value - other) if absolute else abs(value - (-other)))
    return worst
