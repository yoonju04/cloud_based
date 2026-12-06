"""Replay a capsule's execution context on a local simulator.

The capsule does not carry the cloud machine. It carries when each module
ran, when each Perception message arrived, and which message Planning
actually consumed. This workload hands those timings back to the runtime,
so the same stack on a quiet laptop sees the same late and stale inputs.

Payloads are recomputed from the local world at the recorded times, not
copied: if a fix changes what the ego car does, the replay stays physical.
"""

from __future__ import annotations

from evaluation.workload_generator import PerceptionTiming, PlanningTiming


class ReplayWorkload:
    name = "replay"

    def __init__(self, timeline: dict) -> None:
        self.perc = {row["sequence_id"]: row for row in timeline["perception"]}
        self.plan = {row["k"]: row for row in timeline["planning"]}

    def perception(self, k: int, scheduled: float) -> PerceptionTiming:
        row = self.perc.get(k)
        if row is None:
            return PerceptionTiming(scheduled, scheduled + 0.008, scheduled + 0.009)
        return PerceptionTiming(row["execution_start"], row["execution_end"], row["receive_time"])

    def planning(self, k: int, scheduled: float) -> PlanningTiming:
        row = self.plan.get(k)
        if row is None:
            return PlanningTiming(scheduled, scheduled + 0.003)
        return PlanningTiming(row["execution_start"], row["execution_end"], None, row.get("consumed_sequence"))


def timeline_from_telemetry(perception: list[dict], planning: list[dict]) -> dict:
    """execution_timeline.json from recorded telemetry rows."""
    return {
        "perception": [
            {"sequence_id": int(r["message_id"][1:]), "message_id": r["message_id"], "scheduled_time": r["scheduled_time"],
             "execution_start": r["execution_start"], "execution_end": r["execution_end"],
             "publish_time": r["publish_time"], "receive_time": r["receive_time"]}
            for r in perception
        ],
        "planning": [
            {"k": int(r["message_id"][1:]), "message_id": r["message_id"], "scheduled_time": r["scheduled_time"],
             "execution_start": r["execution_start"], "execution_end": r["execution_end"],
             "consumed_message_id": r["consumed_message_id"],
             "consumed_sequence": int(r["consumed_message_id"][1:]) if r["consumed_message_id"] else None,
             "latest_available_id": r["state_snapshot"]["latest_available_id"],
             "data_age_ms": r["state_snapshot"]["data_age_ms"], "deadline_miss": r["state_snapshot"]["deadline_miss"]}
            for r in planning
        ],
    }
