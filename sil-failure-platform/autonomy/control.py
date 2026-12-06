"""Longitudinal PID that tracks a planning acceleration with throttle and brake.

Feedforward copies the planning target. The P/I/D terms trim the error against
the acceleration applied on the previous tick. Gains are high enough that an
emergency target of -7.5 m/s^2 is commanded on the same tick it is requested;
the plant applies that command on the following 25 ms tick.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ControlCommand:
    throttle: float
    brake: float
    acceleration: float

    def to_dict(self) -> dict:
        return {
            "throttle": self.throttle,
            "brake": self.brake,
            "acceleration": self.acceleration,
        }


class LongitudinalPID:
    def __init__(
        self,
        kp: float = 0.05,
        ki: float = 0.20,
        kd: float = 0.0,
        accel_min: float = -7.5,
        accel_max: float = 3.0,
    ) -> None:
        self.kp = kp
        self.ki = ki
        self.kd = kd
        self.accel_min = accel_min
        self.accel_max = accel_max
        self.integral = 0.0
        self.prev_error = 0.0

    def reset(self) -> None:
        self.integral = 0.0
        self.prev_error = 0.0

    def step(self, target_acceleration: float, measured_acceleration: float, dt_s: float) -> ControlCommand:
        error = target_acceleration - measured_acceleration
        self.integral = _clamp(self.integral + error * dt_s, -1.0, 1.0)
        derivative = (error - self.prev_error) / dt_s if dt_s > 0.0 else 0.0
        self.prev_error = error
        command = target_acceleration + self.kp * error + self.ki * self.integral + self.kd * derivative
        command = _clamp(command, self.accel_min, self.accel_max)
        if command >= 0.0:
            throttle = command / self.accel_max if self.accel_max else 0.0
            brake = 0.0
        else:
            throttle = 0.0
            brake = (-command) / abs(self.accel_min) if self.accel_min else 0.0
        return ControlCommand(throttle=throttle, brake=brake, acceleration=command)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
