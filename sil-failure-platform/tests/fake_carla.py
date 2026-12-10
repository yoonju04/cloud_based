"""Just enough of CARLA to run fidelity/world_carla.py without a server. Kinematic, flat, one curved road."""

from __future__ import annotations

import math
from types import SimpleNamespace as NS

from fidelity.world import Car, in_sight

R = 1500.0


def GRIP(friction):
    """Sliding grip. Tests replace this: nobody knows the real curve."""
    return 5.9 * friction


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


Location = Vector3D = Vec


class Rotation:
    def __init__(self, pitch=0.0, yaw=0.0, roll=0.0):
        self.pitch, self.yaw, self.roll = pitch, yaw, roll


class Transform:
    def __init__(self, location=None, rotation=None):
        self.location, self.rotation = location or Vec(), rotation or Rotation()


class VehicleControl:
    def __init__(self, throttle=0.0, steer=0.0, brake=0.0, manual_gear_shift=False, gear=0):
        self.throttle, self.steer, self.brake = throttle, steer, brake


class Waypoint:
    """Right-hand bend in CARLA's left-handed frame: yaw grows, +y is right."""

    is_junction, lane_width, lane_type = False, 3.5, "Driving"

    def __init__(self, s, lane_id=-2):
        a = s / R
        self.s, self.lane_id = s, lane_id
        self.transform = Transform(Vec(R * math.sin(a), R * (1 - math.cos(a)), 0.0), Rotation(yaw=math.degrees(a)))

    def get_left_lane(self):
        return Waypoint(self.s, -1)

    def next(self, d):
        return [Waypoint(self.s + d, self.lane_id)]


class Actor:
    count = 100

    def __init__(self, world, kind, tf, parent=None):
        Actor.count += 1
        self.id, self.world, self.kind, self.tf, self.parent = Actor.count, world, kind, tf, parent
        self.v, self.w, self.control, self.alive, self.present = Vec(), 0.0, VehicleControl(), True, True
        self.bounding_box = NS(extent=Vec(2.25, 0.9, 0.75), location=Vec(0.0, 0.0, 0.75))
        self.physics = NS(mass=1800.0, wheels=[NS(tire_friction=3.5, max_brake_torque=800.0, radius=35.5) for _ in range(4)])
        self.callback = None

    def get_transform(self):
        return Transform(Vec(self.tf.location.x, self.tf.location.y, self.tf.location.z), Rotation(yaw=self.tf.rotation.yaw))

    def set_transform(self, tf):
        self.tf = tf

    def get_velocity(self):
        return self.v

    def set_target_velocity(self, v):
        self.v = v

    def set_target_angular_velocity(self, w):
        self.w = w.z

    def apply_control(self, c):
        self.control = c

    def get_physics_control(self):
        return self.physics

    def apply_physics_control(self, p):
        self.physics = p

    def listen(self, callback):
        self.callback = callback

    def destroy(self):
        self.alive = False

    def move(self, dt):
        if self.control.brake > 0 or self.control.steer:
            speed = math.hypot(self.v.x, self.v.y)
            torque = sum(w.max_brake_torque for w in self.physics.wheels)
            wanted = torque * self.control.brake / (self.physics.mass * 0.355)
            grip = GRIP(self.physics.wheels[0].tire_friction)
            if 0 < speed < 6.0 and self.control.brake > 0:
                wanted = grip  # wheels lock at low speed, as in the second real run
            speed = max(0.0, speed - min(wanted, grip) * dt)
            self.w = math.degrees(speed * math.tan(self.control.steer * math.radians(70)) / 2.85)
            h = math.radians(self.tf.rotation.yaw + self.w * dt)
            self.v = Vec(speed * math.cos(h), speed * math.sin(h))
        self.tf = Transform(Vec(self.tf.location.x + self.v.x * dt, self.tf.location.y + self.v.y * dt, self.tf.location.z),
                            Rotation(yaw=self.tf.rotation.yaw + self.w * dt))

    def box(self):
        return Car(0, 0, 0, self.tf.location.x, self.tf.location.y, math.radians(self.tf.rotation.yaw))


class Sensor(Actor):
    def stop(self):
        self.callback = None


class World:
    def __init__(self):
        self.settings, self.actors, self.ticks = NS(synchronous_mode=False, fixed_delta_seconds=None), [], 0
        self.spectator = Actor(self, "spectator", Transform())

    def get_settings(self):
        return NS(**vars(self.settings))

    def apply_settings(self, s):
        self.settings = NS(**vars(s))

    def get_map(self):
        return NS(name="FakeTown", get_spawn_points=lambda: [Transform()], get_waypoint=lambda loc: Waypoint(0.0),
                  generate_waypoints=lambda d: [Waypoint(0.0)])

    def get_blueprint_library(self):
        return NS(find=lambda kind: NS(id=kind, set_attribute=lambda k, v: None))

    def get_spectator(self):
        return self.spectator

    def try_spawn_actor(self, bp, tf):
        # Like the server: a destroyed car still blocks its spot until the next tick.
        blocked = any(a.kind.startswith("vehicle") and a.present and math.hypot(a.tf.location.x - tf.location.x, a.tf.location.y - tf.location.y) < 4 for a in self.actors)
        return None if blocked else self.spawn_actor(bp, tf)

    def spawn_actor(self, bp, tf, attach_to=None):
        actor = (Sensor if bp.id.startswith("sensor") else Actor)(self, bp.id, tf, attach_to)
        self.actors.append(actor)
        return actor

    def tick(self):
        self.ticks += 1
        for a in self.actors:
            a.present = a.alive
        cars = [a for a in self.actors if a.alive and a.kind.startswith("vehicle")]
        for car in cars:
            car.move(self.settings.fixed_delta_seconds)
        for sensor in [a for a in self.actors if a.alive and a.callback]:
            ego = sensor.parent
            rest = [c for c in cars if c is not ego]
            if "collision" in sensor.kind:
                for c in rest:
                    if math.hypot(c.tf.location.x - ego.tf.location.x, c.tf.location.y - ego.tf.location.y) < 4.5 and \
                            abs(_side(ego, c)) < 1.8:
                        sensor.callback(NS(other_actor=c))
            else:
                boxes = {c.id: c.box() for c in rest}
                seen = [i for i, b in boxes.items() if in_sight(ego.box(), b, list(boxes.values()))]
                sensor.callback([NS(object_idx=i, point=Vec(30.0, y, 0.0)) for i in seen for y in (-0.8, 0.0, 0.8)] + [NS(object_idx=0, point=Vec())])


def _side(a, b):
    h = math.radians(a.tf.rotation.yaw)
    dx, dy = b.tf.location.x - a.tf.location.x, b.tf.location.y - a.tf.location.y
    return -dx * math.sin(h) + dy * math.cos(h)


class Client:
    shared = None

    def __init__(self, host, port):
        Client.shared = Client.shared or World()  # one server, many runs

    def set_timeout(self, s):
        pass

    def get_world(self):
        return Client.shared
