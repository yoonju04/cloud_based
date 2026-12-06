"""개발팀 재현 에이전트.

Checks the capsule hash, replays the recorded perception inputs through the
buggy planning function (open-loop), and re-runs the kinematic stand-in
three times with the local vehicle-model gap (closed-loop stand-in).

Without esmini the closed loop is the kinematic stand-in, and the 0.1 s shift
stands in for the vehicle-model difference the concept draft calls out. With
esmini the service passes `replay`, which reruns the capsule's scenario on
esmini on this machine.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from p0_capsule.package import canonical_hash
from sim_stack.aeb import (
    A2A_EXTRA_LOOKBACK_S,
    POST_S,
    REPLAY_CUT_IN_DISTANCE_M,
    generate_log,
    planning_buggy,
)


@dataclass
class A2ASuggestion:
    topic: str
    t_start: float
    t_end: float
    reason: str
    requester: str = "reproduction_agent"


@dataclass
class ReproductionReport:
    integrity_ok: bool
    execution_error: bool
    open_loop_match_ratio: float
    sil_failure_time_s: float
    replay_failure_time_s: float | None
    runs: int
    reproduced_runs: int
    variability: str
    summary: str
    suggestions: list[A2ASuggestion] = field(default_factory=list)
    implementation: str = "deterministic-stand-in"


def reproduce(document: dict, *, stored_signals_sha256: str, object_sha256: str | None,
              replay=None, implementation: str = "deterministic-stand-in") -> ReproductionReport:
    signals = document["signals"]
    recomputed = canonical_hash(signals)
    integrity_ok = recomputed == stored_signals_sha256 == document["signals_sha256"]
    if object_sha256 is not None:
        integrity_ok = integrity_ok and object_sha256 == document["signals_sha256"]
    failure_time = float(document["failure_context"]["failure_time_s"])
    if not integrity_ok:
        return ReproductionReport(
            integrity_ok=False,
            execution_error=True,
            open_loop_match_ratio=0.0,
            sil_failure_time_s=failure_time,
            replay_failure_time_s=None,
            runs=0,
            reproduced_runs=0,
            variability="0/0",
            summary="캡슐 해시가 맞지 않아 재현을 실행하지 않았다. 재현 실패가 아니라 실행 오류다.",
        )

    ratio = _open_loop_ratio(signals)
    if replay is None:
        def replay():
            return generate_log(cut_in_distance_m=REPLAY_CUT_IN_DISTANCE_M).failure_time_s
    replay_times = [replay() for _ in range(3)]
    reproduced = [item for item in replay_times if item is not None]
    variability = f"{len(reproduced)}/{len(replay_times)}"
    replay_time = replay_times[0]
    suggestions = _lookback_request(document, failure_time)
    replay_text = "충돌 없음" if replay_time is None else f"{replay_time:.1f}초"
    summary = (
        f"충돌 SIL {failure_time:.1f}초 vs 로컬 {replay_text}, 재현 {variability}. "
        f"녹화 입력 재생 일치도 {ratio:.0%}."
    )
    return ReproductionReport(
        integrity_ok=True,
        execution_error=False,
        open_loop_match_ratio=ratio,
        sil_failure_time_s=failure_time,
        replay_failure_time_s=replay_time,
        runs=len(replay_times),
        reproduced_runs=len(reproduced),
        variability=variability,
        summary=summary,
        suggestions=suggestions,
        implementation=implementation,
    )


def _open_loop_ratio(signals: list[dict]) -> float:
    distance = _series(signals, "perception.lead_distance_m")
    decel = _series(signals, "perception.lead_decel_mps2")
    planned = _series(signals, "planning.target_decel_mps2")
    total = 0
    matched = 0
    for timestamp, perceived in distance.items():
        if timestamp not in decel or timestamp not in planned:
            continue
        total += 1
        replayed = planning_buggy(float(perceived), float(decel[timestamp]))
        if abs(replayed - float(planned[timestamp])) < 1e-6:
            matched += 1
    if total == 0:
        return 0.0
    return matched / total


def _lookback_request(document: dict, failure_time: float) -> list[A2ASuggestion]:
    delay_times = [
        float(message["t"])
        for message in document["signals"]
        if message["topic"] == "environment.sensor_delay_ms"
    ]
    if not delay_times:
        covered_from = failure_time
    else:
        covered_from = min(delay_times)
    needed = round(failure_time - A2A_EXTRA_LOOKBACK_S, 3)
    if covered_from <= needed + 1e-6:
        return []
    return [
        A2ASuggestion(
            topic="environment.sensor_delay_ms",
            t_start=needed,
            t_end=round(failure_time + POST_S, 3),
            reason="센서 지연이 더 앞에서 시작됐을 수 있음",
        )
    ]


def _series(signals: list[dict], topic: str) -> dict[float, object]:
    return {
        round(float(message["t"]), 3): message["value"]
        for message in signals
        if message["topic"] == topic
    }
