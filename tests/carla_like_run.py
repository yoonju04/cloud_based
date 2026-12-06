"""Build a CARLA-shaped run folder on an esmini road, for tests and dry runs.

It is synthetic: the "CARLA" ticks come from the same closed loop with the
tyre stiffness scaled by the run's friction, standing in for PhysX. Use it
to exercise the reproduction agent until a real capture with map.xodr and
poses.json arrives.

    py -m tests.carla_like_run out_dir --esmini C:\\tools\\esmini-demo
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
from pathlib import Path

from carla_capture.esmini_closed_loop import rerun
from sim_stack.esmini_aeb import _load, _State, esmini_home

ROAD, LANE, S0, S1 = 0, -3, 30.0, 330.0


def _centerline(home: Path, folder: Path) -> list[tuple[float, float]]:
    xosc = folder / "probe.xosc"
    xosc.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSCENARIO><FileHeader revMajor="1" revMinor="2" date="2026-12-05T00:00:00" author="probe" description="probe"/>
<ParameterDeclarations/><CatalogLocations/><RoadNetwork><LogicFile filepath="map.xodr"/></RoadNetwork>
<Entities><ScenarioObject name="P"><Vehicle name="p" vehicleCategory="car"><ParameterDeclarations/>
<BoundingBox><Center x="0" y="0" z="0.7"/><Dimensions width="1.8" length="4.5" height="1.4"/></BoundingBox>
<Performance maxSpeed="70" maxAcceleration="10" maxDeceleration="10"/>
<Axles><FrontAxle maxSteering="0.5" wheelDiameter="0.7" trackWidth="1.6" positionX="2.8" positionZ="0.35"/><RearAxle maxSteering="0" wheelDiameter="0.7" trackWidth="1.6" positionX="0" positionZ="0.35"/></Axles>
<Properties/></Vehicle><ObjectController><Controller name="c"><Properties><Property name="esminiController" value="ExternalController"/></Properties></Controller></ObjectController></ScenarioObject></Entities>
<Storyboard><Init><Actions><Private entityRef="P"><PrivateAction><TeleportAction><Position><LanePosition roadId="{ROAD}" laneId="{LANE}" offset="0" s="{S0}"/></Position></TeleportAction></PrivateAction>
<PrivateAction><ActivateControllerAction longitudinal="true" lateral="true"/></PrivateAction></Private></Actions></Init>
<StopTrigger/></Storyboard></OpenSCENARIO>""", encoding="utf-8")
    lib = _load(home)
    lib.SE_SetLogFilePath(str(folder / "probe.log").encode())
    lib.SE_SetOption(b"disable_stdout")
    assert lib.SE_Init(str(xosc).encode(), 0, 0, 0, 0) == 0
    pid = lib.SE_GetIdByName(b"P")
    state = _State()
    points = []
    s = S0
    while s <= S1:
        lib.SE_ReportObjectRoadPos(pid, ROAD, LANE, 0.0, s)
        lib.SE_StepDT(0.0)
        lib.SE_GetObjectState(pid, ctypes.byref(state))
        points.append((state.x, state.y))
        s += 2.0
    lib.SE_Close()
    xosc.unlink()
    return points


def build(folder: Path, home: Path | None = None, *, friction: float = 0.8, fault_at: float = 20.0) -> Path:
    home = esmini_home(home)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "map.xodr").write_bytes((home / "resources" / "xodr" / "e6mini.xodr").read_bytes())
    route = _centerline(home, folder)
    (x0, y0), (x1, y1) = route[0], route[1]
    heading = math.atan2(y1 - y0, x1 - x0)
    # CARLA frame: y right, yaw clockwise in degrees.
    ego = [x0, -y0, 0.0, -math.degrees(heading), 0.0]
    (folder / "map.json").write_text(json.dumps({
        "town": "esmini:e6mini", "lane_width_m": 3.5,
        "ego_route": [{"x": x, "y": y} for x, y in route], "lanes": [],
        "note": "합성 런. ego_route는 플래너 우측 좌표계.",
    }), encoding="utf-8")
    (folder / "poses.json").write_text(json.dumps({
        "frame": "carla", "fields": ["x", "y", "z", "yaw_deg", "speed_mps"], "dt": 0.05,
        "vehicles": [{"id": 1, "role": "ego", "type": "vehicle.lincoln.mkz_2017", "length": 4.9, "width": 2.1, "height": 1.5}],
        "samples": [{"t": 0.0, "poses": {"1": ego}}],
    }), encoding="utf-8")
    manifest = {
        "run_id": "synthetic-drift", "scenario_id": "synthetic-drift", "sample": True,
        "label": "합성 런: CARLA 대신 타이어 강성 ×마찰로 돌린 같은 닫힌 루프",
        "town": "esmini:e6mini", "controller": "supervised", "planner": "reference",
        "fault_mode": "drift", "fault_start_s": fault_at, "fault_duration_s": 8.0, "fault_magnitude": 0.0457,
        "tire_friction_scale": friction, "carla": "synthetic", "seconds": fault_at + 10.0, "planner_v_max": 8.0,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    carla = rerun(folder, home=home, tyre_scale=friction)
    keep = ("t", "lane_offset_m", "tracking_error_m", "heading_error_rad", "steer_applied_rad", "active_controller",
            "supervisor_reason", "fault_injected", "fault_effective", "measured_speed_mps", "target_speed_mps")
    (folder / "module_ticks.jsonl").write_text(
        "".join(json.dumps({k: row[k] for k in keep}) + "\n" for row in carla["ticks"]), encoding="utf-8")
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--esmini", default=None)
    parser.add_argument("--friction", type=float, default=0.8)
    args = parser.parse_args()
    print(build(args.out, args.esmini, friction=args.friction))
