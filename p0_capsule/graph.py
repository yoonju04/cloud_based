"""Module dependency graph and signal back-trace.

Failure signal → upstream modules → topics in the black-box window
(failure − 5 s .. failure + 2 s). Topic choice follows the edges.
Ground truth is attached as comparison evidence, not as a cause.
Confidential raw streams are catalogued and left out of the package.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from sim_stack.aeb import (
    DELAY_NORMAL_LIMIT_MS,
    PERCEPTION_TOLERANCE_M,
    REQUIRED_DECEL,
    SENSOR_DELAY_S,
)

MODULE_LABELS = {
    "perception": "인지",
    "planning": "판단",
    "control": "제어",
    "environment": "환경/시스템 SW",
    "sensor": "센서",
    "vehicle": "차량",
    "requirement": "요구사항",
    "ground_truth": "시뮬레이터 정답",
}

# source, target, latency seconds. target depends on source.
EDGES: tuple[tuple[str, str, float], ...] = (
    ("sensor", "perception", 0.04),
    ("environment", "perception", 0.04),
    ("perception", "planning", 0.02),
    ("environment", "planning", 0.0),
    ("planning", "control", 0.02),
    ("control", "vehicle", 0.05),
    ("vehicle", "requirement", 0.0),
)

CAUSE_MODULES = ("perception", "planning", "control", "environment")


@dataclass(frozen=True)
class TopicSpec:
    topic: str
    module: str
    classification: str
    selectable: bool
    unit: str


TOPIC_SPECS: tuple[TopicSpec, ...] = (
    TopicSpec("sensor.frame_ref", "sensor", "standard", True, "index"),
    TopicSpec("perception.lead_distance_m", "perception", "standard", True, "m"),
    TopicSpec("perception.lead_speed_mps", "perception", "standard", True, "m/s"),
    TopicSpec("perception.lead_decel_mps2", "perception", "standard", True, "m/s^2"),
    TopicSpec("planning.target_decel_mps2", "planning", "standard", True, "m/s^2"),
    TopicSpec("planning.path_id", "planning", "standard", True, "enum"),
    TopicSpec("control.brake_decel_mps2", "control", "standard", True, "m/s^2"),
    TopicSpec("control.steer_rad", "control", "standard", True, "rad"),
    TopicSpec("vehicle.accel_mps2", "vehicle", "standard", True, "m/s^2"),
    TopicSpec("vehicle.speed_mps", "vehicle", "standard", True, "m/s"),
    TopicSpec("environment.sensor_delay_ms", "environment", "standard", True, "ms"),
    TopicSpec("environment.map_id", "environment", "standard", True, "id"),
    TopicSpec("sim.gt.lead_distance_m", "ground_truth", "reference", True, "m"),
    TopicSpec("sim.gt.lead_decel_mps2", "ground_truth", "reference", True, "m/s^2"),
    TopicSpec("sim.required_decel_mps2", "ground_truth", "reference", True, "m/s^2"),
    TopicSpec("requirement.collision", "requirement", "standard", True, "bool"),
    TopicSpec("requirement.ttc_s", "requirement", "standard", True, "s"),
    TopicSpec("raw.camera", "sensor", "confidential", False, "blob"),
    TopicSpec("raw.lidar", "sensor", "confidential", False, "blob"),
)


@dataclass
class Backtrace:
    failure_time_s: float
    failure_topic: str
    t_start: float
    t_end: float
    modules: list[str]
    selected_topics: list[str]
    signals: list[dict]
    graph: dict
    initial_hypothesis: dict
    scores: dict[str, float] = field(default_factory=dict)


def upstream_modules(edges: tuple[tuple[str, str, float], ...], root: str = "requirement") -> list[str]:
    incoming: dict[str, list[str]] = defaultdict(list)
    for source, target, _latency in edges:
        incoming[target].append(source)
    order: list[str] = []
    seen: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        order.append(node)
        for parent in incoming.get(node, []):
            stack.append(parent)
    return order


def failure_time(messages: list[dict], topic: str = "requirement.collision") -> float:
    hits = [
        float(message["t"])
        for message in messages
        if message["topic"] == topic and _as_float(message["value"]) >= 1.0
    ]
    if not hits:
        raise ValueError(f"no failure sample on {topic}")
    return min(hits)


def backtrace(
    messages: list[dict],
    *,
    edges: tuple[tuple[str, str, float], ...] = EDGES,
    topics: tuple[TopicSpec, ...] = TOPIC_SPECS,
    pre_s: float = 5.0,
    post_s: float = 2.0,
    t_start: float | None = None,
    t_end: float | None = None,
    failure_topic: str = "requirement.collision",
) -> Backtrace:
    when = failure_time(messages, failure_topic)
    start = when - pre_s if t_start is None else t_start
    end = when + post_s if t_end is None else t_end
    modules = upstream_modules(edges, "requirement" if failure_topic.startswith("requirement") else failure_topic)
    module_set = set(modules)
    chosen = [
        spec
        for spec in topics
        if spec.selectable and (spec.module in module_set or spec.classification == "reference")
    ]
    window = [
        message
        for message in messages
        if start - 1e-6 <= float(message["t"]) <= end + 1e-6
        and any(message["topic"] == spec.topic for spec in chosen)
    ]
    by_topic = _by_topic(window)
    scores, summaries, stats = _score(by_topic)
    nodes = []
    for module in modules:
        role = "failure" if module == "requirement" else "upstream"
        nodes.append(
            {
                "id": module,
                "label": MODULE_LABELS.get(module, module),
                "role": role,
                "anomaly_score": round(scores.get(module, 0.0), 4),
                "summary": summaries.get(module, ""),
            }
        )
    if any(spec.module == "ground_truth" for spec in chosen):
        nodes.append(
            {
                "id": "ground_truth",
                "label": MODULE_LABELS["ground_truth"],
                "role": "reference",
                "anomaly_score": 0.0,
                "summary": "시뮬레이터 정답. 원인 경로가 아니다.",
            }
        )
    graph_edges = [
        {
            "source": source,
            "target": target,
            "latency_s": latency,
            "kind": "depends_on",
        }
        for source, target, latency in edges
        if source in module_set and target in module_set
    ]
    graph_edges.append(
        {
            "source": "ground_truth",
            "target": "perception",
            "latency_s": SENSOR_DELAY_S,
            "kind": "compares",
        }
    )
    graph_edges.append(
        {
            "source": "ground_truth",
            "target": "planning",
            "latency_s": 0.0,
            "kind": "compares",
        }
    )
    hypothesis = _initial_hypothesis(scores, stats)
    return Backtrace(
        failure_time_s=when,
        failure_topic=failure_topic,
        t_start=round(start, 3),
        t_end=round(end, 3),
        modules=modules,
        selected_topics=[spec.topic for spec in chosen],
        signals=window,
        graph={
            "root_signal": {"topic": failure_topic, "t": when},
            "window": {
                "t_start": round(start, 3),
                "t_end": round(end, 3),
                "rule": "failure_time-5s .. failure_time+2s"
                if t_start is None
                else "a2a-extended-window",
            },
            "nodes": nodes,
            "edges": graph_edges,
        },
        initial_hypothesis=hypothesis,
        scores=scores,
    )


def _initial_hypothesis(scores: dict[str, float], stats: dict) -> dict:
    ranked = sorted(
        ((scores.get(module, 0.0), module) for module in CAUSE_MODULES),
        reverse=True,
    )
    score, module = ranked[0]
    if score <= 0:
        return {
            "target_module": None,
            "statement": "선택한 구간에서 모듈 신호 이상이 보이지 않는다. 검증 전.",
            "state": "proposed",
            "status_label": "검증 전",
            "anomaly_score": 0.0,
        }
    planning = stats.get("planning", {})
    if module == "planning" and planning:
        statement = (
            f"판단 모듈이 급감속 구간에서 목표 감속을 {planning['planned']:.1f} m/s²로 냈고 "
            f"필요 감속은 {planning['required']:.1f} m/s²였다. "
            "검증 전 초기 가설이며 근본 원인이 아니다."
        )
    else:
        statement = (
            f"{MODULE_LABELS.get(module, module)} 신호의 이상이 가장 크다. "
            "검증 전 초기 가설이며 근본 원인이 아니다."
        )
    return {
        "target_module": module,
        "statement": statement,
        "state": "proposed",
        "status_label": "검증 전",
        "anomaly_score": round(score, 4),
    }


def _score(by_topic: dict[str, dict[float, object]]):
    scores: dict[str, float] = {}
    summaries: dict[str, str] = {}
    stats: dict[str, dict] = {}

    perception_error = _perception_error(by_topic)
    scores["perception"] = 0.0 if perception_error <= PERCEPTION_TOLERANCE_M else min(
        1.0, perception_error / PERCEPTION_TOLERANCE_M
    )
    summaries["perception"] = (
        f"센서 지연을 보정하면 정답과 최대 {perception_error:.2f} m 차이"
    )

    planned, required, p_at, r_at = _sustained_decel_gap(by_topic)
    scores["planning"] = 0.0 if required == 0 else min(1.0, abs(planned - required) / REQUIRED_DECEL)
    summaries["planning"] = f"목표 감속 {planned:.1f} m/s², 필요 감속 {required:.1f} m/s²"
    stats["planning"] = {"planned": planned, "required": required}

    control_gap = _max_abs_gap(
        by_topic.get("control.brake_decel_mps2", {}),
        by_topic.get("planning.target_decel_mps2", {}),
    )
    scores["control"] = 0.0 if control_gap <= 0.05 else min(1.0, control_gap / REQUIRED_DECEL)
    summaries["control"] = f"브레이크와 판단 목표의 최대 차이 {control_gap:.2f} m/s²"

    vehicle_gap = _vehicle_gap(by_topic)
    scores["vehicle"] = 0.0 if vehicle_gap <= 0.05 else min(1.0, vehicle_gap / REQUIRED_DECEL)
    summaries["vehicle"] = f"차량 가속과 제동 명령의 최대 차이 {vehicle_gap:.2f}"

    delays = [float(value) for value in by_topic.get("environment.sensor_delay_ms", {}).values()]
    max_delay = max(delays) if delays else 0.0
    scores["environment"] = (
        0.0 if max_delay <= DELAY_NORMAL_LIMIT_MS else min(1.0, (max_delay - DELAY_NORMAL_LIMIT_MS) / DELAY_NORMAL_LIMIT_MS)
    )
    summaries["environment"] = f"구간 내 최대 센서 지연 {max_delay:.0f} ms (기준 {DELAY_NORMAL_LIMIT_MS:.0f} ms)"

    collision = by_topic.get("requirement.collision", {})
    scores["requirement"] = 1.0 if any(float(value) >= 1.0 for value in collision.values()) else 0.0
    ttcs = [float(value) for value in by_topic.get("requirement.ttc_s", {}).values()]
    min_ttc = min(ttcs) if ttcs else None
    summaries["requirement"] = f"충돌, 최소 TTC {min_ttc:.1f} s" if scores["requirement"] else "충돌 없음"
    scores["sensor"] = 0.0
    summaries["sensor"] = "프레임 참조만 포함. 원본 영상은 캡슐에 넣지 않는다."
    stats["min_ttc_s"] = min_ttc
    stats["perception_error_m"] = perception_error
    return scores, summaries, stats


def _perception_error(by_topic: dict[str, dict[float, object]]) -> float:
    perceived = by_topic.get("perception.lead_distance_m", {})
    truth = by_topic.get("sim.gt.lead_distance_m", {})
    if not perceived or not truth:
        return 0.0
    worst = 0.0
    for timestamp, value in perceived.items():
        expected = _lookup_value(truth, timestamp - SENSOR_DELAY_S)
        if expected is None:
            continue
        worst = max(worst, abs(float(value) - float(expected)))
    return worst


def _sustained_decel_gap(by_topic: dict[str, dict[float, object]]):
    planned = by_topic.get("planning.target_decel_mps2", {})
    required = by_topic.get("sim.required_decel_mps2", {})
    active = []
    for timestamp, req in required.items():
        if float(req) <= 0 or timestamp not in planned:
            continue
        active.append((timestamp, float(planned[timestamp]), float(req)))
    if not active:
        return 0.0, 0.0, None, None
    active.sort()
    opened = active[0][0]
    sustained = [item for item in active if item[0] >= opened + 0.2 - 1e-9]
    use = sustained or active
    timestamp, plan, req = max(use, key=lambda item: abs(item[1] - item[2]))
    return plan, req, timestamp, req


def _max_abs_gap(left: dict[float, object], right: dict[float, object]) -> float:
    worst = 0.0
    for timestamp, value in left.items():
        if timestamp in right and _is_number(value) and _is_number(right[timestamp]):
            worst = max(worst, abs(float(value) - float(right[timestamp])))
    return worst


def _vehicle_gap(by_topic: dict[str, dict[float, object]]) -> float:
    accel = by_topic.get("vehicle.accel_mps2", {})
    brake = by_topic.get("control.brake_decel_mps2", {})
    collision = by_topic.get("requirement.collision", {})
    worst = 0.0
    for timestamp, value in accel.items():
        if float(collision.get(timestamp, 0) or 0) >= 1:
            continue
        if timestamp in brake and _is_number(value) and _is_number(brake[timestamp]):
            worst = max(worst, abs(float(value) - (-float(brake[timestamp]))))
    return worst


def _by_topic(messages: list[dict]) -> dict[str, dict[float, object]]:
    grouped: dict[str, dict[float, object]] = defaultdict(dict)
    for message in messages:
        grouped[message["topic"]][round(float(message["t"]), 3)] = message["value"]
    return grouped


def _lookup_value(series: dict[float, object], t_query: float):
    found = None
    for timestamp in sorted(series):
        if timestamp <= t_query + 1e-9:
            found = series[timestamp]
        else:
            break
    return found


def _as_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
