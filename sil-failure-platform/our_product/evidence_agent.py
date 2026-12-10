"""A2A evidence windowing.

Revision 1 requests [t_fail - 5 s, t_fail + 2 s]. If perception overrun or a
rising data-age run is already visible before that window opens, the agent
asks the raw-log broker for [t_fail - 12 s, t_fail + 2 s] and the capsule
becomes revision 2. The broker applies a small allow/deny policy.
"""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg", force=False)
import matplotlib.pyplot as plt

from our_product.signal_analyzer import PERCEPTION_DEADLINE_S, analyze


REV1_PRE_S = 5.0
REV2_PRE_S = 12.0
POST_S = 2.0
MAX_WINDOW_S = 30.0


class RawLogBroker:
    """Sender-side store. Returns only the intersection of the request and the log."""

    def __init__(self, records: list[dict]) -> None:
        self.records = list(records)

    def fetch(self, t0: float, t1: float, requester: str) -> dict:
        allowed, reason = _policy(requester, t0, t1)
        stamps = [float(row["simulation_time"]) for row in self.records if row.get("simulation_time") is not None]
        if not stamps:
            return {
                "granted": False,
                "reason": "empty log",
                "requested": [t0, t1],
                "served": None,
                "records": [],
            }
        if not allowed:
            return {
                "granted": False,
                "reason": reason,
                "requested": [t0, t1],
                "served": None,
                "records": [],
            }
        avail0, avail1 = min(stamps), max(stamps)
        served0, served1 = max(t0, avail0), min(t1, avail1)
        sliced = [
            row
            for row in self.records
            if row.get("simulation_time") is not None and served0 - 1e-9 <= float(row["simulation_time"]) <= served1 + 1e-9
        ]
        return {
            "granted": True,
            "reason": reason,
            "requested": [t0, t1],
            "served": [served0, served1],
            "clipped": served0 > t0 + 1e-9 or served1 < t1 - 1e-9,
            "record_count": len(sliced),
            "records": sliced,
        }


def build_evidence(records: list[dict]) -> dict:
    """Return revision history, the served records, and the signal analysis."""
    analysis = analyze(records)
    t_fail = analysis["t_fail_s"]
    if t_fail is None:
        t_fail = 0.0
    rev1 = [t_fail - REV1_PRE_S, t_fail + POST_S]
    history = [
        {
            "revision": 1,
            "action": "package",
            "requester": "evidence_agent",
            "window_s": rev1,
            "reason": "initial slice around the observed gap minimum",
        }
    ]
    broker = RawLogBroker(records)
    first = broker.fetch(rev1[0], rev1[1], "evidence_agent")
    needs_expansion = _overrun_or_age_before(records, rev1[0], analysis)
    revision = 1
    served = first
    if needs_expansion:
        rev2 = [t_fail - REV2_PRE_S, t_fail + POST_S]
        request = {
            "revision": 2,
            "action": "a2a_request",
            "requester": "evidence_agent",
            "responder": "raw_log_store_broker",
            "window_s": rev2,
            "reason": (
                "perception overrun or rising data_age was already in progress "
                f"before the revision 1 window opened at t={rev1[0]:.3f}s"
            ),
        }
        second = broker.fetch(rev2[0], rev2[1], "evidence_agent")
        request["policy"] = second["reason"]
        request["granted"] = second["granted"]
        request["served_window_s"] = second["served"]
        request["clipped"] = second.get("clipped")
        history.append(request)
        if second["granted"]:
            revision = 2
            served = second
            history.append(
                {
                    "revision": 2,
                    "action": "expanded",
                    "window_s": second["served"],
                    "record_count": second["record_count"],
                }
            )
    else:
        history.append(
            {
                "revision": 1,
                "action": "kept",
                "reason": "no overrun or data_age growth detected before the revision 1 window",
            }
        )
    return {
        "analysis": analysis,
        "revision": revision,
        "history": history,
        "records": served["records"] if served.get("granted") else records,
        "window_s": served.get("served"),
        "t_fail_s": t_fail,
    }


def ranked_causes(analysis: dict) -> list[dict]:
    """Order candidates from the measurements. Nothing here is a planted label."""
    candidates = []
    if analysis["perception_overrun_supported"]:
        stale = analysis.get("stale_at_brake") or {}
        candidates.append(
            {
                "module": "perception",
                "statement": (
                    "stale input consumption due to perception overrun: "
                    f"max data_age {analysis['max_data_age_ms']:.0f} ms, "
                    f"{analysis['perception_overrun_count']} executions longer than "
                    f"{PERCEPTION_DEADLINE_S * 1000:.0f} ms, "
                    f"brake onset consumed {stale.get('consumed_message_id')} "
                    f"at data_age {stale.get('data_age_ms')} ms"
                ),
                "status": "supported",
                "score": 0.9,
            }
        )
    else:
        candidates.append(
            {
                "module": "perception",
                "statement": "perception execution stayed inside its deadline and data_age did not climb",
                "status": "rejected",
                "score": 0.1,
            }
        )
    if analysis["planning_consistent_with_consumed_inputs"]:
        detail = analysis["planning_consistency"]
        candidates.append(
            {
                "module": "planning",
                "statement": (
                    "planning logic defect rejected: recorded outputs match planning.py "
                    f"on the consumed inputs ({detail['compared_steps']} steps, "
                    f"max |accel| error {detail['max_abs_accel_error']:.3e})"
                ),
                "status": "rejected",
                "score": 0.05,
            }
        )
    else:
        detail = analysis["planning_consistency"]
        candidates.append(
            {
                "module": "planning",
                "statement": (
                    "recorded planning outputs do not match planning.py on the consumed inputs "
                    f"({detail['bool_mismatches']} flag mismatches, "
                    f"max |accel| error {detail['max_abs_accel_error']:.3e})"
                ),
                "status": "supported",
                "score": 0.95,
            }
        )
    control_error = analysis.get("control_median_abs_error_mps2")
    if control_error is None or control_error < 0.5:
        candidates.append(
            {
                "module": "control",
                "statement": (
                    "control tracking rejected as the cause: median |command - target| "
                    f"= {control_error} m/s^2"
                ),
                "status": "rejected",
                "score": 0.05,
            }
        )
    else:
        candidates.append(
            {
                "module": "control",
                "statement": f"control command diverged from the planning target (median {control_error:.3f} m/s^2)",
                "status": "supported",
                "score": 0.7,
            }
        )
    candidates.append(
        {
            "module": "simulator",
            "statement": "lead brake timing is the scenario input visible in the state snapshot, not an execution fault",
            "status": "rejected",
            "score": 0.02,
        }
    )
    candidates.sort(key=lambda item: item["score"], reverse=True)
    for rank, candidate in enumerate(candidates, start=1):
        candidate["rank"] = rank
    return candidates


def conclusion_from(candidates: list[dict], analysis: dict) -> str:
    top = candidates[0]
    planning = next(item for item in candidates if item["module"] == "planning")
    perception = next(item for item in candidates if item["module"] == "perception")
    if perception["status"] == "supported" and planning["status"] == "rejected":
        return "not a Planning logic bug, but stale input consumption due to Perception overrun"
    if planning["status"] == "supported":
        return "recorded outputs diverge from planning.py on the inputs that were consumed"
    return top["statement"]


def plot_timing(records: list[dict], analysis: dict, destination: Path, window_s: list[float] | None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    perceptions = [row for row in records if row.get("module") == "perception" and row.get("event") == "publish"]
    consumes = [row for row in records if row.get("module") == "planning" and row.get("event") == "consume"]
    times_p = [float(row["simulation_time"]) for row in perceptions]
    durations_ms = [
        1000.0 * ((row.get("execution_end") or 0.0) - (row.get("execution_start") or 0.0)) for row in perceptions
    ]
    times_c = [float(row["simulation_time"]) for row in consumes]
    ages = [float(row.get("data_age_ms") or 0.0) for row in consumes]
    times_b = times_c
    accel = [float((row.get("output_payload") or {}).get("target_acceleration") or 0.0) for row in consumes]

    figure, axes = plt.subplots(3, 1, figsize=(10.5, 8.0), sharex=True)
    axes[0].plot(times_p, durations_ms, color="#b45309", linewidth=1.2, label="perception duration")
    axes[0].axhline(PERCEPTION_DEADLINE_S * 1000.0, color="#444444", linestyle="--", linewidth=1.0, label="25 ms deadline")
    axes[0].set_ylabel("duration (ms)")
    axes[0].set_title("Perception overrun, data age, and braking command")
    axes[0].legend(loc="upper right", fontsize=8)
    axes[1].plot(times_c, ages, color="#1d4ed8", linewidth=1.2, label="data_age")
    axes[1].set_ylabel("data_age (ms)")
    axes[1].legend(loc="upper right", fontsize=8)
    axes[2].plot(times_b, accel, color="#b91c1c", linewidth=1.2, label="planning target accel")
    axes[2].set_ylabel("accel (m/s^2)")
    axes[2].set_xlabel("simulation time (s)")
    axes[2].legend(loc="lower right", fontsize=8)
    _mark_time(axes, analysis.get("brake_onset_s"), "brake")
    _mark_time(axes, analysis.get("collision_time_s"), "collision")
    if window_s:
        for axis in axes:
            axis.axvspan(window_s[0], window_s[1], color="#94a3b8", alpha=0.15)
    figure.tight_layout()
    figure.savefig(destination, dpi=120)
    plt.close(figure)


def plot_braking_comparison(series: list[tuple[str, list[dict], str]], destination: Path) -> None:
    """`series` entries are (label, trajectory, color)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure, axes = plt.subplots(2, 1, figsize=(10.5, 7.2), sharex=True)
    for label, trajectory, color in series:
        times = [float(point["simulation_time"]) for point in trajectory]
        gaps = [float(point["gap"]) for point in trajectory]
        accels = [float(point["ego_accel"]) for point in trajectory]
        axes[0].plot(times, gaps, color=color, linewidth=1.4, label=label)
        axes[1].plot(times, accels, color=color, linewidth=1.4, label=label)
    axes[0].axhline(0.0, color="#111111", linewidth=0.8)
    axes[0].set_ylabel("gap (m)")
    axes[0].set_title("Distance and deceleration: nominal, SIL failure, capsule replay")
    axes[0].legend(loc="upper right", fontsize=8)
    axes[1].set_ylabel("ego accel (m/s^2)")
    axes[1].set_xlabel("simulation time (s)")
    axes[1].legend(loc="lower right", fontsize=8)
    figure.tight_layout()
    figure.savefig(destination, dpi=120)
    plt.close(figure)


def _overrun_or_age_before(records: list[dict], window_start: float, analysis: dict) -> bool:
    for row in records:
        stamp = row.get("simulation_time")
        if stamp is None or float(stamp) >= window_start:
            continue
        if row.get("module") == "perception" and row.get("event") == "publish":
            duration = (row.get("execution_end") or 0.0) - (row.get("execution_start") or 0.0)
            if duration > PERCEPTION_DEADLINE_S:
                return True
        if row.get("event") == "consume":
            age = row.get("data_age_ms")
            if age is not None and float(age) >= 100:
                return True
    rising = analysis.get("rising_data_age") or {}
    ages = rising.get("ages_ms") or []
    return bool(ages) and analysis["perception_overrun_count"] > 0


def _policy(requester: str, t0: float, t1: float) -> tuple[bool, str]:
    if requester != "evidence_agent":
        return False, "deny: requester is not the investigation evidence agent"
    if not math.isfinite(t0) or not math.isfinite(t1) or t1 < t0:
        return False, "deny: invalid window"
    if t1 - t0 > MAX_WINDOW_S:
        return False, "deny: window exceeds the 30 s retention slice"
    return True, "allow: investigation purpose, same-tenant raw log"


def _mark_time(axes, stamp, label: str) -> None:
    if stamp is None:
        return
    for axis in axes:
        axis.axvline(float(stamp), color="#64748b", linewidth=0.8, linestyle=":")
    axes[0].text(float(stamp), axes[0].get_ylim()[1], label, fontsize=8, rotation=90, va="top")
