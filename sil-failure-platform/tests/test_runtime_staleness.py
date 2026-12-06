"""Perception runs in another process. The world tick does not wait for it."""

from __future__ import annotations

import os
import statistics

from evaluation.failure_oracle import judge
from evaluation.scenario_runner import run_realtime_scenario
from evaluation.workload_generator import benchmark_workload_count, measure_perception_durations


def test_background_load_overruns_the_perception_deadline():
    solo = measure_perception_durations("heavy", repeats=5, workloads=0)
    contended = measure_perception_durations(
        "heavy",
        repeats=5,
        workloads=benchmark_workload_count(),
    )
    solo_median = statistics.median(solo)
    contended_median = statistics.median(contended)
    assert solo_median < 0.025
    assert contended_median > solo_median * 1.25
    assert max(contended) > 0.025


def test_realtime_overrun_raises_data_age_and_collides():
    bundle = run_realtime_scenario(
        duration_s=7.2,
        intensity="heavy",
        min_overrun_s=0.25,
        workload_count=4,
        backend="kinematic",
        name="stale-realtime",
        mode="test-guaranteed-overrun",
        verbose=False,
    )
    assert bundle.perception_pid is not None
    assert bundle.perception_pid != os.getpid()
    assert len(bundle.workload_pids) == 4
    assert all(pid != os.getpid() for pid in bundle.workload_pids)
    ages = [int(row["data_age_ms"]) for row in bundle.planning_rows]
    assert _contains(ages, [50, 100, 150]), ages[:12]
    stats = bundle.perception_duration_stats()
    assert stats["max_s"] > 0.20
    assert stats["overrun_count"] >= 1
    verdict = judge(bundle)
    assert verdict["collision"] is True
    assert bundle.collision_time_s is not None
    gaps = [bundle.world_tick_wall[index + 1] - bundle.world_tick_wall[index] for index in range(len(bundle.world_tick_wall) - 1)]
    assert statistics.median(gaps) < 0.040
    # The world tick's own body stays short while perception jobs run long.
    late = [
        woke - scheduled
        for woke, scheduled in zip(bundle.world_tick_wall, bundle.world_tick_scheduled_wall)
    ]
    assert statistics.median(late) < 0.015


def _contains(values, needle) -> bool:
    for index in range(len(values) - len(needle) + 1):
        if values[index : index + len(needle)] == needle:
            return True
    return False
