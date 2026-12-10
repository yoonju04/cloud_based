"""Reproduce a SIL failure on the developer's own simulator, from the run record alone.

The record says what the car did and what the sensor saw, tick by tick. This module
measures the conditions of that run from the record, puts them into esmini, and takes
them out again one at a time:

* `sight`   which cars were visible at each tick, replayed as recorded
* `sensor`  frames per second, counted; position noise, as the record states it
* `brake`   delay, pressure build-up and deceleration, read off the recorded speed

Nothing is copied from `realism.SIL` and nothing is tuned until the run fails. The same
software decides in closed loop, so a run with other conditions can end differently.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from fidelity.realism import LOCAL, BrakeActuator, Realism
from fidelity.run import Result, make_world, run
from fidelity.scenarios import DT_S, Scenario, build
from fidelity.world import World

CONDITIONS = ("sight", "sensor", "brake")
NAMES = {"sight": "가려짐", "sensor": "라이다 주기와 노이즈", "brake": "브레이크 반응"}
TOLERANCE_S = 0.1  # reproduced: the same car is hit within this time of the recorded contact
SEEDS = 10


def load(path: str | Path) -> dict:
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [k for k in ("scenario", "realism", "seed", "verdict", "ticks") if k not in record]
    if missing:
        raise ValueError(f"{path} is not a run record, missing: {', '.join(missing)}")
    if record["verdict"] != "FAIL":
        raise ValueError(f"{path} is a {record['verdict']} run. There is no failure to reproduce.")
    return record


def scene_of(record: dict) -> Scenario:
    """The scenario with the distances the cars really started at."""
    scenario, start = build(record["scenario"]), record["ticks"][0]
    return replace(scenario, others=tuple(replace(o, ahead_m=start["cars"][o.name]["gap"]) for o in scenario.others))


def car_hit(result: dict) -> str | None:
    """The car in the ego's lane closest to the bumper, one tick before contact."""
    if result["verdict"] != "FAIL":
        return None
    cars = result["ticks"][-2]["cars"]
    in_lane = [n for n in cars if abs(cars[n]["lateral"]) < 1.8] or list(cars)
    return min(in_lane, key=lambda n: abs(cars[n]["gap"]))


@dataclass(frozen=True)
class Measured:
    lidar_hz: float
    position_noise_m: float  # stated by the record, the true positions do not show it
    brake_dead_time_s: float
    brake_jerk_mps3: float | None
    braking_mps2: float
    brake_fit_error_mps: float  # largest difference between fitted and recorded speed
    hidden: dict[str, list[tuple[float, float]]]  # car -> spans it was not seen


def measure(record: dict) -> Measured:
    ticks = record["ticks"]
    frames = [t["t"] for t in ticks if t["sensor_frame"]]
    hz = 1.0 / statistics.median(b - a for a, b in zip(frames, frames[1:]))
    dead, jerk, limit, error = _measure_brake(ticks)
    return Measured(round(hz, 2), record["realism"]["position_noise_m"], dead, jerk, limit, error,
                    {name: _hidden(ticks, name) for name in ticks[0]["cars"]})


def _hidden(ticks: list[dict], name: str) -> list[tuple[float, float]]:
    spans, start = [], None
    for tick in ticks:
        if name not in tick["visible"]:
            start = tick["t"] if start is None else start
        elif start is not None:
            spans.append((start, tick["t"]))
            start = None
    return spans + ([(start, ticks[-1]["t"])] if start is not None else [])


def _measure_brake(ticks: list[dict]) -> tuple[float, float | None, float, float]:
    """Delay and build-up are read off the recorded deceleration. Only its final level is fitted.

    Fitting all three at once hides the delay: CARLA's car creeps from 6.5 to 7.4 m/s^2 over
    a second, and a short delay with a slow build-up imitates that.
    """
    ticks = ticks[:-1]  # at contact the simulator has already changed the speed
    speeds, requests = [t["ego_speed"] for t in ticks], [t["request"] for t in ticks]
    start = next((i for i, r in enumerate(requests) if r < -0.1), None)
    if start is None or len(ticks) - start < 20:
        raise ValueError("the record has less than half a second of braking, too little to measure the brakes")
    braking = [(a - b) / DT_S for a, b in zip(speeds[start:], speeds[start + 1:])]
    strongest = statistics.median(braking[-10:])
    first = next((i for i, d in enumerate(braking) if d > 0.05 * strongest), None)
    if first is None:
        raise ValueError("the stack asked for braking and the car never slowed down")
    half = next(i for i, d in enumerate(braking) if d > 0.5 * strongest)
    jerk = None if half == first else round((braking[half] - braking[first]) / ((half - first) * DT_S), 1)
    delay = first * DT_S

    def miss(limit: float) -> list[float]:
        brake = BrakeActuator(Realism("fit", brake_dead_time_s=delay, brake_jerk_mps3=jerk, friction_g=limit / 9.81), DT_S)
        speed, out = speeds[start], []
        for request, there in zip(requests[start:], speeds[start + 1:]):
            speed = max(0.0, speed + brake.on_road(brake.request(request)) * DT_S)
            out.append(abs(speed - there))
        return out

    limit = min((round(0.7 * strongest + 0.02 * k, 2) for k in range(round(0.4 * strongest / 0.02))), key=lambda v: sum(e * e for e in miss(v)))
    return round(delay, 3), jerk, limit, round(max(miss(limit)), 3)


class RecordedSight(World):
    """Another world, but the sensor sees what it saw in the record. After its end, the last view stays."""

    def __init__(self, inner: World, ticks: list[dict]) -> None:
        self.inner, self.views, self.tick, self.name = inner, [set(t["visible"]) for t in ticks], 0, inner.name

    def cars(self):
        return self.inner.cars()

    def step(self, accel: float) -> None:
        self.inner.step(accel)
        self.tick += 1

    def visible(self, realism: Realism) -> set[str]:
        return self.views[min(self.tick, len(self.views) - 1)]

    def running(self) -> bool:
        return self.inner.running()

    def close(self) -> None:
        self.inner.close()


def conditions(measured: Measured, use: tuple[str, ...]) -> Realism:
    level = replace(LOCAL, name="+".join(use) or "local")
    if "sensor" in use:
        level = replace(level, lidar_hz=measured.lidar_hz, position_noise_m=measured.position_noise_m)
    if "brake" in use:
        level = replace(level, brake_dead_time_s=measured.brake_dead_time_s, brake_jerk_mps3=measured.brake_jerk_mps3,
                        friction_g=measured.braking_mps2 / 9.81)
    return level


class Lab:
    """The developer's simulator with one failure loaded. Every result here is a real run."""

    def __init__(self, record: dict, backend: str = "esmini") -> None:
        self.record, self.backend = record, backend
        self.scene, self.measured = scene_of(record), measure(record)
        self._runs: dict = {}

    def run(self, use: tuple[str, ...], seed: int | None = None, *, viewer: bool = False) -> Result:
        use = tuple(c for c in CONDITIONS if c in use)
        seed = self.record["seed"] if seed is None else seed
        if viewer or (use, seed) not in self._runs:
            level = conditions(self.measured, use)
            world = make_world(self.backend, self.scene, level, viewer=viewer)
            if "sight" in use:
                world = RecordedSight(world, self.record["ticks"])
            self._runs[use, seed] = run(self.scene, level, self.backend, seed=seed, viewer=viewer, world=world)
        return self._runs[use, seed]

    def local(self) -> dict:
        """What the developer sees without the record: the ideal setup."""
        return brief(self.run(()))

    def reproduce(self) -> dict:
        """All measured conditions, the recorded noise seed, compared with the record."""
        mine, theirs = self.run(CONDITIONS), self.record
        both = list(zip(mine.ticks[:-1], theirs["ticks"][:-1]))
        hit, hit_there = car_hit(mine.to_dict()), car_hit(theirs)
        shift = None if mine.contact_s is None else round(mine.contact_s - theirs["contact_s"], 3)
        return {
            **brief(mine), "car_hit": hit, "recorded": {"contact_s": theirs["contact_s"], "contact_speed_mps": theirs["contact_speed_mps"],
                                                        "brake_request_s": theirs["brake_request_s"], "car_hit": hit_there},
            "contact_shift_s": shift,
            "largest_speed_difference_mps": round(max(abs(a["ego_speed"] - b["ego_speed"]) for a, b in both), 3),
            "reproduced": shift is not None and abs(shift) <= TOLERANCE_S and hit == hit_there,
        }

    def without(self, condition: str) -> dict:
        return self._many(tuple(c for c in CONDITIONS if c != condition))

    def only(self, condition: str) -> dict:
        return self._many((condition,))

    def everything(self) -> dict:
        return self._many(CONDITIONS)

    def _many(self, use: tuple[str, ...]) -> dict:
        """The recorded noise and others, because one lucky noise sequence proves nothing."""
        seeds = range(SEEDS) if "sensor" in use and self.measured.position_noise_m else (self.record["seed"],)
        runs = [self.run(use, s) for s in seeds]
        return {"conditions": list(use), "runs": len(runs), "collided": sum(r.verdict == "FAIL" for r in runs),
                "braked_for_no_reason": sum(r.phantom_brake for r in runs), "with_recorded_noise": brief(self.run(use))}


def brief(r: Result) -> dict:
    return {"simulator": r.simulator, "verdict": r.verdict, "contact_s": r.contact_s, "contact_speed_mps": r.contact_speed_mps,
            "min_gap_m": r.min_gap_m, "brake_request_s": r.brake_request_s, "braked_for_no_reason": r.phantom_brake}


def avoids(result: dict) -> bool:
    """No run collided, and the run with the recorded noise did not get away by braking for no reason."""
    return result["collided"] == 0 and not result["with_recorded_noise"]["braked_for_no_reason"]


def investigate(lab: Lab) -> dict:
    """The whole procedure without a language model."""
    found = {"scenario": lab.scene.key, "recorded_on": lab.record["simulator"], "measured": asdict(lab.measured), "local": lab.local(), "reproduction": lab.reproduce(), "all": lab.everything(),
             "without": {c: lab.without(c) for c in CONDITIONS}, "only": {c: lab.only(c) for c in CONDITIONS}}
    found["needed"] = needed(found)
    return found


def needed(found: dict) -> list[str]:
    """Conditions without which the collision never happens. Empty unless it was reproduced."""
    return [c for c in CONDITIONS if found["reproduction"]["reproduced"] and avoids(found["without"][c])]
