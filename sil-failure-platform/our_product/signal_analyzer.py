"""No-oracle reading of a raw execution log.

The analyzer does not know which run was supposed to fail. It measures data
age, perception execution, deadline misses, and whether the recorded planning
outputs are what `autonomy.planning.plan` produces from the consumed inputs.
"""

from __future__ import annotations

import math

from autonomy.interfaces import PlanningInput
from autonomy.planning import PlannerState, plan
from telemetry.trace_schema import TRACE_FIELDS


PERCEPTION_DEADLINE_S = 0.025
PLANNING_PERIOD_MS = 50


def analyze(records: list[dict]) -> dict:
    consumes = [row for row in records if row.get("module") == "planning" and row.get("event") == "consume"]
    perceptions = [row for row in records if row.get("module") == "perception" and row.get("event") == "publish"]
    controls = [row for row in records if row.get("module") == "control" and row.get("event") == "execute"]

    ages = [_num(row.get("data_age_ms")) for row in consumes]
    durations = []
    for row in perceptions:
        durations.append(_duration_s(row))

    overrun_events = [
        {
            "simulation_time": row.get("simulation_time"),
            "message_id": row.get("message_id"),
            "duration_s": duration,
        }
        for row, duration in zip(perceptions, durations)
        if duration > PERCEPTION_DEADLINE_S
    ]
    publish_times = [row.get("simulation_time") for row in perceptions if row.get("simulation_time") is not None]
    deadline_misses = 0
    for earlier, later in zip(publish_times, publish_times[1:]):
        if later - earlier > PERCEPTION_DEADLINE_S + 1e-6:
            deadline_misses += 1

    brake_row = next((row for row in consumes if _emergency(row)), None)
    repeated = _repeated_consumes(consumes)
    consistent, consistency = _planning_consistent(consumes)
    control_error = _control_tracking_error(controls)

    gaps = []
    for row in records:
        snap = row.get("state_snapshot") or {}
        if snap.get("gap") is None or row.get("simulation_time") is None:
            continue
        gaps.append((float(row["simulation_time"]), float(snap["gap"]), snap.get("ttc")))
    collision_time = next((stamp for stamp, gap, _ttc in gaps if gap <= 0.0), None)
    if gaps:
        min_gap_t, min_gap, _ttc = min(gaps, key=lambda item: item[1])
    else:
        min_gap_t, min_gap = None, None
    min_ttc = None
    for _stamp, gap, ttc in gaps:
        if gap > 0.0 and ttc is not None and not math.isinf(float(ttc)):
            value = float(ttc)
            if min_ttc is None or value < min_ttc:
                min_ttc = value
    t_fail = collision_time if collision_time is not None else min_gap_t

    rising = _rising_age_run(consumes)
    stale_at_brake = None
    if brake_row is not None:
        stale_at_brake = {
            "simulation_time": brake_row.get("simulation_time"),
            "consumed_message_id": brake_row.get("consumed_message_id"),
            "data_age_ms": brake_row.get("data_age_ms"),
            "object_timestamp": (brake_row.get("input_payload") or {}).get("object_state", {}).get("timestamp"),
            "truth_gap_m": (brake_row.get("state_snapshot") or {}).get("gap"),
            "consumed_distance_m": (brake_row.get("input_payload") or {}).get("object_state", {}).get("distance"),
        }

    max_age = max(ages) if ages else 0.0
    perception_supported = bool(overrun_events) and max_age >= 100 and (rising["length"] >= 3 or max_age >= 150)
    return {
        "t_fail_s": t_fail,
        "collision_time_s": collision_time,
        "min_gap_m": min_gap,
        "min_gap_time_s": min_gap_t,
        "min_ttc_s": min_ttc,
        "brake_onset_s": None if brake_row is None else brake_row.get("simulation_time"),
        "max_data_age_ms": max_age,
        "data_age_ms": ages,
        "perception_duration_s": durations,
        "perception_overrun_count": len(overrun_events),
        "perception_overrun_events": overrun_events[:12],
        "perception_deadline_misses": deadline_misses,
        "repeated_message_runs": repeated[:8],
        "rising_data_age": rising,
        "stale_at_brake": stale_at_brake,
        "planning_consistent_with_consumed_inputs": consistent,
        "planning_consistency": consistency,
        "control_median_abs_error_mps2": control_error,
        "perception_overrun_supported": perception_supported,
        "trace_fields": list(TRACE_FIELDS),
    }


def _planning_consistent(consumes: list[dict]) -> tuple[bool, dict]:
    memory = PlannerState()
    compared = 0
    bool_mismatches = 0
    max_abs = 0.0
    for row in consumes:
        payload = row.get("input_payload") or {}
        if "object_state" not in payload:
            continue
        output, memory = plan(PlanningInput.from_dict(payload), memory)
        recorded = row.get("output_payload") or {}
        if "target_acceleration" not in recorded:
            continue
        compared += 1
        max_abs = max(max_abs, abs(output.target_acceleration - float(recorded["target_acceleration"])))
        if output.emergency_braking != bool(recorded.get("emergency_braking")):
            bool_mismatches += 1
    consistent = compared > 0 and bool_mismatches == 0 and max_abs <= 1e-6
    return consistent, {
        "compared_steps": compared,
        "bool_mismatches": bool_mismatches,
        "max_abs_accel_error": max_abs,
    }


def _control_tracking_error(controls: list[dict]) -> float | None:
    errors = []
    for row in controls:
        incoming = row.get("input_payload") or {}
        outgoing = row.get("output_payload") or {}
        if "target_acceleration" not in incoming or "acceleration" not in outgoing:
            continue
        errors.append(abs(float(outgoing["acceleration"]) - float(incoming["target_acceleration"])))
    if not errors:
        return None
    errors.sort()
    return errors[len(errors) // 2]


def _repeated_consumes(consumes: list[dict]) -> list[dict]:
    runs = []
    current_id = None
    current = None
    for row in consumes:
        message_id = row.get("consumed_message_id")
        if message_id == current_id and current is not None:
            current["count"] += 1
            current["end_s"] = row.get("simulation_time")
            current["end_data_age_ms"] = row.get("data_age_ms")
        else:
            if current and current["count"] >= 2:
                runs.append(current)
            current_id = message_id
            current = {
                "consumed_message_id": message_id,
                "count": 1,
                "start_s": row.get("simulation_time"),
                "end_s": row.get("simulation_time"),
                "start_data_age_ms": row.get("data_age_ms"),
                "end_data_age_ms": row.get("data_age_ms"),
            }
    if current and current["count"] >= 2:
        runs.append(current)
    runs.sort(key=lambda item: item["count"], reverse=True)
    return runs


def _rising_age_run(consumes: list[dict]) -> dict:
    best: list[float] = []
    current: list[float] = []
    previous = None
    for row in consumes:
        age = _num(row.get("data_age_ms"))
        if previous is not None and age == previous + PLANNING_PERIOD_MS:
            if not current:
                current = [previous, age]
            else:
                current.append(age)
        else:
            if len(current) > len(best):
                best = current
            current = []
        previous = age
    if len(current) > len(best):
        best = current
    return {
        "length": len(best),
        "ages_ms": best[:12],
        "contains_50_100_150": _contains_exact(best, [50, 100, 150]) or _contains_exact(
            [_num(row.get("data_age_ms")) for row in consumes],
            [50, 100, 150],
        ),
    }


def _contains_exact(values: list[float], needle: list[float]) -> bool:
    if len(values) < len(needle):
        return False
    for index in range(len(values) - len(needle) + 1):
        if all(values[index + offset] == item for offset, item in enumerate(needle)):
            return True
    return False


def _emergency(row: dict) -> bool:
    return bool((row.get("output_payload") or {}).get("emergency_braking"))


def _duration_s(row: dict) -> float:
    start = row.get("execution_start")
    end = row.get("execution_end")
    if start is None or end is None:
        return 0.0
    return float(end) - float(start)


def _num(value) -> float:
    if value is None:
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(number):
        return 0.0
    return number
