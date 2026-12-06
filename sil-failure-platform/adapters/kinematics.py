"""1D longitudinal plant shared by the built-in backend and esmini fallback."""

from __future__ import annotations

from dataclasses import dataclass


DT_S = 0.025
DT_MS = 25


@dataclass
class KinematicState:
    sim_ms: int
    ego_x: float
    ego_v: float
    lead_x: float
    lead_v: float

    @property
    def sim_time_s(self) -> float:
        return self.sim_ms / 1000.0

    @property
    def gap_m(self) -> float:
        return self.lead_x - self.ego_x

    @property
    def relative_velocity_mps(self) -> float:
        return self.lead_v - self.ego_v

    def to_dict(self) -> dict:
        return {
            "sim_ms": self.sim_ms,
            "simulation_time": self.sim_time_s,
            "ego_x": self.ego_x,
            "ego_v": self.ego_v,
            "lead_x": self.lead_x,
            "lead_v": self.lead_v,
            "gap": self.gap_m,
            "relative_velocity": self.relative_velocity_mps,
        }


def lead_acceleration(sim_ms: int, lead_v: float, brake_time_s: float, lead_decel: float) -> float:
    if sim_ms >= int(round(brake_time_s * 1000.0)) and lead_v > 1e-9:
        return -abs(lead_decel)
    return 0.0


def step_kinematics(
    state: KinematicState,
    ego_accel: float,
    *,
    lead_brake_time_s: float,
    lead_decel_mps2: float,
    dt_s: float = DT_S,
) -> KinematicState:
    """Semi-implicit longitudinal step. Stopped vehicles do not roll backward."""
    a_lead = lead_acceleration(state.sim_ms, state.lead_v, lead_brake_time_s, lead_decel_mps2)
    a_ego = ego_accel if state.ego_v > 1e-9 else 0.0
    if state.lead_v <= 1e-9:
        a_lead = 0.0
    ego_x = state.ego_x + state.ego_v * dt_s + 0.5 * a_ego * dt_s * dt_s
    lead_x = state.lead_x + state.lead_v * dt_s + 0.5 * a_lead * dt_s * dt_s
    ego_v = max(0.0, state.ego_v + a_ego * dt_s)
    lead_v = max(0.0, state.lead_v + a_lead * dt_s)
    return KinematicState(
        sim_ms=state.sim_ms + DT_MS,
        ego_x=ego_x,
        ego_v=ego_v,
        lead_x=lead_x,
        lead_v=lead_v,
    )
