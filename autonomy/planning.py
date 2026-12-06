"""Planning: TTC and braking decision.

The algorithm is correct for the data it is given. It trusts the object
state it is handed; it does not know how old that state is. On a laptop the
state is always the newest one, so the cut-in passes. When the runtime hands
it an old state under load, the same code brakes too late.

`staleness_guard=True` is a candidate fix the verification step tries: when
the object state is older than STALE_S and the object is close, Planning no
longer trusts it to be safe and brakes moderately until fresh data arrives.
"""

from __future__ import annotations

from autonomy.interfaces import PlanningInput, PlanningOutput

CRUISE_MPS = 60.0 / 3.6
TTC_EMERGENCY_S = 3.0
TTC_WARN_S = 4.5
REQUIRED_EMERGENCY = 2.0
MAX_BRAKE = 9.0
MARGIN_M = 2.0
STALE_S = 0.15
STALE_BRAKE = -4.0


def plan(inp: PlanningInput, *, staleness_guard: bool = False) -> PlanningOutput:
    cruise = max(-2.0, min(1.5, 0.5 * (CRUISE_MPS - inp.ego_velocity)))
    obj = inp.object_state
    if obj is None:
        return PlanningOutput(cruise, False)
    distance, rel_v = obj.distance, obj.relative_velocity
    stale = staleness_guard and inp.timestamp - obj.timestamp > STALE_S and distance < 25.0
    closing = -rel_v
    if stale and closing <= 0.05:
        return PlanningOutput(STALE_BRAKE, False)
    if closing <= 0.05:
        return PlanningOutput(min(cruise, 0.0) if distance < 10.0 else cruise, False)
    ttc = distance / closing
    required = closing * closing / (2.0 * max(distance - MARGIN_M, 0.1))
    if ttc < TTC_EMERGENCY_S or required > REQUIRED_EMERGENCY or stale:
        return PlanningOutput(-min(MAX_BRAKE, max(6.0, 1.6 * required)), True)
    if ttc < TTC_WARN_S:
        return PlanningOutput(-max(2.0, 1.2 * required), False)
    return PlanningOutput(min(cruise, 0.0), False)
