"""Control: target and measured acceleration in, throttle and brake out (PID)."""

from __future__ import annotations

from dataclasses import dataclass

from autonomy.interfaces import ControlOutput

MAX_DRIVE = 3.0  # [m/s^2] at full throttle
MAX_BRAKE = 9.0  # [m/s^2] at full brake


@dataclass
class AccelPID:
    kp: float = 0.08
    ki: float = 0.02
    integral: float = 0.0

    def __call__(self, target: float, measured: float, dt: float) -> ControlOutput:
        error = target - measured
        self.integral = max(-2.0, min(2.0, self.integral + error * dt))
        # feed-forward plus a small PID trim keeps the response close to the command
        u = target / (MAX_DRIVE if target >= 0 else MAX_BRAKE) + self.kp * error + self.ki * self.integral
        if u >= 0:
            return ControlOutput(throttle=min(1.0, u), brake=0.0)
        return ControlOutput(throttle=0.0, brake=min(1.0, -u))


def plant_acceleration(cmd: ControlOutput) -> float:
    return cmd.throttle * MAX_DRIVE - cmd.brake * MAX_BRAKE
