"""The software under test: tracker, planner, controller. Identical locally and in SIL.

The planner and controller are the platform's own (`autonomy/`). The tracker
turns positions into tracks with a speed, because neither a lidar nor an object
list in this interface reports speed. A new object has to be seen three times
before the planner may act on it, and its speed is learned from its movement.
"""

from __future__ import annotations

from dataclasses import dataclass

from autonomy.control import LongitudinalPID
from autonomy.interfaces import ObjectState, PlanningInput
from autonomy.planning import PlannerState, plan

CONFIRM_HITS = 3
GATE_M = 3.0
IN_PATH_M = 1.8
DROP_AFTER_S = 1.0


@dataclass(frozen=True)
class Detection:
    """Free space to the object and its offset from the ego lane centre, measured at `stamp`."""

    stamp: float
    gap_m: float
    lateral_m: float


@dataclass
class Track:
    stamp: float
    gap_m: float
    lateral_m: float
    rate_mps: float = 0.0
    hits: int = 1

    def predicted(self, t: float) -> float:
        return self.gap_m + self.rate_mps * (t - self.stamp)


class Tracker:
    def __init__(self) -> None:
        self.tracks: list[Track] = []

    def update(self, detections: list[Detection]) -> None:
        free = list(self.tracks)
        for det in sorted(detections, key=lambda d: d.gap_m):
            match = min(free, key=lambda k: abs(k.predicted(det.stamp) - det.gap_m) + abs(k.lateral_m - det.lateral_m), default=None)
            if match is None or abs(match.predicted(det.stamp) - det.gap_m) > GATE_M or abs(match.lateral_m - det.lateral_m) > 1.5:
                self.tracks.append(Track(det.stamp, det.gap_m, det.lateral_m))
                continue
            free.remove(match)
            dt = det.stamp - match.stamp
            if dt <= 0:
                continue
            measured = (det.gap_m - match.gap_m) / dt
            # First speed comes from the first movement; after that, smooth over about 0.3 s.
            weight = 1.0 if match.hits == 1 else min(1.0, dt / 0.3)
            match.rate_mps += weight * (measured - match.rate_mps)
            match.stamp, match.gap_m, match.lateral_m = det.stamp, det.gap_m, det.lateral_m
            match.hits += 1
        if detections:
            now = max(d.stamp for d in detections)
            self.tracks = [k for k in self.tracks if now - k.stamp <= DROP_AFTER_S]


class Stack:
    def __init__(self, dt_s: float) -> None:
        self.dt = dt_s
        self.tracker = Tracker()
        self.planner = PlannerState()
        self.pid = LongitudinalPID()
        self.command = 0.0
        self.braking = False

    def step(self, t: float, ego_speed: float, detections: list[Detection] | None) -> float:
        """Acceleration request for this tick. `detections` is None when no new sensor frame arrived."""
        if detections is not None:
            self.tracker.update(detections)
        target = 0.0
        in_path = [k for k in self.tracker.tracks if k.hits >= CONFIRM_HITS and abs(k.lateral_m) < IN_PATH_M] or [None]
        for track in in_path:
            obj = ObjectState(t, 0, 200.0, 0.0) if track is None else ObjectState(track.stamp, track.hits, track.predicted(t), track.rate_mps)
            out, state = plan(PlanningInput(timestamp=t, ego_velocity=ego_speed, object_state=obj), self.planner)
            target = min(target, out.target_acceleration)
            if state.latched:
                self.planner = state
        if ego_speed < 0.05:
            self.planner = PlannerState()
        self.braking = target < 0.0
        self.command = self.pid.step(target, self.command, self.dt).acceleration
        return self.command
