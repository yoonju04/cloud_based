"""Shared pieces of the two cross-simulator scenarios (curve_evasive, sensor_race).

Everything here is plain Python (no numpy), so the same file runs on the server, on the
CARLA test PC and inside the local esmini package on a developer's PC.

Road frame (Frenet): s along the reference lane centre, e_y metres to the LEFT of it,
e_psi heading relative to the lane (rad, left positive), curvature kappa (1/m, left turn positive).
"""

from __future__ import annotations

import bisect
import json
import math
import types
from dataclasses import dataclass, field

DT_S = 0.05  # fixed step, CARLA synchronous mode uses the same
G = 9.81


# ---------------------------------------------------------------- road

class Road:
    """A lane centre line as curvature samples every ds metres (from CARLA waypoints or a straight line)."""

    def __init__(self, kappa: list[float], ds: float = 1.0, lane_width: float = 3.5, lanes_left: int = 1, lanes_right: int = 1) -> None:
        self.kappa, self.ds, self.lane_width = list(kappa), ds, lane_width
        self.lanes_left, self.lanes_right = lanes_left, lanes_right
        self.length = ds * (len(self.kappa) - 1)
        # reference line in a local x/y frame (right-handed, x forward at s=0), for esmini and drawing
        self.xy = [(0.0, 0.0, 0.0)]
        for k in self.kappa[:-1]:
            x, y, h = self.xy[-1]
            h2 = h + k * ds
            hm = 0.5 * (h + h2)
            self.xy.append((x + ds * math.cos(hm), y + ds * math.sin(hm), h2))

    def k(self, s: float) -> float:
        i = min(max(int(s / self.ds), 0), len(self.kappa) - 1)
        return self.kappa[i]

    def max_k(self, s0: float, s1: float) -> float:
        i0, i1 = max(int(s0 / self.ds), 0), min(int(s1 / self.ds) + 1, len(self.kappa))
        return max((abs(k) for k in self.kappa[i0:i1]), default=0.0)

    def pose(self, s: float, e_y: float) -> tuple[float, float, float]:
        i = min(max(int(s / self.ds), 0), len(self.xy) - 2)
        x0, y0, h0 = self.xy[i]
        u = s - i * self.ds
        h = h0 + self.kappa[i] * u
        x, y = x0 + u * math.cos(0.5 * (h0 + h)), y0 + u * math.sin(0.5 * (h0 + h))
        return x - e_y * math.sin(h), y + e_y * math.cos(h), h

    def edge(self) -> tuple[float, float]:
        """Right and left edge of the drivable lanes, as e_y."""
        w = self.lane_width
        return -(self.lanes_right + 0.5) * w, (self.lanes_left + 0.5) * w

    def to_dict(self) -> dict:
        return {"kappa": [round(k, 6) for k in self.kappa], "ds": self.ds, "lane_width": self.lane_width,
                "lanes_left": self.lanes_left, "lanes_right": self.lanes_right}

    @classmethod
    def from_dict(cls, d: dict) -> "Road":
        return cls(d["kappa"], d.get("ds", 1.0), d.get("lane_width", 3.5), d.get("lanes_left", 1), d.get("lanes_right", 1))


# ---------------------------------------------------------------- cars and contact

@dataclass
class Box:
    s: float
    e_y: float
    length: float = 4.9
    width: float = 2.1
    e_psi: float = 0.0


def clearance(a: Box, b: Box) -> float:
    """Free distance between two boxes in the road frame (separating axes; 0 or less is contact)."""
    ca, sa = abs(math.cos(a.e_psi)), abs(math.sin(a.e_psi))
    half_long_a = 0.5 * (a.length * ca + a.width * sa)
    half_lat_a = 0.5 * (a.length * sa + a.width * ca)
    ds = abs(b.s - a.s) - half_long_a - b.length / 2
    dl = abs(b.e_y - a.e_y) - half_lat_a - b.width / 2
    return max(ds, dl)


# ---------------------------------------------------------------- the developer's code

def load_controller(source: str, name: str = "dev_controller"):
    """The uploaded file as a fresh module; it must define class Controller with step(obs) -> dict."""
    module = types.ModuleType(name)
    module.__dict__["__file__"] = f"<{name}>"
    exec(compile(source, f"<{name}>", "exec"), module.__dict__)
    if not hasattr(module, "Controller"):
        raise ValueError("업로드한 코드에 class Controller가 없어요")
    return module, module.Controller()


def constants(source: str) -> dict[str, float]:
    import ast

    out = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id.isupper():
            try:
                value = ast.literal_eval(node.value)
            except Exception:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[node.targets[0].id] = value
    return out


# ---------------------------------------------------------------- vehicle models (local side)

@dataclass
class Vehicle:
    """Parameters of the ego. Defaults: the CARLA vehicle.lincoln.mkz_2017 as CARLA reports it (overwritten by a fit)."""
    mass: float = 1845.0
    iz: float = 3200.0
    a: float = 1.40  # CG to front axle [m]
    b: float = 1.45  # CG to rear axle [m]
    length: float = 4.9
    width: float = 2.1
    c_front: float = 90000.0  # cornering stiffness per axle [N/rad]
    c_rear: float = 110000.0
    mu: float = 0.8
    steer_gain: float = 1.0  # achieved wheel angle / commanded
    max_steer_rad: float = math.radians(70.0)
    brake_dead_s: float = 0.0
    brake_tau_s: float = 0.0
    max_decel: float = 99.0
    source: dict = field(default_factory=dict)

    @property
    def wheelbase(self) -> float:
        return self.a + self.b

    def to_dict(self) -> dict:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in self.__dict__.items()}

    @classmethod
    def from_dict(cls, d: dict) -> "Vehicle":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class Longitudinal:
    """Requested acceleration -> achieved. Ideal (local) or dead time + first-order lag + limit (fitted to CARLA)."""

    def __init__(self, v: Vehicle | None, dt: float) -> None:
        self.v, self.dt = v, dt
        self.queue = [0.0] * (round(v.brake_dead_s / dt) if v else 0)
        self.value = 0.0

    def step(self, request: float) -> float:
        if self.v is None:
            return request
        self.queue.append(request)
        due = self.queue.pop(0)
        tau = self.v.brake_tau_s
        self.value += (due - self.value) * (1.0 if tau <= 0 else min(1.0, self.dt / tau))
        return max(-self.v.max_decel, self.value)


class KinematicEgo:
    """Kinematic bicycle in the road frame: the car turns exactly as the wheels point, at any speed (the usual local assumption)."""
    name = "kinematic bicycle (no tyre model)"

    def __init__(self, road: Road, s: float, e_y: float, speed: float, v: Vehicle | None = None, longitudinal: Vehicle | None = None,
                 dt: float = DT_S) -> None:
        self.road, self.s, self.e_y, self.e_psi, self.vx, self.vy, self.r = road, s, e_y, 0.0, speed, 0.0, 0.0
        self.v = v or Vehicle()
        self.lon = Longitudinal(longitudinal, dt)
        self.dt, self.delta = dt, 0.0

    def step(self, steer_rad: float, accel: float) -> None:
        self.delta = max(-self.v.max_steer_rad, min(self.v.max_steer_rad, steer_rad))
        a = self.lon.step(accel)
        n = 5
        h = self.dt / n
        for _ in range(n):
            self.r = self.vx * math.tan(self.delta) / self.v.wheelbase
            k = self.road.k(self.s)
            sdot = self.vx * math.cos(self.e_psi) / max(0.1, 1 - k * self.e_y)
            self.s += sdot * h
            self.e_y += self.vx * math.sin(self.e_psi) * h
            self.e_psi += (self.r - k * sdot) * h
            self.vx = max(0.0, self.vx + a * h)

    @property
    def speed(self) -> float:
        return math.hypot(self.vx, self.vy)


class DynamicEgo(KinematicEgo):
    """Dynamic bicycle: lateral tyre forces from slip angles, saturating at mu*Fz (tanh brush curve), friction circle with braking."""
    name = "dynamic bicycle (tyre slip, grip limit)"

    def step(self, steer_rad: float, accel: float) -> None:
        v = self.v
        self.delta = max(-v.max_steer_rad, min(v.max_steer_rad, steer_rad * v.steer_gain))
        a_req = self.lon.step(accel)
        L = v.wheelbase
        fzf, fzr = v.mass * G * v.b / L, v.mass * G * v.a / L
        n = 10
        h = self.dt / n
        for _ in range(n):
            vx = max(self.vx, 0.5)
            fx = v.mass * max(a_req, -v.mu * G)
            share_f, share_r = 0.6, 0.4  # brake balance
            capf = math.sqrt(max(1.0, (v.mu * fzf) ** 2 - (share_f * fx) ** 2)) if fx < 0 else v.mu * fzf
            capr = math.sqrt(max(1.0, (v.mu * fzr) ** 2 - (share_r * fx) ** 2)) if fx < 0 else v.mu * fzr
            af = self.delta - math.atan2(self.vy + v.a * self.r, vx)
            ar = -math.atan2(self.vy - v.b * self.r, vx)
            fyf = capf * math.tanh(v.c_front * af / capf)
            fyr = capr * math.tanh(v.c_rear * ar / capr)
            ax = fx / v.mass - fyf * math.sin(self.delta) / v.mass + self.vy * self.r
            ay = (fyf * math.cos(self.delta) + fyr) / v.mass - self.vx * self.r
            rdot = (v.a * fyf * math.cos(self.delta) - v.b * fyr) / v.iz
            k = self.road.k(self.s)
            sdot = (self.vx * math.cos(self.e_psi) - self.vy * math.sin(self.e_psi)) / max(0.1, 1 - k * self.e_y)
            self.s += sdot * h
            self.e_y += (self.vx * math.sin(self.e_psi) + self.vy * math.cos(self.e_psi)) * h
            self.e_psi += (self.r - k * sdot) * h
            self.vx = max(0.0, self.vx + ax * h)
            self.vy += ay * h
            self.r += rdot * h
            if self.vx < 0.3:
                self.vy, self.r = 0.0, 0.0


def to_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
