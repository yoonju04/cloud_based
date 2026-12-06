"""Interfaces shared by the autonomy stack on every simulator.

Perception, Planning and Control only talk through these types, so the same
commit runs unchanged on esmini (developer laptop), CARLA (cloud SIL) and
the replay adapter. The three planning types are the ones in the 12-05 cloud
experiment note.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorldTruth:
    """What a simulator adapter exposes each tick (ground truth, not perception)."""

    t: float
    ego_s: float
    ego_v: float
    ego_a: float
    lead_s: float
    lead_v: float
    lead_in_lane: bool
    vehicle_length: float = 4.5


@dataclass(frozen=True)
class ObjectState:
    timestamp: float
    sequence_id: int
    distance: float  # bumper to bumper [m]
    relative_velocity: float  # lead minus ego [m/s]; negative = closing


@dataclass(frozen=True)
class PlanningInput:
    timestamp: float
    ego_velocity: float
    object_state: ObjectState | None


@dataclass(frozen=True)
class PlanningOutput:
    target_acceleration: float
    emergency_braking: bool


@dataclass(frozen=True)
class ControlOutput:
    throttle: float
    brake: float
