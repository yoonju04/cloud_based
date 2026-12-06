"""Independent simulation clock and the process-wide monotonic wall clock."""

from __future__ import annotations

import time

from adapters.kinematics import DT_MS, DT_S


class MonotonicWallClock:
    """High-resolution clock shared by the scheduler and the perception process.

    `time.perf_counter` is QueryPerformanceCounter on Windows and
    CLOCK_MONOTONIC on Linux, both process-wide. `time.monotonic` on Windows
    follows GetTickCount64 and only steps by 15.625 ms, which quantizes the
    latency trace on the CARLA PC.
    """

    def now(self) -> float:
        return time.perf_counter()


class SimClock:
    """Discrete world clock. One tick is 25 ms of simulation time (40 Hz)."""

    def __init__(self, dt_ms: int = DT_MS) -> None:
        self.dt_ms = dt_ms
        self.tick_index = 0

    @property
    def sim_ms(self) -> int:
        return self.tick_index * self.dt_ms

    @property
    def sim_time_s(self) -> float:
        return self.sim_ms / 1000.0

    @property
    def dt_s(self) -> float:
        return self.dt_ms / 1000.0

    def advance(self) -> int:
        self.tick_index += 1
        return self.sim_ms


def ms_to_s(sim_ms: int) -> float:
    return sim_ms / 1000.0


assert abs(DT_S - DT_MS / 1000.0) < 1e-12
