"""CARLA side of the cross-simulator scenarios: real PhysX vehicle, real sensor callback threads, a camera that films every tick.

Run by the test PC runner (handoff.rerun_local -> handoff.xsim.carla_run). Nothing here is tuned to make a
failure happen: the ego is driven only through CARLA's VehicleControl (steer, throttle, brake), CARLA's
tyres and suspension decide where it goes, and the controller reads its sensor the way the developer wrote it.

Settings that are the platform's, not the developer's (same for v1 and the fix):
* synchronous mode, fixed dt 0.05 s, Town04_Opt, vehicle.lincoln.mkz_2017 (ego), vehicle.tesla.model3 (stopped car)
* tyres set to wet asphalt 0.8 g with a full-stop test, the SIL road condition the platform already uses
  (SAE 2026-01-0542 via fidelity/realism.py; same calibration idea as fidelity/world_carla.py)
* brakes sized for 12 m/s^2 so the tyres, not the brake torque, limit the stop (as in fidelity/world_carla.py)
* steering: commanded front-wheel angle / the vehicle's max_steer_angle -> CARLA steer (right positive)
* throttle: a small loop on measured acceleration; brake pedal = requested deceleration / 12 m/s^2
* sensor_race: a semantic ray-cast lidar in the grille, one full turn per tick (deterministic rays), range 40 m.
  CARLA hands each scan to a client callback thread; sensor.latest() returns whatever that thread has
  delivered when the controller asks, sensor.for_frame(f) waits for the scan of frame f.
"""

from __future__ import annotations

import bisect
import json
import math
import os
import queue
import subprocess
import threading
import time
import types
from pathlib import Path

from handoff.xsim.common import DT_S, Box, Road, Vehicle
from handoff.xsim.scenarios import HERE, Measurement, XScenario, observation

WET_G = 0.8
FULL_BRAKE_MPS2 = 12.0
GRIP_PER_FRICTION = 5.9
WIDTH, HEIGHT, FOV = 960, 540, 90  # the platform's standard recording size (handoff.record_carla)
TAIL_TICKS = 30
_FRICTION: dict = {}


def speed_of(actor) -> float:
    v = actor.get_velocity()
    return math.hypot(v.x, v.y)


def wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


class CarlaSensor:
    """Front distance from a semantic lidar. The callback runs on CARLA's client thread."""

    def __init__(self, frame0: int, target_id: int, range_m: float, offset_m: float) -> None:
        self.frame0, self.target_id, self.range_m, self.offset = frame0, target_id, range_m, offset_m
        self.by_frame: dict[int, Measurement] = {}
        self._latest: Measurement | None = None
        self.cond = threading.Condition()
        self.now = 0
        self.asked: list[int] = []
        self.arrivals: list[tuple[int, float]] = []

    def on_scan(self, scan) -> None:
        best = None
        for p in scan:
            if p.object_idx == self.target_id and abs(p.point.y) < 1.3 and p.point.x > 0:
                best = p.point.x if best is None else min(best, p.point.x)
        m = Measurement(scan.frame - self.frame0, None if best is None else round(best + self.offset, 4))
        with self.cond:
            self.by_frame[m.frame] = m
            if self._latest is None or m.frame > self._latest.frame:
                self._latest = m
            self.arrivals.append((m.frame, time.perf_counter()))
            self.cond.notify_all()

    def latest(self) -> Measurement | None:
        with self.cond:
            m = self._latest
        self.asked.append(-1 if m is None else self.now - m.frame)
        return m

    def for_frame(self, frame: int, timeout: float = 2.0) -> Measurement | None:
        deadline = time.time() + timeout
        with self.cond:
            while frame not in self.by_frame and time.time() < deadline:
                self.cond.wait(timeout=0.05)
            return self.by_frame.get(frame)


class NoSensor:
    def __init__(self) -> None:
        self.asked: list[int] = []
        self.now = 0

    def latest(self):
        return None

    def for_frame(self, frame, timeout=1.0):
        return None


class SpawnBlocked(RuntimeError):
    """The spawn point stayed occupied for 20 ticks (a leftover actor, or a stale physics state in the server)."""


LEFTOVER_PREFIXES = ("vehicle.", "sensor.", "walker.", "controller.ai.walker")


def sweep(world, client=None) -> dict:
    """Destroy every vehicle, sensor and walker in the world and leave it in asynchronous mode.

    The runner owns this CARLA server (one job at a time), so anything of these kinds that is still there
    is a leftover of an earlier run (a crash, a kill on timeout, a restart mid-job). Map props and traffic
    signs are not actors of these kinds and stay. Returns what was removed, for the job log.
    """
    import carla  # type: ignore

    found = [a for a in world.get_actors() if a.type_id.startswith(LEFTOVER_PREFIXES)]
    counts = {"vehicle": 0, "sensor": 0, "walker": 0}
    for a in found:
        if a.type_id.startswith("sensor."):
            try:
                a.stop()
            except Exception:
                pass
    if found:
        batched = False
        if client is not None:
            try:
                client.apply_batch_sync([carla.command.DestroyActor(a.id) for a in found], False)
                batched = True
            except Exception:
                batched = False
        if not batched:
            for a in found:
                try:
                    a.destroy()
                except Exception:
                    pass
    for a in found:
        kind = a.type_id.split(".")[0]
        counts["walker" if kind in ("walker", "controller") else kind] = counts.get(kind, 0) + 1
    settings = world.get_settings()
    if settings.synchronous_mode:
        try:
            world.tick()
        except Exception:
            pass
    settings.synchronous_mode, settings.fixed_delta_seconds = False, None
    world.apply_settings(settings)
    try:
        world.wait_for_tick(5.0)
    except Exception:
        pass
    left = [a.type_id for a in world.get_actors() if a.type_id.startswith(LEFTOVER_PREFIXES)]
    return {**counts, "removed": len(found), "left": len(left)}


class CarlaXWorld:
    def __init__(self, sc: XScenario, *, frames_dir: Path | None = None) -> None:
        import carla  # type: ignore

        self.carla, self.sc = carla, sc
        self.collided, self.tick_i, self._actors = False, 0, []
        self.frames_dir, self.frames = frames_dir, []
        self.client = carla.Client(os.environ.get("CARLA_HOST", "localhost"), int(os.environ.get("CARLA_PORT", "2000")))
        self.client.set_timeout(60.0)
        self.world = self.client.get_world()
        town = os.environ.get("CARLA_TOWN", "Town04_Opt").strip()
        if town and town not in self.world.get_map().name:
            self.world = self.client.load_world(town)
        self.notes: dict = {}
        self._before = (False, None)  # what the world goes back to after every run, success or failure
        try:
            self._start()
        except SpawnBlocked as first:
            # Platform setup, not a test result: empty the world, reload the map, and build the same scene once more.
            self.close()
            swept = sweep(self.world, self.client)
            self.world = self.client.reload_world()
            self.notes = {"world_reset": f"{first} -> 남은 차 {swept['vehicle']}대·센서 {swept['sensor']}개 정리, 맵 다시 불러옴"}
            self.collided, self.tick_i, self._actors, self.frames, self._closed = False, 0, [], [], False
            self._start()

    def _start(self) -> None:
        settings = self.world.get_settings()
        settings.synchronous_mode, settings.fixed_delta_seconds = True, DT_S
        self.world.apply_settings(settings)
        try:
            self._build()
        except BaseException:
            self.close()
            raise

    # ---- geometry
    def _route(self):
        if self.sc.road_file:
            d = json.loads((HERE / "roads" / self.sc.road_file).read_text(encoding="utf-8"))
            pts = [(p[0], p[1], p[2], p[3]) for p in d["carla_points"]]
            return pts, Road.from_dict(d["road"])
        import sys

        from handoff import sandbox

        if str(sandbox.PLATFORM) not in sys.path:
            sys.path.insert(0, str(sandbox.PLATFORM))
        from fidelity.world_carla import find_route  # read-only use of the platform's straight-road finder

        route = find_route(self.world.get_map())
        pts = [(w.transform.location.x, w.transform.location.y, w.transform.location.z, w.transform.rotation.yaw) for w in route]
        return pts, Road([0.0] * len(pts), 1.0, float(route[0].lane_width), 1, 0)

    def pose(self, s: float, lateral: float, dz: float = 0.0):
        i = min(max(bisect.bisect_right(self.stations, s) - 1, 0), len(self.pts) - 2)
        a, b = self.pts[i], self.pts[i + 1]
        u = (s - self.stations[i]) / max(1e-6, self.stations[i + 1] - self.stations[i])
        yaw = a[3] + u * wrap(b[3] - a[3])
        h = math.radians(yaw)
        x, y, z = a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2])
        return self.carla.Transform(self.carla.Location(x=x + lateral * math.sin(h), y=y - lateral * math.cos(h), z=z + dz), self.carla.Rotation(yaw=yaw))

    def locate(self, actor) -> tuple[float, float, float]:
        tf = actor.get_transform()
        h, off = math.radians(tf.rotation.yaw), self._box_x(actor)
        px, py = tf.location.x + off * math.cos(h), tf.location.y + off * math.sin(h)
        i0 = max(0, self._hint - 15)
        best = None
        for i in range(i0, len(self.pts) - 1):
            ax, ay, bx, by = self.pts[i][0], self.pts[i][1], self.pts[i + 1][0], self.pts[i + 1][1]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            u = min(1.0, max(0.0, ((px - ax) * dx + (py - ay) * dy) / l2))
            ex, ey = px - (ax + u * dx), py - (ay + u * dy)
            d2 = ex * ex + ey * ey
            if best is None or d2 < best[0]:
                L = math.sqrt(l2)
                best = (d2, self.stations[i] + u * L, (dy * ex - dx * ey) / L, i, u)
            elif d2 > best[0] + 400:
                break
        _, s, lat, i, u = best
        yaw_road = self.pts[i][3] + u * wrap(self.pts[i + 1][3] - self.pts[i][3])
        return s, lat, -math.radians(wrap(tf.rotation.yaw - yaw_road))

    # ---- setup
    def _build(self) -> None:
        self.pts, self.road = self._route()
        self.stations = [0.0]
        for a, b in zip(self.pts, self.pts[1:]):
            self.stations.append(self.stations[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self._hint = 0
        lib = self.world.get_blueprint_library()
        self.ego = self._spawn(lib.find("vehicle.lincoln.mkz_2017"), self.sc.ego_s, 0.0)
        for _ in range(30):
            self.world.tick()
        self._fit_tyres()
        self.vehicle = self._vehicle()
        preroll = 1.0
        start_s = self.sc.ego_s - self.sc.speed_mps * preroll
        self._place(self.ego, start_s)
        ob_bp = lib.find("vehicle.tesla.model3")
        self.obstacle_actor = self._spawn(ob_bp, self.sc.obstacle_s, 0.0)
        self.obstacle_actor.apply_control(self.carla.VehicleControl(hand_brake=True, brake=1.0))
        for _ in range(20):
            self.world.tick()
        ob_s, ob_lat, _ = self._locate_hint(self.obstacle_actor)
        ext = self.obstacle_actor.bounding_box.extent
        self.obstacle = Box(ob_s, ob_lat, 2 * ext.x, 2 * ext.y)
        col = self.world.spawn_actor(lib.find("sensor.other.collision"), self.carla.Transform(), attach_to=self.ego)
        self._actors.append(col)
        col.listen(self._on_collision)
        # pre-roll: bring the ego to the scenario speed on its lane (initial condition), then physics only
        n = round(preroll / DT_S)
        for _ in range(n):
            s, _, _ = self._locate_hint(self.ego)
            tf = self.pose(s + 1.0, 0.0)
            h = math.radians(tf.rotation.yaw)
            self.ego.set_target_velocity(self.carla.Vector3D(x=self.sc.speed_mps * math.cos(h), y=self.sc.speed_mps * math.sin(h), z=0.0))
            self.ego.apply_control(self.carla.VehicleControl(throttle=0.0))
            self.world.tick()
        if self.frames_dir is not None:
            bp = lib.find("sensor.camera.rgb")
            for k, v in {"image_size_x": str(WIDTH), "image_size_y": str(HEIGHT), "fov": str(FOV), "sensor_tick": "0.0"}.items():
                bp.set_attribute(k, v)
            self.camera = self.world.spawn_actor(bp, self.carla.Transform(self.carla.Location(x=-10.0, z=5.5), self.carla.Rotation(pitch=-17.0)),
                                                 attach_to=self.ego)
            self._actors.append(self.camera)
            # The camera callback writes its own PNG on CARLA's sensor thread (the usual client pattern); the loop never waits for it.
            self._saved: list[int] = []
            self.camera.listen(self._on_image)
            (self.frames_dir / "frames").mkdir(parents=True, exist_ok=True)
        else:
            self.camera = None
        if self.sc.sensor_range_m:
            self._add_lidar(lib)
        else:
            self.sensor = NoSensor()
        self.frame0 = self.world.tick()
        if isinstance(self.sensor, CarlaSensor):
            self.sensor.frame0 = self.frame0
        self._grab(0.0)
        self._thr, self._last_speed = 0.25, speed_of(self.ego)
        self.name = f"carla ({self.world.get_map().name})"
        self.kind = "carla"

    def _spawn(self, bp, s: float, lateral: float):
        actor = None
        pose = self.pose(s, lateral, 0.5)
        for _ in range(20):
            actor = self.world.try_spawn_actor(bp, pose)
            if actor is not None:
                break
            self.world.tick()
        if actor is None:
            raise SpawnBlocked("차를 놓을 자리가 20틱 동안 막혀 있었어요 (남은 차나 서버 물리 상태)")
        self._actors.append(actor)
        return actor

    def _place(self, actor, s: float) -> None:
        actor.set_target_velocity(self.carla.Vector3D())
        actor.set_target_angular_velocity(self.carla.Vector3D())
        pose = self.pose(s, 0.0, 0.0)
        pose.location.z = actor.get_transform().location.z + 0.05
        actor.set_transform(pose)
        self._hint = 0
        for _ in range(10):
            self.world.tick()

    def _box_x(self, actor) -> float:
        cache = self.__dict__.setdefault("_bbx", {})
        if actor.id not in cache:
            cache[actor.id] = actor.bounding_box.location.x
        return cache[actor.id]

    def _locate_hint(self, actor):
        self._hint = 0
        out = self.locate(actor)
        return out

    def _set_tyres(self, friction: float) -> None:
        physics = self.ego.get_physics_control()
        wheels = list(physics.wheels)
        for w in wheels:
            w.max_brake_torque = max(w.max_brake_torque, physics.mass * FULL_BRAKE_MPS2 * (w.radius / 100.0) / len(wheels))
            w.tire_friction = friction
        physics.wheels = wheels
        self.ego.apply_physics_control(physics)
        self.world.tick()

    def _full_stop(self, test_s: float) -> tuple[float, float]:
        self._place(self.ego, test_s)
        for _ in range(10):
            tf = self.ego.get_transform()
            h = math.radians(tf.rotation.yaw)
            self.ego.set_target_velocity(self.carla.Vector3D(x=15.0 * math.cos(h), y=15.0 * math.sin(h)))
            self.world.tick()
        speeds = [speed_of(self.ego)]
        while speeds[-1] > 0.5 and len(speeds) < 300:
            self.ego.apply_control(self.carla.VehicleControl(brake=1.0))
            self.world.tick()
            speeds.append(speed_of(self.ego))

        def mean(hi, lo):
            part = [v for v in speeds if lo <= v <= hi]
            return (part[0] - part[-1]) / ((len(part) - 1) * DT_S) if len(part) > 1 else 99.0

        self.ego.apply_control(self.carla.VehicleControl(brake=0.0))
        return mean(14.0, 6.5), mean(5.5, 1.0)

    def _fit_tyres(self) -> None:
        goal = WET_G * 9.81
        test_s = self.sc.ego_s + 15.0
        tests = []
        friction = _FRICTION.get(goal, goal / GRIP_PER_FRICTION)
        for _ in range(1 if goal in _FRICTION else 7):
            self._set_tyres(friction)
            fast, slow = self._full_stop(test_s)
            tests.append((round(friction, 4), round(fast, 2), round(slow, 2)))
            if abs(slow - goal) < 0.04 * goal:
                break
            if len(tests) > 1 and abs(tests[-1][2] - tests[-2][2]) > 0.05:
                (f0, _, g0), (f1, _, g1) = tests[-2], tests[-1]
                friction = f1 + (goal - g1) * (f1 - f0) / (g1 - g0)
            else:
                friction *= goal / max(slow, 0.1)
            friction = min(6.0, max(0.02, friction))
        best = min(tests, key=lambda k: abs(k[2] - goal))
        self._set_tyres(best[0])
        _FRICTION[goal] = best[0]
        self.notes = {**getattr(self, "notes", {}), "grip_goal_mps2": round(goal, 2), "grip_tests_friction_fast_slow": tests, "tire_friction": best[0]}

    def _vehicle(self) -> Vehicle:
        """What CARLA says about the ego: mass, inertia, axle positions, steering limit (the starting point of the local fit)."""
        p = self.ego.get_physics_control()
        tf = self.ego.get_transform()
        h = math.radians(tf.rotation.yaw)
        com = self.ego.get_location()
        xs = []
        for w in p.wheels:
            wx, wy = w.position.x, w.position.y
            if abs(wx - com.x) > 50 or abs(wy - com.y) > 50:  # centimetres
                wx, wy = wx / 100.0, wy / 100.0
            dx, dy = wx - com.x, wy - com.y
            xs.append(dx * math.cos(h) + dy * math.sin(h))
        cx = p.center_of_mass.x
        front = sum(sorted(xs)[2:]) / 2 - cx
        rear = cx - sum(sorted(xs)[:2]) / 2
        ext = self.ego.bounding_box.extent
        moi = float(getattr(p, "moi", 0.0) or 0.0)
        iz = moi if moi > 100 else p.mass * (front * rear)  # CARLA's moi is a scale on some versions; fall back to m*a*b
        curve = [(round(v.x, 3), round(v.y, 3)) for v in p.steering_curve] if hasattr(p, "steering_curve") else []
        return Vehicle(mass=float(p.mass), iz=iz, a=max(0.5, front), b=max(0.5, rear), length=2 * ext.x, width=2 * ext.y,
                       mu=WET_G, max_steer_rad=math.radians(p.wheels[0].max_steer_angle),
                       source={"carla_mass_kg": p.mass, "carla_moi": moi, "carla_com_x": round(cx, 3), "wheel_x_m": [round(x, 3) for x in xs],
                               "max_steer_deg": p.wheels[0].max_steer_angle, "steering_curve": curve,
                               "tire_friction": self.notes["tire_friction"], "drag_coefficient": getattr(p, "drag_coefficient", None)})

    def _add_lidar(self, lib) -> None:
        bp = lib.find("sensor.lidar.ray_cast_semantic")
        attrs = {"channels": "3", "range": str(self.sc.sensor_range_m), "rotation_frequency": str(round(1 / DT_S)), "points_per_second": str(3 * 720 * round(1 / DT_S)),
                 "upper_fov": "1.0", "lower_fov": "-1.0", "sensor_tick": "0.0"}
        if bp.has_attribute("horizontal_fov"):
            attrs["horizontal_fov"] = "360"
        for k, v in attrs.items():
            if bp.has_attribute(k):
                bp.set_attribute(k, v)
        front = self.ego.bounding_box.location.x + self.ego.bounding_box.extent.x + 0.1
        lidar = self.world.spawn_actor(bp, self.carla.Transform(self.carla.Location(x=front, z=0.7)), attach_to=self.ego)
        self._actors.append(lidar)
        self.sensor = CarlaSensor(0, self.obstacle_actor.id, self.sc.sensor_range_m, 0.1)
        lidar.listen(self.sensor.on_scan)
        self.notes["sensor"] = {k: v for k, v in attrs.items()}

    def _on_collision(self, event) -> None:
        if event.other_actor.id == self.obstacle_actor.id:
            self.collided = True

    def _on_image(self, image) -> None:
        image.save_to_disk(str(self.frames_dir / "frames" / f"f{image.frame:09d}.png"))
        self._saved.append(image.frame)

    def _grab(self, t: float) -> None:
        if self.camera is None:
            return
        self.frames.append({"t": round(t, 4), "frame": self.world.get_snapshot().frame})

    def finish_frames(self, timeout: float = 30.0) -> None:
        """Wait for the camera thread to write every ticked frame, then number them 000000.png ... for the encoder."""
        if self.camera is None:
            return
        wanted = [f["frame"] for f in self.frames]
        deadline = time.time() + timeout
        while time.time() < deadline and not set(wanted) <= set(self._saved):
            time.sleep(0.1)
        folder = self.frames_dir / "frames"
        kept = []
        for f in self.frames:
            src = folder / f"f{f['frame']:09d}.png"
            if src.is_file():
                name = f"{len(kept):06d}.png"
                src.rename(folder / name)
                kept.append({**f, "file": name})
        for extra in folder.glob("f*.png"):
            extra.unlink()
        self.frames = kept

    # ---- the loop's interface
    def ego_box(self) -> Box:
        st = self._state
        return Box(st["s"], st["e_y"], self.vehicle.length, self.vehicle.width, st["e_psi"])

    def observe(self) -> types.SimpleNamespace:
        self.sensor.now = self.tick_i
        s, lat, epsi = self.locate(self.ego)
        tf = self.ego.get_transform()
        v = self.ego.get_velocity()
        right = tf.get_right_vector()
        fwd = tf.get_forward_vector()
        self._state = {"s": s, "e_y": lat, "e_psi": epsi, "speed": speed_of(self.ego), "vx": v.x * fwd.x + v.y * fwd.y,
                       "vy": -(v.x * right.x + v.y * right.y), "yaw_rate": -math.radians(self.ego.get_angular_velocity().z),
                       "steer_applied": getattr(self, "_steer_applied", 0.0), "throttle": getattr(self, "_throttle", 0.0), "brake": getattr(self, "_brake", 0.0)}
        return observation(self, self.tick_i)

    def state(self) -> dict:
        return self._state

    def apply(self, cmd: dict) -> None:
        accel, steer = float(cmd.get("accel", 0.0)), float(cmd.get("steer_rad", 0.0))
        speed = speed_of(self.ego)
        measured = (speed - self._last_speed) / DT_S
        self._last_speed = speed
        if accel < -0.3:
            throttle, brake = 0.0, max(0.0, min(1.0, -accel / FULL_BRAKE_MPS2))
            self._thr = 0.0
        else:
            self._thr = max(0.0, min(1.0, self._thr + 0.03 * (accel - measured)))
            throttle, brake = self._thr, 0.0
        steer_cmd = max(-1.0, min(1.0, -steer / self.vehicle.max_steer_rad))
        self._steer_applied, self._throttle, self._brake = -steer_cmd * self.vehicle.max_steer_rad, throttle, brake
        self.ego.apply_control(self.carla.VehicleControl(throttle=throttle, brake=brake, steer=steer_cmd))
        self.world.tick()
        self.tick_i += 1
        self._grab(self.tick_i * DT_S)

    def close(self) -> None:
        """Always leaves CARLA empty and asynchronous, whatever happened before (also after a failed build). Safe to call twice."""
        if getattr(self, "_closed", False):
            return
        self._closed = True
        camera = getattr(self, "camera", None)
        try:
            if camera is not None and self._actors:
                for k in range(TAIL_TICKS):
                    self.world.tick()
                    self._grab((self.tick_i + k + 1) * DT_S)
        except Exception:
            pass
        try:
            if camera is not None:
                camera.stop()
            self.finish_frames()
        except Exception:
            pass
        actors, self._actors = list(self._actors), []
        try:
            for a in reversed(actors):
                try:
                    if hasattr(a, "stop"):
                        a.stop()
                except Exception:
                    pass
            if actors:
                try:
                    self.client.apply_batch_sync([self.carla.command.DestroyActor(a.id) for a in actors], False)
                except Exception:
                    for a in actors:
                        try:
                            a.destroy()
                        except Exception:
                            pass
                try:
                    self.world.tick()
                except Exception:
                    pass
        finally:
            try:
                settings = self.world.get_settings()
                settings.synchronous_mode, settings.fixed_delta_seconds = self._before
                self.world.apply_settings(settings)
            except Exception:
                pass


# ---------------------------------------------------------------- load (per repetition)

def gpu_util() -> float | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
        return float(out.stdout.strip().splitlines()[0])
    except Exception:
        return None


class LoadSampler:
    """GPU (nvidia-smi) and CPU (psutil when installed) utilisation every 0.5 s while a repetition runs."""

    def __init__(self) -> None:
        self.gpu, self.cpu, self._stop = [], [], threading.Event()
        try:
            import psutil  # type: ignore

            self._psutil = psutil
            psutil.cpu_percent(None)
        except Exception:
            self._psutil = None
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            g = gpu_util()
            if g is not None:
                self.gpu.append(g)
            if self._psutil is not None:
                self.cpu.append(self._psutil.cpu_percent(None))
            self._stop.wait(0.5)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=3)

    def summary(self) -> dict:
        def stat(xs):
            return {"mean": round(sum(xs) / len(xs), 1), "max": round(max(xs), 1), "n": len(xs)} if xs else None
        return {"gpu_util_pct": stat(self.gpu), "cpu_util_pct": stat(self.cpu)}
