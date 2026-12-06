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

    def __init__(self, timeline: dict, clamp: dict | None = None) -> None:
        self.perc = {row["sequence_id"]: row for row in timeline["perception"]}
        self.plan = {row["k"]: row for row in timeline["planning"]}
        self.clamp = clamp  # {"perception_latency_ms", "planning_start_jitter_ms", "planning_execution_ms"}

    def perception(self, k: int, scheduled: float) -> PerceptionTiming:
        row = self.perc.get(k)
        if row is None:
            return PerceptionTiming(scheduled, scheduled + 0.008, scheduled + 0.009)
        if self.clamp:
            limit = scheduled + self.clamp["perception_latency_ms"] / 1000
            receive = min(row["receive_time"], limit)
            return PerceptionTiming(row["execution_start"], min(row["execution_end"], receive), receive)
        return PerceptionTiming(row["execution_start"], row["execution_end"], row["receive_time"])

    def planning(self, k: int, scheduled: float) -> PlanningTiming:
        row = self.plan.get(k)
        if row is None:
            return PlanningTiming(scheduled, scheduled + 0.003)
        skip = None
        if row.get("consumed_sequence") is not None and row.get("latest_available_id"):
            skip = max(0, int(row["latest_available_id"][1:]) - row["consumed_sequence"])
        if self.clamp:
            start = min(row["execution_start"], scheduled + self.clamp["planning_start_jitter_ms"] / 1000)
            end = min(row["execution_end"] - row["execution_start"], self.clamp["planning_execution_ms"] / 1000) + start
            return PlanningTiming(start, end, None, row.get("consumed_sequence"), skip)
        return PlanningTiming(row["execution_start"], row["execution_end"], None, row.get("consumed_sequence"), skip)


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
