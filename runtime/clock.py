"""Simulator clock and wall clock.

The simulator clock advances in fixed steps and does not wait for the
modules: a late Perception result lands at a later simulation time, it does
not pause the world. That is the cloud behaviour the experiment needs
(see the 12-05 note: a synchronous world.tick() would hide the delay).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

STEP_S = 0.01


@dataclass
class SimClock:
    step_s: float = STEP_S
    now: float = 0.0
    _wall0: float = field(default_factory=time.perf_counter)

    def advance(self) -> float:
        self.now = round(self.now + self.step_s, 6)
        return self.now

    def wall(self) -> float:
        return round(time.perf_counter() - self._wall0, 6)
