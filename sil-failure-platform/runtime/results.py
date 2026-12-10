"""Run bundle shared by the logical simulator and the realtime scheduler."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class RunBundle:
    name: str
    simulator: str
    mode: str
    seed: int
    records: list[dict] = field(default_factory=list)
    trajectory: list[dict] = field(default_factory=list)
    timeline: list[dict] = field(default_factory=list)
    planning_rows: list[dict] = field(default_factory=list)
    perception_rows: list[dict] = field(default_factory=list)
    initial_state: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)
    min_gap_m: float = math.inf
    min_ttc_s: float = math.inf
    min_gap_time_s: float | None = None
    collision_time_s: float | None = None
    brake_onset_s: float | None = None
    max_data_age_ms: float = 0.0
    perception_duration_s: list[float] = field(default_factory=list)
    workload_pids: list[int] = field(default_factory=list)
    perception_pid: int | None = None
    runtime_config: dict = field(default_factory=dict)
    world_tick_wall: list[float] = field(default_factory=list)
    world_tick_scheduled_wall: list[float] = field(default_factory=list)

    def perception_duration_stats(self) -> dict:
        samples = list(self.perception_duration_s)
        if not samples:
            return {"count": 0, "mean_s": 0.0, "max_s": 0.0, "p95_s": 0.0}
        ordered = sorted(samples)
        p95_index = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
        return {
            "count": len(samples),
            "mean_s": sum(samples) / len(samples),
            "max_s": ordered[-1],
            "p95_s": ordered[p95_index],
            "overrun_count": sum(1 for value in samples if value > 0.025),
        }


def apply_trajectory_metrics(bundle: RunBundle) -> RunBundle:
    min_gap = math.inf
    min_gap_t = None
    min_ttc = math.inf
    collision = None
    for point in bundle.trajectory:
        gap = float(point["gap"])
        if gap < min_gap:
            min_gap = gap
            min_gap_t = float(point["simulation_time"])
        if gap <= 0.0 and collision is None:
            collision = float(point["simulation_time"])
        relative = float(point["lead_v"]) - float(point["ego_v"])
        if gap > 0.0 and relative < -0.05:
            ttc = gap / (-relative)
            if ttc < min_ttc:
                min_ttc = ttc
    bundle.min_gap_m = min_gap if bundle.trajectory else math.inf
    bundle.min_gap_time_s = min_gap_t
    bundle.min_ttc_s = min_ttc if min_ttc < math.inf else math.inf
    bundle.collision_time_s = collision
    if bundle.planning_rows:
        bundle.max_data_age_ms = max(float(row["data_age_ms"]) for row in bundle.planning_rows)
        for row in bundle.planning_rows:
            if row["emergency_braking"] and bundle.brake_onset_s is None:
                bundle.brake_onset_s = float(row["simulation_time"])
    return bundle
