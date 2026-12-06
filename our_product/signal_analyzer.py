"""Signal analysis over telemetry: timing anomalies, with no expected answer given.

Every check reads only the recorded telemetry and the world truth. None of
them knows how the run was loaded.
"""

from __future__ import annotations

from statistics import median


def stale_consumption(planning: list[dict]) -> list[dict]:
    """Planning executions that used an older message while a newer one had arrived."""
    out = []
    for row in planning:
        snap = row["state_snapshot"]
        consumed, latest = row["consumed_message_id"], snap.get("latest_available_id")
        if consumed and latest and consumed < latest:
            out.append({"t": row["execution_start"], "planning_id": row["message_id"], "consumed": consumed,
                        "latest": latest, "data_age_ms": snap.get("data_age_ms"),
                        "skipped": int(latest[1:]) - int(consumed[1:])})
    return out


def deadline_misses(planning: list[dict]) -> list[dict]:
    return [{"t": r["scheduled_time"], "planning_id": r["message_id"],
             "late_ms": round((r["execution_end"] - r["scheduled_time"] - 0.05) * 1000, 1)}
            for r in planning if r["state_snapshot"].get("deadline_miss")]


def perception_latency(perception: list[dict]) -> dict:
    latency = [(r["scheduled_time"], (r["receive_time"] - r["scheduled_time"]) * 1000) for r in perception]
    base = median(v for _, v in latency) if latency else 0.0
    spikes = [(t, v) for t, v in latency if v > 3 * base and v > 20]
    return {"median_ms": round(base, 1), "max_ms": round(max((v for _, v in latency), default=0.0), 1),
            "spikes": len(spikes), "first_spike_t": spikes[0][0] if spikes else None,
            "last_spike_t": spikes[-1][0] if spikes else None}


def braking_reaction(truth: list[dict], planning: list[dict]) -> dict:
    """When the world needed braking vs when Planning first commanded it."""
    need = next((r["t"] for r in truth if r["lead_in_lane"] and r["ego_v"] - r["lead_v"] > 0.5
                 and (r["ego_v"] - r["lead_v"]) ** 2 / (2 * max(r["gap"] - 2.0, 0.1)) > 2.0), None)
    command = next((round(r["execution_end"], 3) for r in planning if r["output_payload"].get("emergency_braking")), None)
    applied = next((r["t"] for r in truth if r["brake"] > 0.3), None)
    return {"needed_t": need, "commanded_t": command, "applied_t": applied,
            "delay_s": round(command - need, 3) if need is not None and command is not None else None}


def control_follows(truth: list[dict]) -> dict:
    """Did Control apply each new command within two world steps?"""
    late = 0
    total = 0
    last = None
    for i, row in enumerate(truth):
        if row["command_id"] != last and row["command_id"] is not None:
            total += 1
            target = row["target_accel"]
            window = truth[i:i + 3]
            if target < -1.0 and not any(r["brake"] > 0.05 for r in window):
                late += 1
            last = row["command_id"]
    return {"commands": total, "late": late}


def series(perception: list[dict], planning: list[dict], truth: list[dict], t0: float, t1: float) -> dict:
    """Lanes for the capsule's signal view."""
    def keep(t):
        return t0 - 1e-9 <= t <= t1 + 1e-9

    return {
        "planning.data_age_ms": [{"t": r["execution_start"], "v": r["state_snapshot"]["data_age_ms"] or 0.0}
                                 for r in planning if keep(r["execution_start"])],
        "planning.skipped_messages": [{"t": r["execution_start"], "v": (int(r["state_snapshot"]["latest_available_id"][1:]) - int(r["consumed_message_id"][1:]))
                                       if r["consumed_message_id"] and r["state_snapshot"]["latest_available_id"] else 0}
                                      for r in planning if keep(r["execution_start"])],
        "perception.latency_ms": [{"t": r["scheduled_time"], "v": round((r["receive_time"] - r["scheduled_time"]) * 1000, 1)}
                                  for r in perception if keep(r["scheduled_time"])],
        "planning.target_accel": [{"t": r["execution_end"], "v": r["output_payload"]["target_acceleration"]}
                                  for r in planning if keep(r["execution_end"])],
        "world.gap_m": [{"t": r["t"], "v": r["gap"] if r["lead_in_lane"] else None} for r in truth[::5] if keep(r["t"]) and r["lead_in_lane"]],
        "world.ego_speed": [{"t": r["t"], "v": r["ego_v"]} for r in truth[::5] if keep(r["t"])],
    }
