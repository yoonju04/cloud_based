"""Worlds the stack can drive in. All of them report car centres along the same road.

`PythonWorld` is a straight-road calculation for tests. `EsminiWorld` runs the
OpenSCENARIO file: esmini moves the other cars, this class moves the ego.
`world_carla.CarlaWorld` does it with CARLA's cars, tyres and lidar.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

from fidelity.realism import Realism
from fidelity.scenarios import CAR_LENGTH_M, CAR_WIDTH_M, Scenario


@dataclass
class Car:
    s: float  # centre, along the road
    lateral: float  # centre, from the ego lane centre, left positive
    speed: float
    x: float = 0.0  # centre in world coordinates, for line of sight
    y: float = 0.0
    heading: float = 0.0
    length: float = CAR_LENGTH_M
    width: float = CAR_WIDTH_M


def gap(ego: Car, other: Car) -> float:
    return other.s - ego.s - (ego.length + other.length) / 2


def overlaps(ego: Car, other: Car) -> bool:
    return abs(other.lateral - ego.lateral) < (ego.width + other.width) / 2 and gap(ego, other) <= 0 and other.s + other.length > ego.s


def _corners(car: Car) -> list[tuple[float, float]]:
    c, s = math.cos(car.heading), math.sin(car.heading)
    out = []
    for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1)):
        dx, dy = a * car.length / 2, b * car.width / 2
        out.append((car.x + dx * c - dy * s, car.y + dx * s + dy * c))
    return out


def _crosses(p, q, a, b) -> bool:
    def side(o, u, v):
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])

    return side(p, q, a) * side(p, q, b) < 0 and side(a, b, p) * side(a, b, q) < 0


def in_sight(ego: Car, target: Car, others: list[Car]) -> bool:
    """Can a sensor in the ego's grille see at least a quarter of the target's rear?"""
    eye = (ego.x + (ego.length / 2 + 0.05) * math.cos(ego.heading), ego.y + (ego.length / 2 + 0.05) * math.sin(ego.heading))
    (rx, ry), (lx, ly) = _corners(target)[2], _corners(target)[3]
    clear = 0
    for k in range(8):
        u = (k + 0.5) / 8
        end = (rx + u * (lx - rx), ry + u * (ly - ry))
        blocked = any(
            _crosses(eye, end, box[i], box[(i + 1) % 4]) for car in others if car is not target for box in [_corners(car)] for i in range(4)
        )
        clear += not blocked
    return clear >= 2


class World:
    name = "base"

    def cars(self) -> tuple[Car, dict[str, Car]]:
        raise NotImplementedError

    def step(self, accel: float) -> None:
        raise NotImplementedError

    def visible(self, realism: Realism) -> set[str]:
        ego, others = self.cars()
        if not realism.line_of_sight:
            return set(others)
        return {name for name, car in others.items() if in_sight(ego, car, list(others.values()))}

    def running(self) -> bool:
        return True

    def close(self) -> None:
        return None


class PythonWorld(World):
    name = "python (no simulator)"

    def __init__(self, scenario: Scenario, dt_s: float) -> None:
        self.sc, self.dt, self.t = scenario, dt_s, 0.0
        self.ego = Car(0.0, 0.0, scenario.ego_speed_mps)
        self.others = {o.name: Car(o.ahead_m + CAR_LENGTH_M, o.lateral_m, o.speed_mps) for o in scenario.others}

    def cars(self):
        for car in (self.ego, *self.others.values()):
            car.x, car.y = car.s, car.lateral
        return self.ego, self.others

    def step(self, accel: float) -> None:
        move(self.ego, max(0.0, self.ego.speed + accel * self.dt), self.dt)
        for spec in self.sc.others:
            car = self.others[spec.name]
            move(car, spec.speed_after(car.speed, self.t, self.dt), self.dt)
            car.lateral = spec.lateral_at(self.t + self.dt)
        self.t += self.dt


def move(car: Car, new_speed: float, dt: float) -> None:
    car.s += 0.5 * (car.speed + new_speed) * dt
    car.speed = new_speed


class EsminiWorld(World):
    """Needs ESMINI_LIB_PATH. Raises instead of falling back, so a result is never mislabelled."""

    def __init__(self, scenario: Scenario, dt_s: float, *, viewer: bool = False, xosc: Path | None = None) -> None:
        import ctypes

        from adapters.esmini_adapter import EsminiObjectState
        from fidelity.openscenario import write

        path = os.environ.get("ESMINI_LIB_PATH", "").strip()
        if not path or not Path(path).is_file():
            raise FileNotFoundError("ESMINI_LIB_PATH must point at esminiLib (bin/esminiLib.dll in the esmini release)")
        self.dt, self.viewer, self._State = dt_s, viewer, EsminiObjectState
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(Path(path).resolve().parent))
        lib = ctypes.CDLL(path)
        d, i = ctypes.c_double, ctypes.c_int
        for fn, args in {"SE_Init": [ctypes.c_char_p, i, i, i, i], "SE_StepDT": [d], "SE_GetIdByName": [ctypes.c_char_p],
                         "SE_GetObjectState": [i, ctypes.POINTER(EsminiObjectState)], "SE_ReportObjectRoadPos": [i, ctypes.c_uint32, i, d, d],
                         "SE_ReportObjectSpeed": [i, d], "SE_SetOption": [ctypes.c_char_p], "SE_SetLogFilePath": [ctypes.c_char_p],
                         "SE_AddPath": [ctypes.c_char_p], "SE_SetWindowPosAndSize": [i, i, i, i], "SE_GetQuitFlag": [], "SE_Close": []}.items():
            getattr(lib, fn).argtypes = args
        lib.SE_SetLogFilePath(b"")
        lib.SE_SetOption(b"disable_stdout")
        lib.SE_AddPath(str(Path(path).resolve().parents[1] / "resources" / "models").encode())
        if viewer:
            lib.SE_SetWindowPosAndSize(60, 60, 1280, 720)
        self._file = xosc or write(scenario)
        if lib.SE_Init(str(self._file).encode(), 0, 1 if viewer else 0, 0, 0) != 0:
            raise RuntimeError(f"esmini could not open {self._file}")
        self.lib, self._ctypes = lib, ctypes
        self.ids = {n: lib.SE_GetIdByName(n.encode()) for n in ("Ego", *(o.name for o in scenario.others))}
        ego = self._raw("Ego")
        self._road, self._lane, self._ego_t = int(ego.roadId), int(ego.laneId), float(ego.t)
        self._ego_s, self._speed = float(ego.s), scenario.ego_speed_mps
        self.name = "esmini"

    def _raw(self, name: str):
        state = self._State()
        if self.lib.SE_GetObjectState(self.ids[name], self._ctypes.byref(state)) != 0:
            raise RuntimeError(f"esmini has no object {name}")
        return state

    def _car(self, name: str) -> Car:
        o = self._raw(name)
        return Car(o.s + o.centerOffsetX, o.t - self._ego_t, max(0.0, o.speed), o.x + o.centerOffsetX * math.cos(o.h),
                   o.y + o.centerOffsetX * math.sin(o.h), o.h, o.length, o.width)

    def cars(self):
        ego = self._car("Ego")
        ego.speed = self._speed
        return ego, {name: self._car(name) for name in self.ids if name != "Ego"}

    def step(self, accel: float) -> None:
        speed = max(0.0, self._speed + accel * self.dt)
        self._ego_s += 0.5 * (self._speed + speed) * self.dt
        self._speed = speed
        self.lib.SE_ReportObjectRoadPos(self.ids["Ego"], self._road, self._lane, 0.0, self._ego_s)
        self.lib.SE_ReportObjectSpeed(self.ids["Ego"], speed)
        self.lib.SE_StepDT(self.dt)

    def running(self) -> bool:
        return not (self.viewer and self.lib.SE_GetQuitFlag())

    def close(self) -> None:
        self.lib.SE_Close()
