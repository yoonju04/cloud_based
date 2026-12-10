"""Run the CARLA run's MPC→LQR stack again, closed loop, on esmini.

This is a rerun, not a playback. The same vendored stack (planner, MPC with
the same fault, supervisor, LQR) drives the ego car on the run's own road
(`map.xodr`) from the run's own route and start pose. Other vehicles follow
their recorded tracks. What differs from CARLA is the plant: here the ego
car is a linear dynamic bicycle model with the stack's own VehicleParams,
integrated in Python and reported to esmini every tick. CARLA uses PhysX
with its own tyres, steering curve and powertrain. The reproduction agent
measures what that difference does to the failure.

    py -m carla_capture.esmini_closed_loop runs\\run_137 --play
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from carla_capture.to_esmini import _follow, _vehicle, carla_to_odr
from sim_stack.esmini_aeb import _load, _State, esmini_home

VENDOR = Path(__file__).resolve().parent / "vendor" / "av_stack"
DT = 0.05
SUBSTEPS = 5
DEFAULT_GEOMETRY = {"mass": 1800.0, "iz": 1800.0 * 1.35 * 1.55, "lf": 1.35, "lr": 1.55,
                    "cf": 1.2e5, "cr": 1.4e5, "max_steer_rad": math.radians(70.0)}
PLANT = "linear dynamic bicycle (stack VehicleParams), accel command, no actuator lag"


@dataclass
class Plant:
    """Dynamic bicycle, linear tyres; kinematic below 2 m/s where the slip model is singular."""

    p: dict
    x: float
    y: float
    yaw: float
    vx: float = 0.0
    vy: float = 0.0
    r: float = 0.0

    def step(self, steer: float, accel: float, dt: float) -> None:
        p = self.p
        h = dt / SUBSTEPS
        for _ in range(SUBSTEPS):
            self.vx = max(0.0, self.vx + accel * h)
            if self.vx < 2.0:
                self.vy = 0.0
                self.r = self.vx * math.tan(steer) / (p["lf"] + p["lr"])
            else:
                af = steer - math.atan2(self.vy + p["lf"] * self.r, self.vx)
                ar = -math.atan2(self.vy - p["lr"] * self.r, self.vx)
                fyf, fyr = p["cf"] * af, p["cr"] * ar
                self.vy += h * ((fyf * math.cos(steer) + fyr) / p["mass"] - self.vx * self.r)
                self.r += h * (p["lf"] * fyf * math.cos(steer) - p["lr"] * fyr) / p["iz"]
            self.yaw += self.r * h
            self.x += h * (self.vx * math.cos(self.yaw) - self.vy * math.sin(self.yaw))
            self.y += h * (self.vx * math.sin(self.yaw) + self.vy * math.cos(self.yaw))


def load_inputs(run_dir: Path) -> dict:
    """Everything the rerun needs from the run folder, or a list of what is missing."""
    run_dir = Path(run_dir)
    missing = [name for name in ("map.xodr", "poses.json", "map.json", "manifest.json") if not (run_dir / name).exists()]
    out = {"missing": missing}
    if missing:
        return out
    poses = json.loads((run_dir / "poses.json").read_text(encoding="utf-8"))
    world_map = json.loads((run_dir / "map.json").read_text(encoding="utf-8"))
    route = world_map.get("ego_route") or []
    if len(route) < 10:
        out["missing"] = ["map.json ego_route"]
        return out
    out.update(
        manifest=json.loads((run_dir / "manifest.json").read_text(encoding="utf-8")),
        poses=poses,
        route=route,
        ticks=[json.loads(line) for line in (run_dir / "module_ticks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        if (run_dir / "module_ticks.jsonl").exists() else [],
    )
    return out


def scenario(run_dir: Path, inputs: dict) -> Path:
    """Ego under ExternalController at its recorded start; others replay their recorded tracks."""
    poses = inputs["poses"]
    samples = poses["samples"]
    entities, inits, groups = [], [], []
    for vehicle in poses["vehicles"]:
        key = str(vehicle["id"])
        track = [(row["t"] - samples[0]["t"], *carla_to_odr(row["poses"][key][0], row["poses"][key][1], row["poses"][key][3]))
                 for row in samples if key in row["poses"]]
        if not track:
            continue
        ego = vehicle["role"] == "ego"
        name = "Ego" if ego else f"Actor{vehicle['id']}"
        block = _vehicle(name, "car_white.osgb" if ego else "car_red.osgb", vehicle)
        if ego:
            block = block.replace("    </ScenarioObject>", """      <ObjectController><Controller name="stack_under_test">
        <Properties><Property name="esminiController" value="ExternalController"/></Properties>
      </Controller></ObjectController>
    </ScenarioObject>""")
        entities.append(block)
        _, x, y, h = track[0]
        extra = '\n        <PrivateAction><ActivateControllerAction longitudinal="true" lateral="true"/></PrivateAction>' if ego else ""
        inits.append(f"""      <Private entityRef="{name}">
        <PrivateAction><TeleportAction><Position><WorldPosition x="{x:.3f}" y="{y:.3f}" h="{h:.5f}"/></Position></TeleportAction></PrivateAction>{extra}
      </Private>""")
        if not ego and len(track) > 1:
            groups.append(_follow(name, track))
    duration = samples[-1]["t"] - samples[0]["t"] + 1.0
    xosc = f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSCENARIO>
  <FileHeader revMajor="1" revMinor="2" date="2026-12-05T00:00:00" author="carla_capture.esmini_closed_loop" description="Closed-loop rerun of the CARLA run's stack on its own road"/>
  <ParameterDeclarations/>
  <CatalogLocations/>
  <RoadNetwork><LogicFile filepath="../map.xodr"/></RoadNetwork>
  <Entities>
{chr(10).join(entities)}
  </Entities>
  <Storyboard>
    <Init><Actions>
{chr(10).join(inits)}
    </Actions></Init>
    <Story name="others"><Act name="others">
{chr(10).join(groups) if groups else '        <ManeuverGroup name="none" maximumExecutionCount="1"><Actors selectTriggeringEntities="false"/></ManeuverGroup>'}
      <StartTrigger><ConditionGroup><Condition name="go" delay="0" conditionEdge="none"><ByValueCondition><SimulationTimeCondition value="0" rule="greaterOrEqual"/></ByValueCondition></Condition></ConditionGroup></StartTrigger>
    </Act></Story>
    <StopTrigger><ConditionGroup><Condition name="end" delay="0" conditionEdge="rising"><ByValueCondition><SimulationTimeCondition value="{duration:.2f}" rule="greaterThan"/></ByValueCondition></Condition></ConditionGroup></StopTrigger>
  </Storyboard>
</OpenSCENARIO>
"""
    path = Path(run_dir) / "esmini" / "closed_loop.xosc"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xosc, encoding="utf-8")
    return path


def rerun(run_dir: Path, *, home=None, viewer: bool = False, fault: str | None = None,
          seconds: float | None = None, tyre_scale: float = 1.0) -> dict:
    """Closed-loop rerun. Returns ticks shaped like CARLA's module_ticks plus the run setup."""
    home = esmini_home(home)
    if home is None:
        raise FileNotFoundError("ESMINI_HOME이 없다")
    inputs = load_inputs(run_dir)
    if inputs["missing"]:
        raise FileNotFoundError("런 폴더에 없음: " + ", ".join(inputs["missing"]))
    manifest = inputs["manifest"]
    sys.path.insert(0, str(VENDOR))
    from integration.episode import LaneMonitor
    from integration.fault_injection import FaultConfig
    from integration.speed import accel_command, speed_reference
    from integration.supervised_lateral import SupervisedLateral
    from planner import PlannerConfig, ReferencePlanner

    route_x = [p["x"] for p in inputs["route"]]
    route_y = [p["y"] for p in inputs["route"]]
    trajectory = ReferencePlanner(PlannerConfig(v_max=float(manifest.get("planner_v_max", 8.0)))).plan(route_x, route_y)
    geometry = {**DEFAULT_GEOMETRY, **(inputs["poses"].get("ego_geometry") or {})}
    geometry = {**geometry, "cf": geometry["cf"] * tyre_scale, "cr": geometry["cr"] * tyre_scale}
    mode = fault or manifest.get("fault_mode", "none")
    fault_cfg = FaultConfig(mode, float(manifest.get("fault_start_s", 25.0)),
                            float(manifest.get("fault_duration_s", 2.0)), float(manifest.get("fault_magnitude", 0.05))) \
        if mode != "none" else FaultConfig()
    lateral = SupervisedLateral(geometry, DT, trajectory, fault=fault_cfg)
    lane = LaneMonitor(trajectory.lane_x, trajectory.lane_y)

    ego_vehicle = next(v for v in inputs["poses"]["vehicles"] if v["role"] == "ego")
    first = inputs["poses"]["samples"][0]["poses"][str(ego_vehicle["id"])]
    x0, y0, h0 = carla_to_odr(first[0], first[1], first[3])
    plant = Plant(geometry, x0, y0, h0)

    xosc = scenario(run_dir, inputs)
    lib = _load(home)
    lib.SE_AddPath(str(home / "resources" / "models").encode())
    lib.SE_SetLogFilePath(str(xosc.parent / "closed_loop.log").encode())
    lib.SE_ReportObjectPosXYH.argtypes = [ctypes.c_int] + [ctypes.c_double] * 3
    if not viewer:
        lib.SE_SetOption(b"disable_stdout")
    else:
        lib.SE_SetWindowPosAndSize(60, 60, 1280, 720)
    if lib.SE_Init(str(xosc).encode(), 0, 1 if viewer else 0, 0, 0) != 0:
        raise RuntimeError(f"esmini가 {xosc}를 열지 못했다")
    ego_id = lib.SE_GetIdByName(b"Ego")
    fault_start = float(manifest.get("fault_start_s", 1e9))
    recorded_end = inputs["ticks"][-1]["t"] + 1.0 if inputs["ticks"] else 50.0
    limit = seconds or float(manifest.get("seconds") or recorded_end)
    ticks = []
    wall = time.perf_counter()
    t = 0.0
    try:
        for _ in range(int(limit / DT) + 1):
            result = lateral.step(t, plant.x, plant.y, plant.yaw, plant.vx, plant.vy, plant.r)
            record = lateral.record()
            # Preview the profile: it starts at 0 m/s, so the car at rest would never pull away.
            v_ref = speed_reference(trajectory, result.s, plant.vx)
            accel = -4.0 if record["safe_stop"] else accel_command(plant.vx, v_ref)
            steer = float(np.clip(result.steer or 0.0, -geometry["max_steer_rad"], geometry["max_steer_rad"]))
            ticks.append({
                "t": round(t, 3),
                "lane_offset_m": lane.lateral_offset(plant.x, plant.y),
                "tracking_error_m": result.e_y,
                "heading_error_rad": result.e_psi,
                "steer_applied_rad": steer,
                "active_controller": record["active_controller"],
                "supervisor_reason": record["supervisor_reason"],
                "fault_injected": record["fault_injected"],
                "fault_effective": lateral.fault_effective,
                "measured_speed_mps": plant.vx,
                "target_speed_mps": v_ref,
                "x": plant.x, "y": plant.y, "yaw": plant.yaw,
            })
            plant.step(steer, accel, DT)
            lib.SE_ReportObjectPosXYH(ego_id, plant.x, plant.y, plant.yaw)
            lib.SE_ReportObjectSpeed(ego_id, plant.vx)
            lib.SE_StepDT(DT)
            t = round(t + DT, 3)
            if viewer:
                if lib.SE_GetQuitFlag():
                    break
                wall += DT
                time.sleep(max(0.0, wall - time.perf_counter()))
            if record["active_controller"] != "mpc" and t > fault_start + 3.0:
                break
    finally:
        lib.SE_Close()
    return {
        "ticks": ticks,
        "plant": PLANT,
        "geometry": geometry,
        "geometry_source": "poses.json ego_geometry" if inputs["poses"].get("ego_geometry") else "stack defaults",
        "fault": {"mode": mode, "at_s": fault_cfg.at_s, "magnitude": fault_cfg.magnitude},
        "scenario": str(xosc),
        "dt": DT,
        "tyre_scale": tyre_scale,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--esmini", default=None)
    parser.add_argument("--play", action="store_true")
    parser.add_argument("--fault", default=None, help="런의 fault 대신 (예: none)")
    parser.add_argument("--tyre-scale", type=float, default=1.0, help="타이어 횡강성 배율 (마찰 가설 확인용)")
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    out = rerun(args.run_dir, home=args.esmini, viewer=args.play, fault=args.fault, tyre_scale=args.tyre_scale)
    if args.json:
        args.json.write_text(json.dumps(out), encoding="utf-8")
    switch = next((row for row in out["ticks"] if row["active_controller"] != "mpc"), None)
    print("esmini rerun: " + (f"MPC→LQR t={switch['t']:.2f}s ({switch['supervisor_reason']})" if switch else "인계 없음"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
