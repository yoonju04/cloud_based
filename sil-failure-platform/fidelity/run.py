"""One run: a scenario, a simulation level, a world. Everything that happened is recorded."""

from __future__ import annotations

import random
import time
from dataclasses import asdict, dataclass, field

from fidelity.realism import BrakeActuator, Realism
from fidelity.scenarios import DT_S, Scenario
from fidelity.stack import Detection, Stack
from fidelity.world import EsminiWorld, PythonWorld, World, gap, overlaps


@dataclass
class Result:
    scenario: str
    realism: dict
    simulator: str
    seed: int
    verdict: str = "PASS"
    contact_s: float | None = None
    contact_speed_mps: float | None = None
    min_gap_m: float | None = None  # free space to a car that is in the ego's way
    brake_request_s: float | None = None
    phantom_brake: bool = False  # braked before anything happened, so a PASS here is luck
    first_seen_s: dict[str, float] = field(default_factory=dict)
    notes: dict = field(default_factory=dict)  # what the simulator's car was set to
    ticks: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def make_world(backend: str, scenario: Scenario, realism: Realism, *, viewer: bool = False) -> World:
    if backend == "python":
        return PythonWorld(scenario, DT_S)
    if backend == "esmini":
        return EsminiWorld(scenario, DT_S, viewer=viewer)
    if backend == "carla":
        from fidelity.world_carla import CarlaWorld

        return CarlaWorld(scenario, DT_S, realism)
    raise ValueError(f"unknown backend {backend}")


def run(scenario: Scenario, realism: Realism, backend: str = "esmini", *, seed: int = 1, viewer: bool = False, on_tick=None,
        world: World | None = None) -> Result:
    rng = random.Random(seed)
    world = world or make_world(backend, scenario, realism, viewer=viewer)
    stack, brake = Stack(DT_S), BrakeActuator(realism, DT_S)
    result = Result(scenario.key, asdict(realism), world.name, seed, notes=getattr(world, "notes", {}))
    every = round(1.0 / (realism.lidar_hz * DT_S))
    wall = time.perf_counter()
    try:
        for tick in range(round(scenario.duration_s / DT_S)):
            t = round(tick * DT_S, 4)
            ego, others = world.cars()
            visible = world.visible(realism)
            detections = None
            if tick % every == 0:
                detections = []
                for name in sorted(visible):
                    result.first_seen_s.setdefault(name, t)
                    noise = (lambda: rng.gauss(0.0, realism.position_noise_m)) if realism.position_noise_m else (lambda: 0.0)
                    detections.append(Detection(t, gap(ego, others[name]) + noise(), others[name].lateral - ego.lateral + noise()))
            request = stack.step(t, ego.speed, detections)
            if stack.braking and result.brake_request_s is None:
                result.brake_request_s = t
                result.phantom_brake = t < scenario.event_s
            in_way = [gap(ego, c) for c in others.values() if abs(c.lateral - ego.lateral) < (ego.width + c.width) / 2 and c.s > ego.s]
            if in_way:
                nearest = min(in_way)
                result.min_gap_m = nearest if result.min_gap_m is None else min(result.min_gap_m, nearest)
            result.ticks.append({
                "t": t, "ego_speed": round(ego.speed, 4), "request": round(request, 4), "visible": sorted(visible), "sensor_frame": detections is not None,
                "cars": {n: {"gap": round(gap(ego, c), 3), "lateral": round(c.lateral - ego.lateral, 3), "speed": round(c.speed, 3)} for n, c in others.items()},
            })
            if on_tick is not None:
                on_tick(result.ticks[-1])
            hit = next((c for c in others.values() if overlaps(ego, c)), None)
            if hit is not None or getattr(world, "collided", False):
                result.verdict, result.contact_s = "FAIL", t
                # One tick earlier: at contact a physics engine has already changed the speeds.
                before = result.ticks[-2]
                name = min(before["cars"], key=lambda n: abs(before["cars"][n]["gap"]) + 10 * (abs(before["cars"][n]["lateral"]) > 1.8))
                result.contact_speed_mps = round(before["ego_speed"] - before["cars"][name]["speed"], 3)
                break
            if not world.running() or (ego.speed < 0.01 and t > 1.0):
                break
            world.step(brake.on_road(brake.request(request)) if backend != "carla" else brake.request(request))
            if viewer:
                wall += DT_S
                time.sleep(max(0.0, wall - time.perf_counter()))
        if viewer:
            time.sleep(2.0)
    finally:
        world.close()
    if result.min_gap_m is not None:
        result.min_gap_m = round(result.min_gap_m, 3)
    return result
