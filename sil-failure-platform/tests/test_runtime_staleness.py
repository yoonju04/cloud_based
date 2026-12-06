"""Perception runs in another process. The world tick does not wait for it."""

from __future__ import annotations

import os
import statistics

from evaluation.failure_oracle import judge
from evaluation.scenario_runner import run_realtime_scenario
from evaluation.workload_generator import benchmark_workload_count, measure_perception_durations


def test_background_load_overruns_the_perception_deadline():
    # Solo time depends on the CPU. A 22-core PC measures ~28 ms with no
    # load, so a fixed 25 ms cutoff fails there. Compare against the solo
    # samples taken in this same process, and retry: a short BLAS burst is
    # sometimes scheduled before the hogs are.
    workers = benchmark_workload_count()
    assert workers > (os.cpu_count() or 1)
    ratios = []
    for _ in range(3):
        solo = statistics.median(measure_perception_durations("heavy", repeats=3, workloads=0))
        contended = statistics.median(
            measure_perception_durations("heavy", repeats=3, workloads=workers)
        )
        ratio = contended / solo if solo else 0.0
        ratios.append(ratio)
        if ratio > 1.15:
            return
    raise AssertionError(f"background load did not slow perception; ratios={ratios} workers={workers}")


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
