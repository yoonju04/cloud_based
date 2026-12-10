"""Record one CARLA 0.9.15 run with the vendored MPC→LQR stack and a drift fault.

The process can exit 0 while the car has already left the lane: the supervisor
catches the bad MPC output and hands steering to LQR. The capsule is built
from the recorder plus the per-tick module log, not from the exit code.

This module does not import CARLA until main(), so the extractor tests run
without a simulator.

Windows (owner's machine):

    CarlaUE4.exe from C:\\Users\\omen\\CARLA_0.9.15 must already be running.
    py -3.11 -m carla_capture.run_capture --out .\\runs\\run_137
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path


VENDOR = Path(__file__).resolve().parent / "vendor" / "av_stack"
DT = 0.05
THRESHOLD_M = 0.6


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=2000)
    parser.add_argument("--town", default="Town10HD_Opt")
    parser.add_argument("--seconds", type=float, default=50.0)
    parser.add_argument("--fault", default="drift", choices=("none", "drift", "bias", "saturate"))
    parser.add_argument("--fault-start", type=float, default=38.0)
    parser.add_argument("--fault-duration", type=float, default=8.0)
    parser.add_argument("--fault-magnitude", type=float, default=0.0457)
    parser.add_argument("--seed", type=int, default=4821)
    args = parser.parse_args(argv)
    try:
        import carla  # noqa: WPS433
    except ImportError as exc:
        sys.exit("CARLA Python API is not on PYTHONPATH. Point it at the 0.9.15 egg. " + str(exc))
    sys.path.insert(0, str(VENDOR))
    from integration.carla_io import read_state, to_carla_steer, vehicle_geometry
    from integration.episode import LaneMonitor
    from integration.fault_injection import FaultConfig
    from integration.speed import SpeedPI
    from integration.supervised_lateral import SupervisedLateral
    from planner import PlannerConfig, ReferencePlanner
    from planner.carla_route import route_from_carla_map

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "camera" / "frames").mkdir(parents=True, exist_ok=True)
    client = carla.Client(args.host, args.port)
    client.set_timeout(30.0)
    world = client.load_world(args.town)
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = DT
    world.apply_settings(settings)
    # The receiving engineer replays the run in esmini without CARLA, so the
    # road network travels with the run as OpenDRIVE.
    (out / "map.xodr").write_text(world.get_map().to_opendrive(), encoding="utf-8")
    blueprint = world.get_blueprint_library().filter("vehicle.lincoln.mkz_2017")[0]
    spawn = world.get_map().get_spawn_points()[0]
    ego = world.spawn_actor(blueprint, spawn)
    actors = _spawn_traffic(world, spawn, n=4)
    world.tick()
    vehicles = _vehicle_rows(ego, actors)
    geometry = vehicle_geometry(ego)
    route_x, route_y = route_from_carla_map(world.get_map(), ego.get_location(), length_m=400.0, step_m=2.0, lane_type=carla.LaneType.Driving)
    trajectory = ReferencePlanner(PlannerConfig(v_max=8.0)).plan(route_x, route_y)
    lateral = SupervisedLateral(geometry, DT, trajectory, fault=FaultConfig(args.fault, args.fault_start, args.fault_duration, args.fault_magnitude))
    speed = SpeedPI()
    lane = LaneMonitor(trajectory.lane_x, trajectory.lane_y)
    recorder = str(out / "run_137.log")
    client.start_recorder(recorder, True)
    camera, latest = _camera(carla, world, ego)
    frames = []
    ticks = []
    actor_samples = []
    poses = []
    weather = world.get_weather()
    elapsed = 0.0
    steps = int(args.seconds / DT)
    try:
        for _ in range(steps):
            world.tick()
            x, y, yaw, vx, vy, yaw_rate = read_state(ego)
            result = lateral.step(elapsed, x, y, yaw, vx, vy, yaw_rate)
            record = lateral.record()
            v_ref = float(trajectory.at(result.s)["v"])
            throttle, brake = speed(max(vx, 0.0), v_ref, DT)
            if record["safe_stop"]:
                throttle, brake = 0.0, 1.0
            steer = to_carla_steer(result.steer or 0.0, geometry["max_steer_rad"])
            ego.apply_control(carla.VehicleControl(throttle=throttle, steer=steer, brake=brake))
            offset = lane.lateral_offset(x, y)
            lead = _lead_distance(ego, actors)
            poses.append(_pose_row(elapsed, ego, actors))
            ticks.append({
                "t": round(elapsed, 3),
                "lane_offset_m": offset,
                "tracking_error_m": result.e_y,
                "heading_error_rad": result.e_psi,
                "steer_applied_rad": result.steer,
                "steer_source": record["active_controller"],
                "active_controller": record["active_controller"],
                "supervisor_reason": record["supervisor_reason"],
                "fault_injected": record["fault_injected"],
                "fault_effective": lateral.fault_effective,
                "fault_mode": args.fault,
                "target_speed_mps": v_ref,
                "measured_speed_mps": vx,
                "throttle": throttle,
                "brake": brake,
                "lead_distance_m": lead,
                "mpc_elapsed_ms": record["primary_elapsed_ms"],
                "step_time_s": None,
                "supervisor_threshold_m": THRESHOLD_M,
                "collision": False,
            })
            if int(round(elapsed / DT)) % 5 == 0:
                frame_name = f"camera/frames/t_{elapsed:.2f}.png"
                _save_frame(latest, out / frame_name)
                if (out / frame_name).exists():
                    frames.append({"t": round(elapsed, 2), "file": frame_name})
                actor_samples.append(_actor_row(elapsed, ego, actors))
            elapsed = round(elapsed + DT, 3)
            if record["active_controller"] != "mpc" and elapsed > args.fault_start + 3.0:
                break
    finally:
        client.stop_recorder()
        if camera is not None:
            camera.stop()
            camera.destroy()
        for actor in [ego, *actors]:
            actor.destroy()
        settings.synchronous_mode = False
        world.apply_settings(settings)
    _write_folder(out, args, ticks, frames, actor_samples, trajectory, weather)
    _write_poses(out, vehicles, poses, geometry)
    print(f"wrote {out} ticks={len(ticks)} recorder={recorder}")
    return 0


def _spawn_traffic(world, spawn, n: int):
    library = world.get_blueprint_library().filter("vehicle.*")
    spawned = []
    for index, point in enumerate(world.get_map().get_spawn_points()[1:n + 1]):
        bp = library[index % len(library)]
        actor = world.try_spawn_actor(bp, point)
        if actor is not None:
            actor.set_autopilot(True)
            spawned.append(actor)
    return spawned


def _camera(carla, world, vehicle):
    bp = world.get_blueprint_library().find("sensor.camera.rgb")
    bp.set_attribute("image_size_x", "960")
    bp.set_attribute("image_size_y", "540")
    bp.set_attribute("fov", "90")
    pose = carla.Transform(carla.Location(x=1.6, z=1.4))
    camera = world.spawn_actor(bp, pose, attach_to=vehicle)
    holder = {"image": None}

    def _store(image):
        holder["image"] = image

    camera.listen(_store)
    return camera, holder


def _save_frame(holder, path: Path) -> None:
    image = holder.get("image")
    if image is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save_to_disk(str(path))


def _lead_distance(ego, actors) -> float | None:
    origin = ego.get_location()
    yaw = math.radians(ego.get_transform().rotation.yaw)
    forward = (math.cos(yaw), math.sin(yaw))
    best = None
    for actor in actors:
        loc = actor.get_location()
        dx, dy = loc.x - origin.x, loc.y - origin.y
        ahead = dx * forward[0] + dy * forward[1]
        if ahead <= 0:
            continue
        dist = math.hypot(dx, dy)
        if best is None or dist < best:
            best = dist
    return best


def _actor_row(t, ego, actors):
    rows = []
    for actor in actors:
        vel = actor.get_velocity()
        loc = actor.get_location()
        rows.append({
            "id": actor.id,
            "type": actor.type_id,
            "x": loc.x,
            "y": loc.y,
            "speed_mps": math.hypot(vel.x, vel.y),
        })
    ego_loc = ego.get_location()
    return {"t": round(t, 2), "ego": {"x": ego_loc.x, "y": ego_loc.y}, "others": rows}


def _vehicle_rows(ego, actors) -> list[dict]:
    rows = []
    for role, actor in [("ego", ego), *[("other", a) for a in actors]]:
        extent = actor.bounding_box.extent
        rows.append({
            "id": actor.id,
            "role": role,
            "type": actor.type_id,
            "length": 2 * extent.x,
            "width": 2 * extent.y,
            "height": 2 * extent.z,
        })
    return rows


def _pose_row(t, ego, actors) -> dict:
    poses = {}
    for actor in [ego, *actors]:
        tf = actor.get_transform()
        vel = actor.get_velocity()
        poses[str(actor.id)] = [tf.location.x, tf.location.y, tf.location.z, tf.rotation.yaw, math.hypot(vel.x, vel.y)]
    return {"t": round(t, 3), "poses": poses}


def _write_poses(out, vehicles, poses, geometry) -> None:
    (out / "poses.json").write_text(json.dumps({
        "frame": "carla",
        "fields": ["x", "y", "z", "yaw_deg", "speed_mps"],
        "dt": DT,
        "vehicles": vehicles,
        "ego_geometry": geometry,
        "samples": poses,
        "note": "매 틱 모든 차량의 CARLA 월드 좌표. carla_capture.to_esmini가 esmini 시나리오로 바꾼다.",
    }), encoding="utf-8")


def _write_folder(out, args, ticks, frames, actor_samples, trajectory, weather) -> None:
    (out / "module_ticks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in ticks), encoding="utf-8")
    (out / "camera" / "frames.json").write_text(json.dumps({"clip": None, "frames": frames}, indent=2), encoding="utf-8")
    (out / "map.json").write_text(json.dumps({
        "town": args.town,
        "lane_width_m": None,
        "ego_route": [{"x": float(x), "y": float(y)} for x, y in zip(trajectory.x[::4], trajectory.y[::4])],
        "lanes": [],
        "note": "ego_route는 플래너 우측 좌표계.",
    }, indent=2), encoding="utf-8")
    (out / "actors.json").write_text(json.dumps({
        "available": True,
        "actors": actor_samples,
        "note": "창 안 다른 차량의 위치와 속력.",
    }, indent=2), encoding="utf-8")
    (out / "environment.json").write_text(json.dumps({
        "town": args.town,
        "weather_id": None,
        "tire_friction_scale": 1.0,
        "weather": {
            "cloudiness": weather.cloudiness,
            "precipitation": weather.precipitation,
            "precipitation_deposits": weather.precipitation_deposits,
            "sun_altitude_angle": weather.sun_altitude_angle,
            "fog_density": weather.fog_density,
        },
    }, indent=2), encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps({
        "run_id": out.name,
        "scenario_id": out.name,
        "sample": False,
        "label": "이 PC에서 녹화한 CARLA 런",
        "town": args.town,
        "seed": args.seed,
        "controller": "supervised",
        "planner": "reference",
        "fault_mode": args.fault,
        "fault_start_s": args.fault_start,
        "fault_duration_s": args.fault_duration,
        "fault_magnitude": args.fault_magnitude,
        "carla": "0.9.15",
        "reproduction": "기록 1회",
        "finished_without_exception": True,
        "recorder": "run_137.log",
        "seconds": args.seconds,
        "planner_v_max": 8.0,
    }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
