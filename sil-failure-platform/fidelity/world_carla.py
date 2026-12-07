"""CARLA 0.9.15 world: real actors, ray-traced line of sight, real tyres under braking.

Run three times on CARLA 0.9.15, Town04_Opt, 2026-12-06; the README has the numbers. Run 1:
brakes limited to 5.3 m/s^2 (four wheels of 800 Nm on 1696 kg). Run 2: 18-20 m/s^2 once below
6 m/s, because the default tyres grip at about 2 g. `_fit_car` fixes both: it sizes the brakes
and adjusts the tyres until a full stop has the grip the setup states. Run 3 confirmed it.

* The other cars follow the scenario with target velocities along the lane.
* The ego cruises the same way until the stack asks for braking. From then on it
  is only given brake and steering, and CARLA's tyres and suspension stop it.
* SIL only: a semantic lidar in the ego's grille decides which cars are seen.
  CARLA traces the rays, so a car hidden behind another returns no points.
  There is no detector: a car is reported at its position when the points on it
  cover a quarter of a car's width, the same rule as on esmini.
* Tyre grip is set to a dry road locally and to the wet road in SIL. CARLA's
  `tire_friction` is not a road coefficient, so the grip is measured with a full
  stop before the scenario and the friction adjusted until it fits.
* A collision sensor on the ego decides contact.
"""

from __future__ import annotations

import bisect
import math
import os
import queue

from fidelity.realism import Realism
from fidelity.scenarios import CAR_WIDTH_M, LANE_WIDTH_M, Scenario
from fidelity.world import Car, World

ROUTE_M = 260
SHORT_ROUTE_M = 180  # still longer than any scenario needs before the ego has stopped
EGO_START_M = 12.0
SETTLE_TICKS = 40
MIN_POINTS = 5
VISIBLE_WIDTH_M = CAR_WIDTH_M / 4
GRIP_PER_FRICTION = 5.9  # first guess only: 20/3.5 and 18.2/3.01 m/s^2 in run 2
_ROUTES: dict = {}  # per map, finding one takes seconds
_FRICTION: dict = {}  # per grip, so a sweep calibrates once
MAX_BEND_DEG = 15.0
DRY_G = 0.93  # middle of 0.90-0.96 g on dry asphalt, same study as the wet value
FULL_BRAKE_MPS2 = 12.0  # brakes are sized for this, so the tyres decide how hard the car can stop


class CarlaWorld(World):
    def __init__(self, scenario: Scenario, dt_s: float, realism: Realism, *, carla=None) -> None:
        if carla is None:
            try:
                import carla  # type: ignore
            except ImportError as exc:
                raise ImportError("CARLA Python API not found. Add the 0.9.15 egg or wheel to PYTHONPATH and start CarlaUE4 first.") from exc
        self.carla, self.sc, self.dt, self.realism = carla, scenario, dt_s, realism
        self.t, self.collided, self._braking, self._trim = 0.0, False, False, 0.0
        self._actors: list = []
        self._points: list[dict] = []
        self._lidar_frames: queue.Queue = queue.Queue()
        self._speeds = {o.name: o.speed_mps for o in scenario.others}
        self.client = carla.Client(os.environ.get("CARLA_HOST", "localhost"), int(os.environ.get("CARLA_PORT", "2000")))
        self.client.set_timeout(60.0)
        town = os.environ.get("CARLA_TOWN", "").strip()
        self.world = self.client.get_world()
        if town and town not in self.world.get_map().name:  # loading takes long; a sweep must not repeat it
            self.world = self.client.load_world(town)
        settings = self.world.get_settings()
        self._before = (settings.synchronous_mode, settings.fixed_delta_seconds)
        settings.synchronous_mode, settings.fixed_delta_seconds = True, dt_s
        self.world.apply_settings(settings)
        try:
            self._build()
        except Exception:
            self.close()
            raise

    # ---- setup -----------------------------------------------------------
    def _build(self) -> None:
        carla_map = self.world.get_map()
        if carla_map.name not in _ROUTES:
            _ROUTES[carla_map.name] = find_route(carla_map)
        self.route = _ROUTES[carla_map.name]
        self.xy = [(w.transform.location.x, w.transform.location.y) for w in self.route]
        self.stations = [0.0]
        for (ax, ay), (bx, by) in zip(self.xy, self.xy[1:]):
            self.stations.append(self.stations[-1] + math.hypot(bx - ax, by - ay))
        self.lane_scale = float(self.route[0].lane_width) / LANE_WIDTH_M
        library = self.world.get_blueprint_library()
        self.ego = self._spawn(library.find("vehicle.lincoln.mkz_2017"), EGO_START_M, 0.0)
        self._settle()
        self._fit_car()  # needs an empty road, so before the other cars
        self.others = {}
        for spec in self.sc.others:
            blueprint = library.find("vehicle.tesla.model3")
            self.others[spec.name] = self._spawn(blueprint, EGO_START_M + spec.ahead_m + 5.0, spec.lateral_m)
        self._settle()
        # Spawning used an assumed length. Now the real boxes are known, set exact bumper distances.
        ego_s, _ = self.locate(self.ego)
        for spec in self.sc.others:
            actor = self.others[spec.name]
            s = ego_s + spec.ahead_m + self.ego.bounding_box.extent.x + actor.bounding_box.extent.x
            pose = self.pose(s, spec.lateral_m)
            pose.location.z = actor.get_transform().location.z
            actor.set_transform(pose)
        sensor = self.world.spawn_actor(library.find("sensor.other.collision"), self.carla.Transform(), attach_to=self.ego)
        self._actors.append(sensor)
        sensor.listen(self._on_collision)
        if self.realism.line_of_sight:
            self._add_lidar(library)
        self._drive(self.ego, 0.0, self.sc.ego_speed_mps)
        for spec in self.sc.others:
            self._drive(self.others[spec.name], spec.lateral_m, spec.speed_mps)
        self._tick()
        self._watch()
        self.name = f"carla ({carla_map.name})"

    def _spawn(self, blueprint, s: float, lateral: float):
        pose = self.pose(s, lateral)
        pose.location.z += 0.5
        actor = None
        for _ in range(20):  # a car destroyed by the previous run may need a few ticks to disappear
            actor = self.world.try_spawn_actor(blueprint, pose)
            if actor is not None:
                break
            self.world.tick()
        if actor is None:
            raise RuntimeError("a car could not be spawned: the spot is taken. Reload the map (CARLA_TOWN=Town04) and run again.")
        self._actors.append(actor)
        actor.apply_control(self.carla.VehicleControl(manual_gear_shift=True, gear=0))  # neutral: no engine braking while cruising
        return actor

    def _settle(self) -> None:
        for _ in range(SETTLE_TICKS):
            self.world.tick()

    def _fit_car(self) -> None:
        """Brakes strong enough for the request, tyres with the grip of the stated road."""
        physics = self.ego.get_physics_control()
        before = [(w.max_brake_torque, w.tire_friction, w.radius) for w in physics.wheels]
        goal = (self.realism.friction_g or DRY_G) * 9.81
        tests: list[tuple[float, float, float]] = []
        friction = _FRICTION.get(goal, goal / GRIP_PER_FRICTION)
        for _ in range(1 if goal in _FRICTION else 8):
            self._set_tyres(friction)
            fast, slow = self._full_stop()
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
        self.notes = {"mass_kg": physics.mass, "wheels_before_torque_friction_radius": before, "grip_goal": round(goal, 2),
                      "grip_tests_friction_fast_slow": tests, "tire_friction": best[0]}
        if abs(best[2] - goal) > 0.1 * goal or best[1] < 7.0:
            print(f"  WARNING tyres: wanted {goal:.1f} m/s^2, got {best[2]:.1f} below 6 m/s and {best[1]:.1f} above. Tests: {tests}", flush=True)

    def _set_tyres(self, friction: float) -> None:
        physics = self.ego.get_physics_control()
        wheels = list(physics.wheels)
        for wheel in wheels:
            radius_m = wheel.radius / 100.0  # CARLA 0.9 gives centimetres
            wheel.max_brake_torque = max(wheel.max_brake_torque, physics.mass * FULL_BRAKE_MPS2 * radius_m / len(wheels))
            wheel.tire_friction = friction
        physics.wheels = wheels
        self.ego.apply_physics_control(physics)
        self.world.tick()

    def _full_stop(self) -> tuple[float, float]:
        """Mean deceleration above and below 6 m/s with the pedal down, then back to the start."""
        for _ in range(8):
            self._drive(self.ego, 0.0, self.sc.ego_speed_mps)
            self.world.tick()
        speeds = [speed_of(self.ego)]
        while speeds[-1] > 0.5 and len(speeds) < 400:
            self.ego.apply_control(self.carla.VehicleControl(brake=1.0, manual_gear_shift=True, gear=0))
            self.world.tick()
            speeds.append(speed_of(self.ego))

        def mean(high: float, low: float) -> float:
            part = [v for v in speeds if low <= v <= high]
            return (part[0] - part[-1]) / ((len(part) - 1) * self.dt) if len(part) > 1 else 99.0

        result = mean(15.0, 6.5), mean(5.5, 1.0)
        self.ego.apply_control(self.carla.VehicleControl(manual_gear_shift=True, gear=0))
        self.ego.set_target_velocity(self.carla.Vector3D())
        self.ego.set_target_angular_velocity(self.carla.Vector3D())
        start = self.pose(EGO_START_M, 0.0)
        start.location.z = self.ego.get_transform().location.z + 0.05
        self.ego.set_transform(start)
        for _ in range(10):
            self.world.tick()
        return result

    def _add_lidar(self, library) -> None:
        blueprint = library.find("sensor.lidar.ray_cast_semantic")
        for key, value in {"channels": "16", "range": "120", "rotation_frequency": str(self.realism.lidar_hz), "points_per_second": "160000",
                           "upper_fov": "4", "lower_fov": "-4"}.items():
            blueprint.set_attribute(key, value)
        front = self.ego.bounding_box.location.x + self.ego.bounding_box.extent.x + 0.1
        lidar = self.world.spawn_actor(blueprint, self.carla.Transform(self.carla.Location(x=front, z=0.6)), attach_to=self.ego)
        self._actors.append(lidar)
        lidar.listen(self._on_lidar)

    def _on_collision(self, event) -> None:
        if event.other_actor.id in {a.id for a in self.others.values()}:
            self.collided = True

    def _on_lidar(self, scan) -> None:
        sideways: dict[int, list[float]] = {}
        for hit in scan:
            if hit.object_idx:
                sideways.setdefault(hit.object_idx, []).append(hit.point.y)
        self._lidar_frames.put(sideways)

    # ---- road geometry ---------------------------------------------------
    def pose(self, s: float, lateral: float):
        """Pose on the route at `s`, `lateral` metres (scenario lanes) to the left."""
        i = min(max(bisect.bisect_right(self.stations, s) - 1, 0), len(self.route) - 2)
        a, b = self.route[i].transform, self.route[i + 1].transform
        u = (s - self.stations[i]) / (self.stations[i + 1] - self.stations[i])
        yaw = a.rotation.yaw + u * wrap(b.rotation.yaw - a.rotation.yaw)
        h, left = math.radians(yaw), lateral * self.lane_scale
        # CARLA is left-handed: left of the heading is (sin h, -cos h).
        return self.carla.Transform(
            self.carla.Location(x=a.location.x + u * (b.location.x - a.location.x) + left * math.sin(h),
                                y=a.location.y + u * (b.location.y - a.location.y) - left * math.cos(h),
                                z=a.location.z + u * (b.location.z - a.location.z)),
            self.carla.Rotation(yaw=yaw))

    def locate(self, actor) -> tuple[float, float]:
        """Distance along the route and metres left of the ego lane centre, of the actor's box centre."""
        tf = actor.get_transform()
        h, off = math.radians(tf.rotation.yaw), actor.bounding_box.location.x
        px, py = tf.location.x + off * math.cos(h), tf.location.y + off * math.sin(h)
        best = None
        for i in range(len(self.route) - 1):
            (ax, ay), (bx, by) = self.xy[i], self.xy[i + 1]
            dx, dy = bx - ax, by - ay
            length2 = dx * dx + dy * dy
            u = ((px - ax) * dx + (py - ay) * dy) / length2
            u = min(1.0, max(0.0, u))
            ex, ey = px - (ax + u * dx), py - (ay + u * dy)
            if best is None or ex * ex + ey * ey < best[0]:
                length = math.sqrt(length2)
                best = (ex * ex + ey * ey, self.stations[i] + u * length, (dy * ex - dx * ey) / length)
        return best[1], best[2] / self.lane_scale

    # ---- motion ----------------------------------------------------------
    def _drive(self, actor, lateral_next: float, speed: float) -> None:
        """Velocity and yaw rate that take the car to its next place on the route in one tick."""
        s, lateral = self.locate(actor)
        target, now = self.pose(s + speed * self.dt, lateral_next), actor.get_transform()
        h = math.radians(target.rotation.yaw)
        left_speed = max(-4.0, min(4.0, (lateral_next - lateral) * self.lane_scale / self.dt))
        actor.set_target_velocity(self.carla.Vector3D(x=speed * math.cos(h) + left_speed * math.sin(h),
                                                      y=speed * math.sin(h) - left_speed * math.cos(h), z=actor.get_velocity().z))
        actor.set_target_angular_velocity(self.carla.Vector3D(z=max(-60.0, min(60.0, wrap(target.rotation.yaw - now.rotation.yaw) / self.dt))))

    def _brake(self, accel: float) -> None:
        """Brake pedal and steering only. The trim closes the gap between the assumed and the real brake."""
        speed = speed_of(self.ego)
        measured = (speed - self._last_speed) / self.dt
        self._last_speed = speed
        if abs(accel - self._last_request) < 1e-3:  # not while pressure is still building up
            self._trim = max(-0.4, min(0.4, self._trim + 0.01 * (measured - accel)))
        self._last_request = accel
        pedal = max(0.0, min(1.0, -accel / FULL_BRAKE_MPS2 + self._trim)) if accel < -0.01 else 0.0
        s, _ = self.locate(self.ego)
        ahead, now = self.pose(s + 8.0, 0.0), self.ego.get_transform()
        bearing = math.degrees(math.atan2(ahead.location.y - now.location.y, ahead.location.x - now.location.x))
        alpha = math.radians(wrap(bearing - now.rotation.yaw))
        steer = math.atan2(2 * 2.85 * math.sin(alpha), 8.0) / math.radians(70.0)  # pure pursuit; CARLA steer is right positive
        self.ego.apply_control(self.carla.VehicleControl(brake=pedal, steer=max(-1.0, min(1.0, steer)), manual_gear_shift=True, gear=0))

    def step(self, accel: float) -> None:
        if accel < -0.01 and not self._braking:
            self._braking, self._last_speed, self._last_request = True, speed_of(self.ego), 0.0
        if self._braking:
            self._brake(accel)
        else:
            self._drive(self.ego, 0.0, self.sc.ego_speed_mps)
        for spec in self.sc.others:
            self._speeds[spec.name] = spec.speed_after(self._speeds[spec.name], self.t, self.dt)
            self._drive(self.others[spec.name], spec.lateral_at(self.t + self.dt), self._speeds[spec.name])
        self._tick()
        self.t += self.dt
        self._watch()

    def _tick(self) -> None:
        self.world.tick()
        if self.realism.line_of_sight:
            self._points.append(self._lidar_frames.get(timeout=10.0))
            # One turn of the lidar spans several ticks.
            turn = round(1.0 / (self.realism.lidar_hz * self.dt))
            self._points = self._points[-turn:]

    def _watch(self) -> None:
        tf = self.ego.get_transform()
        h = math.radians(tf.rotation.yaw)
        self.world.get_spectator().set_transform(self.carla.Transform(
            self.carla.Location(x=tf.location.x - 14 * math.cos(h), y=tf.location.y - 14 * math.sin(h), z=tf.location.z + 8),
            self.carla.Rotation(pitch=-20, yaw=tf.rotation.yaw)))

    # ---- what the runner reads ------------------------------------------
    def _car(self, actor) -> Car:
        s, lateral = self.locate(actor)
        return Car(s, lateral, speed_of(actor), length=2 * actor.bounding_box.extent.x, width=2 * actor.bounding_box.extent.y)

    def cars(self):
        return self._car(self.ego), {name: self._car(actor) for name, actor in self.others.items()}

    def visible(self, realism: Realism) -> set[str]:
        if not realism.line_of_sight:
            return set(self.others)
        seen = set()
        for name, actor in self.others.items():
            ys = [y for frame in self._points for y in frame.get(actor.id, ())]
            if len(ys) >= MIN_POINTS and max(ys) - min(ys) >= VISIBLE_WIDTH_M:
                seen.add(name)
        return seen

    def close(self) -> None:
        had_actors = bool(self._actors)
        for actor in reversed(self._actors):
            try:
                if hasattr(actor, "stop"):
                    actor.stop()
                actor.destroy()
            except RuntimeError:
                pass
        self._actors = []
        if had_actors:
            self.world.tick()  # in synchronous mode actors only disappear on a tick
        settings = self.world.get_settings()
        settings.synchronous_mode, settings.fixed_delta_seconds = self._before
        self.world.apply_settings(settings)


def speed_of(actor) -> float:
    v = actor.get_velocity()
    return math.hypot(v.x, v.y)


def wrap(degrees: float) -> float:
    return (degrees + 180.0) % 360.0 - 180.0


def find_route(carla_map) -> list:
    """The straightest stretch without junctions and with a same-direction left lane, one waypoint per metre.

    Straight matters: around a bend the ego can see past the car ahead. Starts are taken
    every 20 m of every lane: on Town04_Opt no spawn point has ROUTE_M of such road after it.
    """
    starts = [carla_map.get_waypoint(p.location) for p in carla_map.get_spawn_points()] + list(carla_map.generate_waypoints(20.0))
    for length in (ROUTE_M, SHORT_ROUTE_M):
        best, best_bend = None, MAX_BEND_DEG
        for waypoint in starts:
            route, bend = [], 0.0
            yaw = waypoint.transform.rotation.yaw
            while waypoint is not None and not waypoint.is_junction and len(route) < length and bend < best_bend:
                left = waypoint.get_left_lane()
                if left is None or str(left.lane_type) != "Driving" or left.lane_id * waypoint.lane_id <= 0:
                    break
                route.append(waypoint)
                bend = max(bend, abs(wrap(waypoint.transform.rotation.yaw - yaw)))
                following = waypoint.next(1.0)
                waypoint = following[0] if following else None
            if len(route) == length and bend < best_bend:
                best, best_bend = route, bend
        if best is not None:
            return best
    raise RuntimeError(f"{carla_map.name} has no nearly straight {SHORT_ROUTE_M} m stretch with a left lane. Set CARLA_TOWN=Town04 and run again.")
