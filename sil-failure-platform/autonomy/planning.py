"""TTC + stopping-distance AEB planner.

The same function runs in the local naive loop and in the cloud SIL loop.
It has no knowledge of message age. If the ObjectState it is given is stale,
the brake decision is late, and that is the failure this platform isolates.

Tuned against the kinematic scenario (ego/lead 16.67 m/s, gap 32 m, lead
brakes at t=2 s with -6.5 m/s^2, command -7.5 m/s^2, one 25 ms actuation tick):

- fresh input: brake onset ~3.90 s, minimum gap ~2.8 m (PASS)
- 50 ms pipeline age: minimum gap ~1.9 m (PASS)
- >= 200 ms stale ObjectState: gap crosses 0 (FAIL, collision)
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from autonomy.interfaces import PlanningInput, PlanningOutput

# Positive magnitude. The command issued while braking is the negation.
AEB_DECEL_MPS2 = 7.5
TTC_THRESHOLD_S = 1.70
# Late backup. 0.70 * v^2/(2*7.5) trips after the TTC term on this scenario,
# so the nominal margin comes from TTC. The term is still part of the decision.
STOP_DISTANCE_FACTOR = 0.70
RELEASE_SPEED_MPS = 0.05


@dataclass
class PlannerState:
    """Latch memory. Replay walks steps in order and threads this through."""

    latched: bool = False


def time_to_collision(distance_m: float, relative_velocity_mps: float) -> float:
    """TTC = distance / (-relative_velocity) when the lead is closing."""
    if relative_velocity_mps < -1e-6 and distance_m > 0.0:
        return distance_m / (-relative_velocity_mps)
    if distance_m <= 0.0:
        return 0.0
    return math.inf


def stopping_distance_m(ego_velocity_mps: float, decel_mps2: float = AEB_DECEL_MPS2) -> float:
    if ego_velocity_mps <= 0.0:
        return 0.0
    return (ego_velocity_mps * ego_velocity_mps) / (2.0 * abs(decel_mps2))


def plan(
    planning_input: PlanningInput,
    state: PlannerState | None = None,
) -> tuple[PlanningOutput, PlannerState]:
    """Decide target acceleration. Emergency braking latches until ego is stopped."""
    memory = PlannerState() if state is None else state
    obj = planning_input.object_state
    ttc = time_to_collision(obj.distance, obj.relative_velocity)
    d_stop = stopping_distance_m(planning_input.ego_velocity)
    closing_fast = obj.relative_velocity < -1.0
    inside_stop = obj.distance < d_stop * STOP_DISTANCE_FACTOR
    threat = ttc < TTC_THRESHOLD_S or (closing_fast and inside_stop)

    latched = memory.latched or threat
    if latched and planning_input.ego_velocity < RELEASE_SPEED_MPS:
        latched = False

    if latched:
        output = PlanningOutput(
            target_acceleration=-AEB_DECEL_MPS2,
            emergency_braking=True,
        )
    else:
        output = PlanningOutput(target_acceleration=0.0, emergency_braking=False)
    return output, PlannerState(latched=latched)
