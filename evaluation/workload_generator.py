"""Execution timing for each module run: a quiet laptop, or a loaded cloud node.

`local` is the developer's esmini: modules finish well inside their period
and Planning always reads the newest object state.

`cloud_contention` stands in for the AWS CARLA node until the CARLA adapter
records real timing: logging and other modules compete for the CPU. During a
burst Perception slows down, Planning misses its deadline, and the thread
that refreshes Planning's input cache is starved, so Planning keeps reading
the object state it cached when the burst began even though newer ones have
arrived. The world clock does not wait for any of it.

`cloud_overload` is the other kind of cloud failure: the node is so starved
(a cloud-only log uploader, a noisy neighbour) that Perception results arrive
far later than any vehicle ECU would deliver them. Planning reads the newest
message it has; there is no software fault, the environment is unrealistic.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

PERIOD_S = 0.05
PLANNING_OFFSET_S = 0.02


@dataclass(frozen=True)
class PerceptionTiming:
    start: float
    end: float
    receive: float


@dataclass(frozen=True)
class PlanningTiming:
    start: float
    end: float
    snapshot_time: float | None = None  # read the bus as of this time (None = at start)
    consumed_sequence: int | None = None  # replay: consume exactly this message
    skip_latest: int | None = None  # replay with changed timing: consume (newest - skip_latest)


class LocalWorkload:
    name = "local"

    def __init__(self, seed: int = 4821) -> None:
        self.rng = random.Random(seed)

    def perception(self, k: int, scheduled: float) -> PerceptionTiming:
        end = scheduled + (8.0 + self.rng.uniform(-1.0, 1.0)) / 1000
        return PerceptionTiming(scheduled, end, end + 0.001)

    def planning(self, k: int, scheduled: float) -> PlanningTiming:
        start = scheduled + self.rng.uniform(0.0, 1.0) / 1000
        return PlanningTiming(start, start + 0.003)


class CloudContentionWorkload:
    name = "cloud_contention"

    def __init__(self, seed: int = 4821, burst: tuple[float, float] = (9.55, 10.95)) -> None:
        self.rng = random.Random(seed)
        self.burst = burst

    def _in_burst(self, t: float) -> bool:
        return self.burst[0] <= t < self.burst[1]

    def perception(self, k: int, scheduled: float) -> PerceptionTiming:
        if self._in_burst(scheduled):
            start = scheduled + self.rng.uniform(5, 20) / 1000
            end = start + self.rng.uniform(30, 60) / 1000
            return PerceptionTiming(start, end, end + self.rng.uniform(5, 20) / 1000)
        end = scheduled + (12.0 + self.rng.uniform(-4.0, 4.0)) / 1000
        return PerceptionTiming(scheduled, end, end + self.rng.uniform(1, 3) / 1000)

    def planning(self, k: int, scheduled: float) -> PlanningTiming:
        if self._in_burst(scheduled):
            start = scheduled + self.rng.uniform(10, 45) / 1000
            # input cache refresh is starved: Planning reads what it cached at burst start
            return PlanningTiming(start, start + self.rng.uniform(15, 30) / 1000, snapshot_time=self.burst[0])
        start = scheduled + self.rng.uniform(0, 3) / 1000
        return PlanningTiming(start, start + 0.004)


class CloudOverloadWorkload:
    name = "cloud_overload"

    def __init__(self, seed: int = 4821, burst: tuple[float, float] = (9.4, 11.2), latency_ms: tuple[float, float] = (600, 900)) -> None:
        self.rng = random.Random(seed)
        self.burst = burst
        self.latency_ms = latency_ms

    def perception(self, k: int, scheduled: float) -> PerceptionTiming:
        if self.burst[0] <= scheduled < self.burst[1]:
            end = scheduled + self.rng.uniform(*self.latency_ms) / 1000
            return PerceptionTiming(scheduled, end, end + 0.005)
        end = scheduled + (12.0 + self.rng.uniform(-4.0, 4.0)) / 1000
        return PerceptionTiming(scheduled, end, end + self.rng.uniform(1, 3) / 1000)

    def planning(self, k: int, scheduled: float) -> PlanningTiming:
        start = scheduled + self.rng.uniform(0, 3) / 1000
        return PlanningTiming(start, start + 0.004)


WORKLOADS = {"local": LocalWorkload, "cloud_contention": CloudContentionWorkload, "cloud_overload": CloudOverloadWorkload}
