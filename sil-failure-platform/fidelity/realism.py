"""The two simulation levels. The stack never sees this file's values.

`LOCAL` is the usual developer setup: the simulator's object list as perception
(every car, exact, every tick) and a car that does what it is told at once.

`SIL` is the test team's setup. These values were fixed before the scenarios
were run and are not tuned per scenario:

* lidar at 10 Hz with line of sight. A car hidden behind another is not seen.
  10 Hz is a common spinning-lidar rate. In CARLA the simulator traces the rays.
* position noise 0.1 m (1 sigma), the lidar configuration in arXiv 2110.02739,
  described there as approximately an Ouster sensor.
* brake response: 150 ms before anything happens, the middle of the 100-200 ms
  the test team gave, then 20 m/s^3 until the requested deceleration
  (thebrakereport.com names 20 m/s^3 as the AEB baseline).
* wet asphalt 0.8 g, as measured with ABS cars in SAE 2026-01-0542.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Realism:
    name: str
    line_of_sight: bool = False
    lidar_hz: float = 40.0
    position_noise_m: float = 0.0
    brake_dead_time_s: float = 0.0
    brake_jerk_mps3: float | None = None
    friction_g: float | None = None


LOCAL = Realism("local")
SIL = Realism("sil", line_of_sight=True, lidar_hz=10.0, position_noise_m=0.1,
              brake_dead_time_s=0.150, brake_jerk_mps3=20.0, friction_g=0.8)

# One SIL ingredient at a time, on top of the ideal setup.
SINGLE = {
    "가려짐만": replace(LOCAL, name="line_of_sight", line_of_sight=True),
    "라이다 10 Hz + 노이즈만": replace(LOCAL, name="lidar", lidar_hz=10.0, position_noise_m=0.1),
    "브레이크 반응만": replace(LOCAL, name="brake", brake_dead_time_s=0.150, brake_jerk_mps3=20.0),
    "젖은 노면만": replace(LOCAL, name="wet", friction_g=0.8),
}


class BrakeActuator:
    """Requested acceleration in, acceleration the brakes and tyres can give out."""

    def __init__(self, realism: Realism, dt_s: float) -> None:
        self.r, self.dt = realism, dt_s
        self.queue = [0.0] * round(realism.brake_dead_time_s / dt_s)
        self.value = 0.0

    def request(self, accel: float) -> float:
        """After dead time and pressure build-up, before the road."""
        self.queue.append(accel)
        due = self.queue.pop(0)
        if self.r.brake_jerk_mps3 is None:
            self.value = due
        else:
            step = self.r.brake_jerk_mps3 * self.dt
            self.value += max(-step, min(step, due - self.value))
        return self.value

    def on_road(self, accel: float) -> float:
        if self.r.friction_g is None:
            return accel
        return max(accel, -self.r.friction_g * 9.81)
