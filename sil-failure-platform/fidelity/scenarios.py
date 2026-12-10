"""What the other cars do. One definition drives esmini, CARLA and the Python fallback.

Distances are along the road. `ahead_m` is bumper to bumper from the ego front.
`lateral_m` is the offset of a car's centre from the ego lane centre, left positive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

CAR_LENGTH_M = 4.5
CAR_WIDTH_M = 1.8
LANE_WIDTH_M = 3.5
DT_S = 0.025


@dataclass(frozen=True)
class OtherCar:
    name: str
    ahead_m: float
    speed_mps: float
    lateral_m: float = 0.0
    lane_change: tuple[float, float, float] | None = None  # start [s], duration [s], new lateral [m]
    brake: tuple[float, float] | None = None  # start [s], deceleration [m/s^2]

    def lateral_at(self, t: float) -> float:
        if self.lane_change is None:
            return self.lateral_m
        start, duration, to = self.lane_change
        u = min(1.0, max(0.0, (t - start) / duration))
        return self.lateral_m + (to - self.lateral_m) * 0.5 * (1.0 - math.cos(math.pi * u))

    def speed_after(self, speed: float, t: float, dt: float) -> float:
        if self.brake is None or t < self.brake[0] - 1e-9:
            return speed
        return max(0.0, speed - self.brake[1] * dt)


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    ego_speed_mps: float
    others: tuple[OtherCar, ...]
    event_s: float  # before this nothing calls for braking
    duration_s: float = 10.0
    sweep: str = ""  # what `with_sweep` varies
    sweep_values: tuple[float, ...] = field(default_factory=tuple)


KMH = 1 / 3.6


def cut_in(gap_m: float = 14.0) -> Scenario:
    """A: a slower car in the left lane moves in front of the ego and brakes hard."""
    return Scenario(
        key="cut_in",
        title="끼어든 차가 급제동",
        ego_speed_mps=60 * KMH,
        others=(OtherCar("Other", gap_m, 50 * KMH, LANE_WIDTH_M, lane_change=(2.0, 1.5, 0.0), brake=(3.0, 6.5)),),
        event_s=2.0,
        sweep="끼어들기 전 차간거리 [m]",
        sweep_values=(8.0, 10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 24.0),
    )


def hidden_stopped_car(reveal_ttc_s: float = 1.0) -> Scenario:
    """B: the car ahead swerves out of the lane and a stopped car was standing in front of it.

    The ego follows 0.8 s behind. `reveal_ttc_s` is the lead car's time to the stopped
    car when its 1.5 s swerve begins. Below 0.8 s the lead itself would hit it, so the
    sweep starts there.
    """
    speed = 60 * KMH
    start_s = 2.0
    headway = 0.8 * speed
    lead_to_stopped = speed * (start_s + reveal_ttc_s)
    return Scenario(
        key="hidden_stopped_car",
        title="앞차에 가려진 정지 차량",
        ego_speed_mps=speed,
        others=(
            OtherCar("Lead", headway, speed, 0.0, lane_change=(start_s, 1.5, LANE_WIDTH_M)),
            OtherCar("Stopped", headway + CAR_LENGTH_M + lead_to_stopped, 0.0),
        ),
        event_s=start_s,
        sweep="앞차가 비키기 시작할 때 정지 차량까지 남은 시간 [s]",
        sweep_values=(0.8, 0.9, 1.0, 1.1, 1.2, 1.4, 1.6, 2.0),
    )


BUILDERS = {"cut_in": cut_in, "hidden_stopped_car": hidden_stopped_car}


def build(key: str, value: float | None = None) -> Scenario:
    return BUILDERS[key]() if value is None else BUILDERS[key](value)

