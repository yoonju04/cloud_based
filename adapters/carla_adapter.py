"""CARLA world for the latency bench and the cloud SIL run.

NOT RUN HERE: the development laptop has no CARLA. Written against the
CARLA 0.9.15 Python API for the cloud node; expect to adjust spawn points
and the map on first use.

The scenario is the same AEB case without the lane change: the lead car is
already in the ego lane 12 m ahead at 60 km/h and brakes at 6 m/s^2 at
t=9.7 s. CARLA runs in synchronous mode with a 10 ms step; `apply()` turns
the commanded acceleration back into throttle/brake and ticks the world.

On the cloud node:

    CarlaUE4.sh -RenderOffScreen &
    CLOUD_NODE=aws-g5 py -m evaluation.latency_bench --label cloud --simulator carla --runs 5

If the scenario gives trouble, the module latency can still be measured
under the node's real load: keep CARLA and the logging stack running and
use `--simulator kinematic`; the Perception and Planning processes then
compete with them for the CPU exactly as in the SIL run.
"""

from __future__ import annotations

import math
import os

from autonomy.control import MAX_BRAKE, MAX_DRIVE
from autonomy.interfaces import WorldTruth
from sim_stack.aeb import CUT_IN_DISTANCE_M, EGO_SPEED_MPS, LEAD_DECEL, TRIGGER_S

LENGTH = 4.5


class CarlaWorld:
    simulator = "carla"

    def __init__(self, host: str | None = None, port: int = 2000, town: str | None = None, step_s: float = 0.01):
        import carla  # noqa: WPS433 — only on the CARLA node

        self.carla = carla
        self.client = carla.Client(host or os.getenv("CARLA_HOST", "localhost"), port)
        self.client.set_timeout(30.0)
        self.world = self.client.load_world(town) if town else self.client.get_world()
        settings = self.world.get_settings()
        self._restore = carla.WorldSettings(settings.synchronous_mode, settings.no_rendering_mode, settings.fixed_delta_seconds)
        settings.synchronous_mode = True
        settings.fixed_delta_seconds = step_s
        self.world.apply_settings(settings)
        bp = self.world.get_blueprint_library()
        spawn = self.world.get_map().get_spawn_points()[0]
        wp = self.world.get_map().get_waypoint(spawn.location)
        lead_wp = wp.next(CUT_IN_DISTANCE_M + LENGTH)[0]
        self.ego = self.world.spawn_actor(bp.filter("vehicle.lincoln.mkz_2017")[0], wp.transform)
        lead_tf = lead_wp.transform
        lead_tf.location.z += 0.3
        self.lead = self.world.spawn_actor(bp.filter("vehicle.tesla.model3")[0], lead_tf)
        self.world.tick()
        self._push(self.ego, EGO_SPEED_MPS)
        self._push(self.lead, EGO_SPEED_MPS)
        self.world.tick()
        self.t = 0.0
        self.lead_v = EGO_SPEED_MPS
        self.ego_v_prev = EGO_SPEED_MPS
        self.ego_a = 0.0
        self.collided = False

    def _push(self, actor, speed: float) -> None:
        f = actor.get_transform().get_forward_vector()
        actor.set_target_velocity(self.carla.Vector3D(f.x * speed, f.y * speed, 0.0))

    def truth(self, t: float) -> WorldTruth:
        e, l = self.ego.get_transform(), self.lead.get_transform()
        f = e.get_forward_vector()
        along = (l.location.x - e.location.x) * f.x + (l.location.y - e.location.y) * f.y
        ev, lv = self.ego.get_velocity(), self.lead.get_velocity()
        ego_v, lead_v = math.hypot(ev.x, ev.y), math.hypot(lv.x, lv.y)
        if along - LENGTH <= 0:
            self.collided = True
        # ego_s / lead_s are distances along the ego heading from a moving origin; only their difference is used.
        return WorldTruth(t, 0.0, ego_v, self.ego_a, along, lead_v, True, LENGTH)

    def apply(self, accel: float, dt: float) -> None:
        control = self.carla.VehicleControl()
        if self.collided:
            control.brake = 1.0
        elif accel >= 0:
            control.throttle = min(1.0, accel / MAX_DRIVE)
        else:
            control.brake = min(1.0, -accel / MAX_BRAKE)
        self.ego.apply_control(control)
        if self.t + 1e-9 >= TRIGGER_S:
            self.lead_v = max(0.0, self.lead_v - LEAD_DECEL * dt)
        self._push(self.lead, self.lead_v)
        self.world.tick()
        v = self.ego.get_velocity()
        speed = math.hypot(v.x, v.y)
        self.ego_a = (speed - self.ego_v_prev) / dt
        self.ego_v_prev = speed
        self.t += dt

    def quit_requested(self) -> bool:
        return False

    def hold(self, seconds: float = 0.0) -> None:
        return None

    def close(self) -> None:
        for actor in (self.ego, self.lead):
            actor.destroy()
        self.world.apply_settings(self._restore)
