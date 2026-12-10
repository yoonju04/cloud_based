"""Simulator adapter interface. World ticks stay on the calling thread."""

from __future__ import annotations

from abc import ABC, abstractmethod

from adapters.kinematics import KinematicState


class SimulatorAdapter(ABC):
    """One `step` advances the world by `dt_s`. It must not wait for perception."""

    name: str = "base"

    @abstractmethod
    def reset(self, initial: KinematicState) -> KinematicState:
        raise NotImplementedError

    @abstractmethod
    def step(self, ego_accel: float, dt_s: float) -> KinematicState:
        raise NotImplementedError

    def close(self) -> None:
        return None
