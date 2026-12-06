"""The same cut-in without esmini: a 1-D stand-in for tests and CI.

The lead follows the esmini storyboard's timing (lane change over 1.5 s
ending at 9.7 s, then 6 m/s^2 to a stop). It is not esmini; results agree
with esmini to a few centimetres because the scenario is a straight lane
change, but only the esmini adapter counts as a simulator run.
"""

from __future__ import annotations

from autonomy.interfaces import WorldTruth
from sim_stack.aeb import CUT_IN_DISTANCE_M, EGO_SPEED_MPS, LEAD_DECEL, TRIGGER_S
from sim_stack.esmini_aeb import LANE_CHANGE_S, VEHICLE_LENGTH


class KinematicWorld:
    simulator = "kinematic-stand-in"

    def __init__(self, cut_in_distance_m: float = CUT_IN_DISTANCE_M):
        self.ego_s, self.ego_v, self.ego_a = 50.0, EGO_SPEED_MPS, 0.0
        self.lead_s = self.ego_s + cut_in_distance_m + VEHICLE_LENGTH
        self.lead_v = EGO_SPEED_MPS
        self.t = 0.0
        self.collided = False

    def truth(self, t: float) -> WorldTruth:
        in_lane = t >= TRIGGER_S - LANE_CHANGE_S / 2
        if in_lane and self.lead_s - self.ego_s - VEHICLE_LENGTH <= 0:
            self.collided = True
        return WorldTruth(t, self.ego_s, self.ego_v, self.ego_a, self.lead_s, self.lead_v, in_lane, VEHICLE_LENGTH)

    def apply(self, accel: float, dt: float) -> None:
        if self.t + 1e-9 >= TRIGGER_S - dt / 2:
            self.lead_v = max(0.0, self.lead_v - LEAD_DECEL * dt)
        self.lead_s += self.lead_v * dt
        if self.collided:
            self.ego_v = self.ego_a = 0.0
        else:
            v = max(0.0, self.ego_v + accel * dt)
            self.ego_a = (v - self.ego_v) / dt
            self.ego_v = v
            self.ego_s += v * dt
        self.t += dt

    def quit_requested(self) -> bool:
        return False

    def hold(self, seconds: float = 0.0) -> None:
        return None

    def close(self) -> None:
        return None
