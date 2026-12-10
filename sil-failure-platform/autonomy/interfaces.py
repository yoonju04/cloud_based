"""Data contracts shared by perception, planning, and control."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class ObjectState:
    timestamp: float  # simulation time when this observation was generated
    sequence_id: int  # maps to message ids P100, P101, ...
    distance: float  # ego-lead gap (m)
    relative_velocity: float  # v_lead - v_ego (m/s)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict) -> "ObjectState":
        return cls(
            timestamp=float(payload["timestamp"]),
            sequence_id=int(payload["sequence_id"]),
            distance=float(payload["distance"]),
            relative_velocity=float(payload["relative_velocity"]),
        )


@dataclass
class PlanningInput:
    timestamp: float
    ego_velocity: float
    object_state: ObjectState

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "ego_velocity": self.ego_velocity,
            "object_state": self.object_state.to_dict(),
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "PlanningInput":
        return cls(
            timestamp=float(payload["timestamp"]),
            ego_velocity=float(payload["ego_velocity"]),
            object_state=ObjectState.from_dict(payload["object_state"]),
        )


@dataclass
class PlanningOutput:
    target_acceleration: float
    emergency_braking: bool

    def to_dict(self) -> dict:
        return {
            "target_acceleration": self.target_acceleration,
            "emergency_braking": self.emergency_braking,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "PlanningOutput":
        return cls(
            target_acceleration=float(payload["target_acceleration"]),
            emergency_braking=bool(payload["emergency_braking"]),
        )
