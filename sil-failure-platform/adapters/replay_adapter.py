"""Closed-loop replay: inject a capsule timeline into the local plant.

At each planning step the adapter returns the live world state sampled at the
`source_simulation_time_ms` the original run actually consumed. The plant
keeps integrating on the local clock. Only the consume schedule is foreign.
"""

from __future__ import annotations

from adapters.kinematics import DT_MS, KinematicState


class TimelineReplay:
    def __init__(self, steps: list[dict]) -> None:
        self.by_ms: dict[int, dict] = {}
        for step in steps:
            key = int(step["simulation_time_ms"])
            self.by_ms[key] = step

    def source_ms(self, sim_ms: int) -> int | None:
        step = self.by_ms.get(int(sim_ms))
        if step is None:
            return None
        return int(step["source_simulation_time_ms"])

    @staticmethod
    def lookup(history: dict[int, KinematicState], source_ms: int) -> KinematicState:
        if source_ms in history:
            return history[source_ms]
        snapped = source_ms - (source_ms % DT_MS)
        if snapped in history:
            return history[snapped]
        earlier = [stamp for stamp in history if stamp <= source_ms]
        if not earlier:
            return history[min(history)]
        return history[max(earlier)]
