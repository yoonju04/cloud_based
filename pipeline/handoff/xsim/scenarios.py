"""The two cross-simulator scenarios and the loop that runs a developer's Controller in any world.

curve_evasive  고속 곡선 회피 조향 — 차량 동역학 차이 (운동학 모델 vs CARLA PhysX 타이어)
sensor_race    센서 스레드 경쟁 + 칼날 여유 — 같은 시뮬레이터의 비결정성 (같은 조건 반복 실행 시 판정 불일치율)

Worlds
  python   plain Python, kinematic bicycle, ideal actuators, sensor delivered synchronously (the developer's usual setup)
  esmini   same ego model, esmini hosts the road (OpenDRIVE) and the other car (OpenSCENARIO); needs ESMINI_LIB_PATH
  carla    real CARLA (handoff.xsim.carla_world), run by the test PC runner
  The local package adds what a CARLA run revealed: a fitted dynamic bicycle (curve) or the recorded
  sensor-frame staleness of the failing CARLA run plus a brake model fitted to it (race).
"""

from __future__ import annotations

import json
import types
from dataclasses import dataclass, field
from pathlib import Path

from handoff.xsim.common import DT_S, Box, DynamicEgo, KinematicEgo, Road, Vehicle, clearance, load_controller

HERE = Path(__file__).resolve().parent
KMH = 1 / 3.6


@dataclass(frozen=True)
class XScenario:
    key: str
    title: str
    kind: str  # "dynamics" | "nondeterminism"
    speed_mps: float
    ego_s: float
    obstacle_s: float
    duration_s: float
    value: float  # the swept parameter as shown to people
    value_label: str
    repeats: int = 1  # CARLA repetitions under identical settings
    sensor_range_m: float = 0.0
    road_file: str = ""
    notes: dict = field(default_factory=dict)

    def road(self) -> Road:
        if self.road_file:
            return Road.from_dict(json.loads((HERE / "roads" / self.road_file).read_text(encoding="utf-8"))["road"])
        return Road([0.0] * 301)


def curve_evasive(speed_kmh: float = 80.0) -> XScenario:
    """Right-hand bend of Town04 (R about 74 m), a stopped car in the ego lane 55 m into the bend, free lane on the inside."""
    return XScenario("curve_evasive", "곡선 구간 정지 차량 회피 (차량 동역학 차이)", "dynamics", speed_kmh * KMH, ego_s=110.0, obstacle_s=270.0,
                     duration_s=12.0, value=speed_kmh, value_label="진입 속도 [km/h]", road_file="town04_curve.json")


def sensor_race(speed_kmh: float = 55.5, gap_m: float = 59.8) -> XScenario:
    """Straight road, a stopped car gap_m ahead; the ego must stop in front of it on its sensor. The test team set speed and gap
    so that a controller reacting on the newest sensor frame stops only a few centimetres short (knife-edge margin)."""
    return XScenario("sensor_race", "센서 프레임 경쟁 + 칼날 여유 (같은 조건 반복 시 판정 불일치)", "nondeterminism", speed_kmh * KMH, ego_s=12.0,
                     obstacle_s=12.0 + gap_m, duration_s=9.0, value=speed_kmh, value_label="접근 속도 [km/h]", repeats=20,
                     sensor_range_m=40.0)


BUILDERS = {"curve_evasive": curve_evasive, "sensor_race": sensor_race}
DEFAULT_VALUE = {"curve_evasive": 80.0, "sensor_race": 55.5}
TITLES = {"curve_evasive": "곡선 회피 조향 (동역학 모델 차이)", "sensor_race": "센서 스레드 경쟁 (반복 실행 판정 불일치)"}


def build(key: str, value: float | None = None) -> XScenario:
    return BUILDERS[key]() if value is None else BUILDERS[key](float(value))


def is_xsim(key: str | None) -> bool:
    return key in BUILDERS


# ---------------------------------------------------------------- sensors

@dataclass(frozen=True)
class Measurement:
    frame: int  # tick the measurement belongs to
    distance: float | None  # free distance to the nearest car straight ahead, None when nothing is in range


class SyncSensor:
    """Local worlds: the measurement of this tick is there before the controller runs (single thread)."""

    def __init__(self) -> None:
        self.by_frame: dict[int, Measurement] = {}
        self.frame = -1
        self.now = 0
        self.asked: list[int] = []  # lag (frames) of what latest() returned, per tick

    def put(self, m: Measurement) -> None:
        self.by_frame[m.frame] = m
        self.frame = max(self.frame, m.frame)

    def latest(self) -> Measurement | None:
        m = self.by_frame.get(self.frame)
        self.asked.append(0 if m is None else self.now - m.frame)
        return m

    def for_frame(self, frame: int, timeout: float = 1.0) -> Measurement | None:
        return self.by_frame.get(frame)


class ReplaySensor(SyncSensor):
    """Local package: latest() hands out the frame the controller actually got in the recorded CARLA run (lag per tick).

    Not random: lags[i] is how many frames behind CARLA's sensor callback thread was when the controller read at tick i.
    """

    def __init__(self, lags: list[int]) -> None:
        super().__init__()
        self.lags = lags

    def latest(self) -> Measurement | None:
        lag = self.lags[self.now] if self.now < len(self.lags) else 0
        m = self.by_frame.get(self.now - lag)
        self.asked.append(lag)
        return m


# ---------------------------------------------------------------- local worlds

class LocalWorld:
    """Python (or esmini-hosted) world. ego: KinematicEgo or DynamicEgo."""

    def __init__(self, sc: XScenario, *, ego_model: str = "kinematic", vehicle: Vehicle | None = None, longitudinal: Vehicle | None = None,
                 lags: list[int] | None = None, esmini: bool = False, viewer: bool = False, track: list | None = None,
                 gap0_m: float | None = None) -> None:
        self.sc, self.road = sc, sc.road()
        cls = DynamicEgo if ego_model == "dynamic" else KinematicEgo
        self.ego = cls(self.road, sc.ego_s, 0.0, sc.speed_mps, vehicle, longitudinal, DT_S)
        self.vehicle = self.ego.v
        self.obstacle = Box(sc.obstacle_s, 0.0, 4.8, 2.1)
        self.sensor = ReplaySensor(lags) if lags is not None else SyncSensor()
        self.tick_i, self.collided = 0, False
        self.host = None
        self.track, self.braked = None, False
        what = "esmini" if esmini else "python"
        if esmini:
            from handoff.xsim.esmini_host import EsminiHost

            self.host = EsminiHost(sc, self.road, viewer=viewer)
            self.obstacle.s = self.host.obstacle_s()
        # Replay of a CARLA run: the ego starts where CARLA's did and moves as recorded until the controller brakes.
        self.track, self.braked = track, False
        if track:
            self.ego.vx = track[0][1]
            if gap0_m is not None:
                self.obstacle.s = self.ego.s + gap0_m + (self.vehicle.length + self.obstacle.length) / 2
        if self.host is not None and track and gap0_m is not None:
            self.host.place_obstacle(self.obstacle.s)
        model = {"kinematic": "운동학 자전거 모델", "dynamic": "동역학 자전거 모델(CARLA 실행에서 맞춘 값)"}[ego_model]
        extra = ", CARLA 브레이크 응답 모델" if longitudinal is not None and ego_model != "dynamic" else ""
        self.name = (f"{what} ({model}{extra}" + (", CARLA 제동 전 궤적 재생" if track else "") + (", CARLA 센서 타이밍 재생" if lags is not None else "") + ")")
        self.kind = what

    def ego_box(self) -> Box:
        return Box(self.ego.s, self.ego.e_y, self.vehicle.length, self.vehicle.width, self.ego.e_psi)

    def measure(self) -> None:
        gap = self.obstacle.s - self.ego.s - (self.vehicle.length + self.obstacle.length) / 2
        in_lane = abs(self.obstacle.e_y - self.ego.e_y) < 1.6
        rng = self.sc.sensor_range_m or 999.0
        self.sensor.put(Measurement(self.tick_i, round(gap, 4) if in_lane and 0 <= gap <= rng else None))

    def observe(self) -> types.SimpleNamespace:
        self.sensor.now = self.tick_i
        self.measure()
        return observation(self, self.tick_i)

    def apply(self, cmd: dict) -> None:
        accel = float(cmd.get("accel", 0.0))
        nxt = self.tick_i + 1
        if self.track and not self.braked and accel >= -0.5 and nxt < len(self.track):
            self.ego.s = self.sc.ego_s + self.track[nxt][0]
            self.ego.vx = self.track[nxt][1]
        else:
            self.braked = self.braked or accel < -0.5
            self.ego.step(float(cmd.get("steer_rad", 0.0)), accel)
        if self.host is not None:
            self.host.report(self.ego.s, self.ego.e_y, self.ego.e_psi, self.ego.speed)
        self.tick_i += 1

    def state(self) -> dict:
        return {"s": self.ego.s, "e_y": self.ego.e_y, "e_psi": self.ego.e_psi, "speed": self.ego.speed, "yaw_rate": self.ego.r,
                "vy": self.ego.vy, "steer_applied": self.ego.delta}

    def close(self) -> None:
        if self.host is not None:
            self.host.close()


def observation(world, tick: int) -> types.SimpleNamespace:
    st = world.state()
    ego, ob = world.ego_box(), world.obstacle
    gap = ob.s - ego.s - (ego.length + ob.length) / 2
    road = world.road
    return types.SimpleNamespace(
        t=round(tick * DT_S, 4), frame=tick, dt=DT_S, speed=st["speed"], s=st["s"], e_y=st["e_y"], e_psi=st["e_psi"], yaw_rate=st["yaw_rate"],
        kappa=road.k, lane_width=road.lane_width, evade_side=(-1 if road.k(ob.s) < 0 else 1),
        obstacles=[{"gap": gap, "lateral": ob.e_y - st["e_y"], "speed": 0.0}], sensor=world.sensor)


# ---------------------------------------------------------------- the loop

def run(sc: XScenario, world, source: str, *, seed: int = 0, on_tick=None, code_label: str = "") -> dict:
    """One run of the developer's Controller. Verdict FAIL on contact with the stopped car or on leaving the road."""
    _, ctrl = load_controller(source)
    right, left = world.road.edge()
    result = {"scenario": sc.key, "value": sc.value, "simulator": world.name, "seed": seed, "verdict": "PASS", "contact_s": None,
              "contact_speed_mps": None, "min_gap_m": None, "brake_request_s": None, "phantom_brake": False, "fail_reason": None,
              "first_seen_s": {}, "ticks": [], "notes": dict(getattr(world, "notes", {}) or {}), "code_label": code_label,
              "xsim": {"kind": sc.kind, "title": sc.title, "speed_mps": round(sc.speed_mps, 3), "value_label": sc.value_label,
                       "vehicle": world.vehicle.to_dict() if getattr(world, "vehicle", None) else None}}
    try:
        for tick in range(round(sc.duration_s / DT_S)):
            t = round(tick * DT_S, 4)
            obs = world.observe()
            cmd = ctrl.step(obs) or {}
            accel, steer = float(cmd.get("accel", 0.0)), float(cmd.get("steer_rad", 0.0))
            if accel < -0.5 and result["brake_request_s"] is None:
                result["brake_request_s"] = t
            st = world.state()
            ego = world.ego_box()
            clear = clearance(ego, world.obstacle)
            gap_long = world.obstacle.s - ego.s - (ego.length + world.obstacle.length) / 2
            result["min_gap_m"] = clear if result["min_gap_m"] is None else min(result["min_gap_m"], clear)
            lag = world.sensor.asked[-1] if len(world.sensor.asked) > tick else None
            row = {"t": t, "ego_speed": round(st["speed"], 4), "request": round(accel, 4), "steer_cmd": round(steer, 5),
                   "steer_applied": round(st.get("steer_applied", steer), 5), "s": round(st["s"], 3), "e_y": round(st["e_y"], 4),
                   "e_psi": round(st["e_psi"], 5), "yaw_rate": round(st["yaw_rate"], 5), "vy": round(st.get("vy", 0.0), 4),
                   "clearance": round(clear, 4), "visible": ["Stopped"], "sensor_frame": True,
                   "cars": {"Stopped": {"gap": round(gap_long, 3), "lateral": round(world.obstacle.e_y - st["e_y"], 3), "speed": 0.0}}}
            if lag is not None:
                row["sensor_lag"] = lag
            for k in ("throttle", "brake"):
                if k in st:
                    row[k] = round(st[k], 4)
            result["ticks"].append(row)
            if on_tick is not None:
                on_tick(row)
            hit = clear <= 0.0 or getattr(world, "collided", False)
            half = 0.5 * world.vehicle.width
            off = st["e_y"] < right + half or st["e_y"] > left - half
            if hit or off:
                result["verdict"], result["contact_s"] = "FAIL", t
                result["fail_reason"] = "정지 차량과 충돌" if hit else "도로 이탈 (차로 밖으로 밀려남)"
                before = result["ticks"][-2] if len(result["ticks"]) > 1 else row
                result["contact_speed_mps"] = round(before["ego_speed"], 3)
                break
            if st["speed"] < 0.05 and t > 1.0:
                break
            if st["s"] > world.road.length - 8:
                break
            world.apply({"accel": accel, "steer_rad": steer})
    finally:
        world.close()
    if result["min_gap_m"] is not None:
        result["min_gap_m"] = round(result["min_gap_m"], 4)
    lags = [r.get("sensor_lag") for r in result["ticks"] if r.get("sensor_lag") is not None]
    if lags:
        result["xsim"]["sensor_lags"] = lags
        result["xsim"]["stale_reads"] = sum(1 for x in lags if x > 0)
    result["xsim"]["max_lateral_accel_mps2"] = round(max((abs(r["yaw_rate"] * r["ego_speed"]) for r in result["ticks"]), default=0.0), 3)
    final = result["ticks"][-1] if result["ticks"] else None
    if final and sc.kind == "nondeterminism":
        result["xsim"]["stop_gap_m"] = final["cars"]["Stopped"]["gap"] if final["ego_speed"] < 0.1 else None
    return result


def run_local(key: str, value: float | None, source: str, *, backend: str = "python", ego_model: str = "kinematic", vehicle: dict | None = None,
              longitudinal: dict | None = None, lags: list[int] | None = None, seed: int = 0, viewer: bool = False, code_label: str = "",
              track: list | None = None, gap0_m: float | None = None) -> dict:
    sc = build(key, value)
    world = LocalWorld(sc, ego_model=ego_model, vehicle=Vehicle.from_dict(vehicle) if vehicle else None,
                       longitudinal=Vehicle.from_dict(longitudinal) if longitudinal else None, lags=lags, esmini=backend == "esmini", viewer=viewer,
                       track=track, gap0_m=gap0_m)
    out = run(sc, world, source, seed=seed, code_label=code_label)
    out["realism"] = {"name": "local", "model": ego_model, "replayed_sensor_timing": lags is not None}
    return out


def demo_source(key: str, which: str) -> str:
    return (HERE / "demo" / f"{key}_{which}.py").read_text(encoding="utf-8")
