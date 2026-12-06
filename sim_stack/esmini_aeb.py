"""AEB cut-in #137 on esmini, closed loop.

esmini moves the lead car from an OpenSCENARIO storyboard: it cuts into the
ego lane 12 m ahead at t=9.7 s and brakes at 6 m/s^2. The ego car is under
an ExternalController, so this module drives it: perception reads the lead
from esmini with the sensor delay, the planning function under test picks a
target deceleration, and the result is written back to esmini every step.

The same run serves both sides of the handoff:

* the SIL side (the "cloud" run) runs it headless and builds the capsule;
* the engineer who receives the capsule runs it again on a laptop, headless
  to check the failure time or with the esmini window to watch it.

    py -m sim_stack.esmini_aeb --play                      # 버그 판단, 창으로
    py -m sim_stack.esmini_aeb --play --planning reference  # 참조 판단
    py -m sim_stack.esmini_aeb --json out.json             # 헤드리스, 로그 저장

It needs the esmini release folder (ESMINI_HOME or --esmini). Without it
the backend keeps using the kinematic stand-in in `sim_stack.aeb`.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from sim_stack import aeb
from sim_stack.aeb import (
    CUT_IN_DISTANCE_M,
    DT,
    EGO_SPEED_MPS,
    LEAD_DECEL,
    SENSOR_DELAY_S,
    T_END,
    TRIGGER_S,
    GeneratedLog,
    planning_buggy,
    planning_reference,
    required_decel,
    sensor_delay_ms,
)

STEP_S = 0.02
LANE_CHANGE_S = 1.5
EGO_START_S = 50.0
EGO_LANE = -3
LEAD_LANE = -2
VEHICLE_LENGTH = 4.5
VEHICLE_WIDTH = 1.9
SAME_LANE_T = 2.0
PLANNING = {"buggy": planning_buggy, "reference": planning_reference}


def esmini_home(explicit: str | os.PathLike | None = None) -> Path | None:
    for candidate in (explicit, os.getenv("ESMINI_HOME")):
        if candidate and (Path(candidate) / "bin").is_dir():
            return Path(candidate)
    return None


def esmini_version(home: Path) -> str:
    path = home / "version.txt"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("ESMINI_GIT_TAG="):
                return line.split("=", 1)[1].strip('"')
    return "esmini"


def scenario_xosc(*, cut_in_distance_m: float = CUT_IN_DISTANCE_M) -> str:
    """The OpenSCENARIO file that travels in the capsule."""
    lead_s = EGO_START_S + cut_in_distance_m + VEHICLE_LENGTH
    lane_change_at = TRIGGER_S - LANE_CHANGE_S
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSCENARIO>
  <FileHeader revMajor="1" revMinor="2" date="2026-12-05T00:00:00" author="sim_stack.esmini_aeb"
              description="{aeb.SCENARIO_ID} {aeb.REQUIREMENT_ID}: lead cuts in {cut_in_distance_m} m ahead at {TRIGGER_S}s and brakes {LEAD_DECEL} m/s2. Ego is driven externally by the planning under test."/>
  <ParameterDeclarations/>
  <CatalogLocations/>
  <RoadNetwork>
    <LogicFile filepath="e6mini.xodr"/>
    <SceneGraphFile filepath="e6mini.osgb"/>
  </RoadNetwork>
  <Entities>
{_vehicle("Ego", "car_white.osgb", external=True)}
{_vehicle("Lead", "car_red.osgb", external=False)}
  </Entities>
  <Storyboard>
    <Init>
      <Actions>
        <Private entityRef="Ego">
          <PrivateAction><TeleportAction><Position><LanePosition roadId="0" laneId="{EGO_LANE}" offset="0" s="{EGO_START_S}"/></Position></TeleportAction></PrivateAction>
          <PrivateAction><ActivateControllerAction longitudinal="true" lateral="true"/></PrivateAction>
        </Private>
        <Private entityRef="Lead">
          <PrivateAction><TeleportAction><Position><LanePosition roadId="0" laneId="{LEAD_LANE}" offset="0" s="{lead_s:.3f}"/></Position></TeleportAction></PrivateAction>
          <PrivateAction><LongitudinalAction><SpeedAction>
            <SpeedActionDynamics dynamicsShape="step" value="0" dynamicsDimension="time"/>
            <SpeedActionTarget><AbsoluteTargetSpeed value="{EGO_SPEED_MPS:.4f}"/></SpeedActionTarget>
          </SpeedAction></LongitudinalAction></PrivateAction>
        </Private>
      </Actions>
    </Init>
    <Story name="cut_in">
      <Act name="cut_in">
        <ManeuverGroup name="lead" maximumExecutionCount="1">
          <Actors selectTriggeringEntities="false"><EntityRef entityRef="Lead"/></Actors>
          <Maneuver name="cut_in_and_brake">
            <Event name="cut_in" priority="override" maximumExecutionCount="1">
              <Action name="lane_change">
                <PrivateAction><LateralAction><LaneChangeAction>
                  <LaneChangeActionDynamics dynamicsShape="sinusoidal" value="{LANE_CHANGE_S}" dynamicsDimension="time"/>
                  <LaneChangeTarget><AbsoluteTargetLane value="{EGO_LANE}"/></LaneChangeTarget>
                </LaneChangeAction></LateralAction></PrivateAction>
              </Action>
              {_at(lane_change_at, "cut_in_start")}
            </Event>
            <Event name="hard_brake" priority="parallel" maximumExecutionCount="1">
              <Action name="brake">
                <PrivateAction><LongitudinalAction><SpeedAction>
                  <SpeedActionDynamics dynamicsShape="linear" value="{LEAD_DECEL}" dynamicsDimension="rate"/>
                  <SpeedActionTarget><AbsoluteTargetSpeed value="0"/></SpeedActionTarget>
                </SpeedAction></LongitudinalAction></PrivateAction>
              </Action>
              {_at(TRIGGER_S - STEP_S / 2, "brake_start")}
            </Event>
          </Maneuver>
        </ManeuverGroup>
        <StartTrigger>{_cond(0.0, "act_start", "greaterOrEqual")}</StartTrigger>
      </Act>
    </Story>
    <StopTrigger>{_cond(T_END + 0.5, "end", "greaterThan")}</StopTrigger>
  </Storyboard>
</OpenSCENARIO>
"""


def _vehicle(name: str, model: str, *, external: bool) -> str:
    controller = """
      <ObjectController><Controller name="planning_under_test">
        <Properties><Property name="esminiController" value="ExternalController"/></Properties>
      </Controller></ObjectController>""" if external else ""
    return f"""    <ScenarioObject name="{name}">
      <Vehicle name="{name.lower()}" vehicleCategory="car" model3d="{model}">
        <ParameterDeclarations/>
        <BoundingBox><Center x="1.4" y="0" z="0.75"/><Dimensions width="{VEHICLE_WIDTH}" length="{VEHICLE_LENGTH}" height="1.5"/></BoundingBox>
        <Performance maxSpeed="70" maxAcceleration="10" maxDeceleration="10"/>
        <Axles>
          <FrontAxle maxSteering="0.5" wheelDiameter="0.7" trackWidth="1.6" positionX="2.8" positionZ="0.35"/>
          <RearAxle maxSteering="0" wheelDiameter="0.7" trackWidth="1.6" positionX="0" positionZ="0.35"/>
        </Axles>
        <Properties/>
      </Vehicle>{controller}
    </ScenarioObject>"""


def _cond(value: float, name: str, rule: str) -> str:
    return (f'<ConditionGroup><Condition name="{name}" delay="0" conditionEdge="none">'
            f'<ByValueCondition><SimulationTimeCondition value="{value:.3f}" rule="{rule}"/></ByValueCondition>'
            f"</Condition></ConditionGroup>")


def _at(t: float, name: str) -> str:
    return f"<StartTrigger>{_cond(t, name, 'greaterThan')}</StartTrigger>"


def write_scenario(folder: Path, home: Path, *, cut_in_distance_m: float = CUT_IN_DISTANCE_M) -> Path:
    """Write the capsule's scenario folder: the .xosc and the road it names."""
    folder.mkdir(parents=True, exist_ok=True)
    xosc = folder / "aeb_cutin_137.xosc"
    xosc.write_text(scenario_xosc(cut_in_distance_m=cut_in_distance_m), encoding="utf-8")
    road = home / "resources" / "xodr" / "e6mini.xodr"
    (folder / "e6mini.xodr").write_bytes(road.read_bytes())
    return xosc


class _State(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_int), ("model_id", ctypes.c_int), ("ctrl_type", ctypes.c_int),
        ("timestamp", ctypes.c_double), ("x", ctypes.c_double), ("y", ctypes.c_double), ("z", ctypes.c_double),
        ("h", ctypes.c_double), ("p", ctypes.c_double), ("r", ctypes.c_double),
        ("roadId", ctypes.c_uint32), ("junctionId", ctypes.c_uint32), ("t", ctypes.c_double),
        ("laneId", ctypes.c_int), ("laneOffset", ctypes.c_double), ("s", ctypes.c_double), ("speed", ctypes.c_double),
        ("centerOffsetX", ctypes.c_double), ("centerOffsetY", ctypes.c_double), ("centerOffsetZ", ctypes.c_double),
        ("width", ctypes.c_double), ("length", ctypes.c_double), ("height", ctypes.c_double),
        ("objectType", ctypes.c_int), ("objectCategory", ctypes.c_int),
        ("wheel_angle", ctypes.c_double), ("wheel_rot", ctypes.c_double), ("visibilityMask", ctypes.c_int),
    ]


def _load(home: Path):
    name = {"win32": "esminiLib.dll", "darwin": "libesminiLib.dylib"}.get(sys.platform, "libesminiLib.so")
    if sys.platform == "win32":
        os.add_dll_directory(str(home / "bin"))
    lib = ctypes.CDLL(str(home / "bin" / name))
    lib.SE_Init.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.SE_StepDT.argtypes = [ctypes.c_double]
    lib.SE_GetObjectState.argtypes = [ctypes.c_int, ctypes.POINTER(_State)]
    lib.SE_ReportObjectRoadPos.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_int, ctypes.c_double, ctypes.c_double]
    lib.SE_ReportObjectSpeed.argtypes = [ctypes.c_int, ctypes.c_double]
    lib.SE_GetIdByName.argtypes = [ctypes.c_char_p]
    lib.SE_AddPath.argtypes = [ctypes.c_char_p]
    lib.SE_SetLogFilePath.argtypes = [ctypes.c_char_p]
    lib.SE_SetOption.argtypes = [ctypes.c_char_p]
    lib.SE_SetWindowPosAndSize.argtypes = [ctypes.c_int] * 4
    return lib


def run(*, planning: str = "buggy", home: Path | None = None, viewer: bool = False,
        cut_in_distance_m: float = CUT_IN_DISTANCE_M, scenario_dir: Path | None = None) -> GeneratedLog:
    """Run the cut-in closed loop and emit the same channels as `sim_stack.aeb`."""
    home = esmini_home(home)
    if home is None:
        raise FileNotFoundError("esmini 폴더를 못 찾았다. ESMINI_HOME을 esmini 릴리스 폴더로 둔다.")
    planning_fn = PLANNING[planning]
    work = Path(scenario_dir) if scenario_dir else Path(tempfile.mkdtemp(prefix="esmini_aeb_"))
    xosc = write_scenario(work, home, cut_in_distance_m=cut_in_distance_m)
    lib = _load(home)
    lib.SE_AddPath(str(home / "resources" / "models").encode())
    lib.SE_SetLogFilePath(str(work / "esmini.log").encode())
    if not viewer:
        lib.SE_SetOption(b"disable_stdout")
    else:
        lib.SE_SetWindowPosAndSize(60, 60, 1280, 720)
    if lib.SE_Init(str(xosc).encode(), 0, 1 if viewer else 0, 0, 0) != 0:
        raise RuntimeError(f"esmini가 시나리오를 열지 못했다. {work / 'esmini.log'} 확인")
    try:
        return _loop(lib, planning_fn, planning, viewer, home, cut_in_distance_m)
    finally:
        lib.SE_Close()


def _loop(lib, planning_fn, planning: str, viewer: bool, home: Path, cut_in_distance_m: float) -> GeneratedLog:
    ego_id, lead_id = lib.SE_GetIdByName(b"Ego"), lib.SE_GetIdByName(b"Lead")
    ego, lead = _State(), _State()
    lib.SE_GetObjectState(ego_id, ctypes.byref(ego))
    ego_s, ego_v = ego.s, EGO_SPEED_MPS
    history: list[tuple[float, float | None, float]] = []  # t, gap in lane, lead speed
    messages: list[dict] = []
    applied = 0.0
    collided = False
    collision_t: float | None = None
    per_tick = int(round(DT / STEP_S))
    steps = int(round(T_END / STEP_S))
    wall = time.perf_counter()
    for step in range(steps + 1):
        t = round(step * STEP_S, 4)
        lib.SE_GetObjectState(lead_id, ctypes.byref(lead))
        in_lane = abs(lead.t - ego.t) < SAME_LANE_T
        gap = (lead.s - ego_s) - VEHICLE_LENGTH if in_lane else None
        if gap is not None and gap <= 0 and not collided:
            collided, collision_t = True, t
        history.append((t, gap, lead.speed))
        if step % per_tick == 0:
            tick = round(step * STEP_S, 3)
            perceived_gap, perceived_decel, perceived_speed = _perceive(history, tick)
            planned = float(planning_fn(perceived_gap if perceived_gap is not None else 1e9, perceived_decel))
            applied = 0.0 if collided else planned
            true_decel = LEAD_DECEL if _braking(history) and not collided else 0.0
            _emit_tick(messages, tick, gap=0.0 if collided else gap, ego_v=ego_v, lead_v=lead.speed,
                       true_decel=true_decel, planned=planned, applied=applied, collided=collided,
                       perceived=(perceived_gap, perceived_decel, perceived_speed), cut_in=lead.laneId == EGO_LANE or in_lane)
        if collided:
            ego_v = 0.0
        else:
            ego_v = max(0.0, ego_v - applied * STEP_S)
            ego_s += ego_v * STEP_S
        lib.SE_ReportObjectRoadPos(ego_id, 0, EGO_LANE, 0.0, ego_s)
        lib.SE_ReportObjectSpeed(ego_id, ego_v)
        lib.SE_StepDT(STEP_S)
        lib.SE_GetObjectState(ego_id, ctypes.byref(ego))
        if viewer:
            if lib.SE_GetQuitFlag():
                break
            wall += STEP_S
            time.sleep(max(0.0, wall - time.perf_counter()))
    if viewer and collided:
        _hold(lib)
    manifest = _manifest(planning, home, cut_in_distance_m)
    return GeneratedLog(messages=messages, failure_time_s=_tick(collision_t), duration_s=T_END,
                        channels=_channels(), manifest=manifest)


def _hold(lib, seconds: float = 3.0) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end and not lib.SE_GetQuitFlag():
        lib.SE_StepDT(0.0)
        time.sleep(0.05)


def _tick(t: float | None) -> float | None:
    if t is None:
        return None
    ticks = -(-t // DT)  # first log tick at or after the contact
    return round(ticks * DT, 3)


def _braking(history) -> bool:
    if len(history) < 2:
        return False
    return history[-2][2] - history[-1][2] > LEAD_DECEL * STEP_S * 0.5


def _perceive(history, t: float):
    """The sensor sees the world SENSOR_DELAY_S late."""
    target = t - SENSOR_DELAY_S
    past = [row for row in history if row[0] <= target + 1e-9]
    if not past:
        row = history[-1]
        return row[1], 0.0, row[2]
    _, gap, speed = past[-1]
    window = [row for row in past if row[0] >= past[-1][0] - DT - 1e-9]
    decel = 0.0
    if len(window) >= 2 and window[-1][0] > window[0][0]:
        decel = (window[0][2] - window[-1][2]) / (window[-1][0] - window[0][0])
    return gap, round(max(0.0, decel), 1), speed


def _emit_tick(messages, t, *, gap, ego_v, lead_v, true_decel, planned, applied, collided, perceived, cut_in) -> None:
    perceived_gap, perceived_decel, perceived_speed = perceived
    distance = gap if gap is not None else aeb.FOLLOW_DISTANCE_M
    closing = ego_v - lead_v
    ttc = 0.0 if collided else (99.0 if closing <= 0.05 or gap is None else distance / closing)
    delay_ms = sensor_delay_ms(t)
    sim = [
        ("sim.gt.lead_distance_m", round(distance, 6), "m", "ground_truth"),
        ("sim.gt.lead_decel_mps2", true_decel, "m/s^2", "ground_truth"),
        ("sim.required_decel_mps2", required_decel(distance, true_decel), "m/s^2", "ground_truth"),
        ("planning.target_decel_mps2", planned, "m/s^2", "planning"),
        ("planning.path_id", "cut-in-yield" if cut_in else "follow", "enum", "planning"),
        ("control.brake_decel_mps2", planned, "m/s^2", "control"),
        ("control.steer_rad", 0.0, "rad", "control"),
        ("vehicle.accel_mps2", -applied if not collided else 0.0, "m/s^2", "vehicle"),
        ("vehicle.speed_mps", round(ego_v, 6), "m/s", "vehicle"),
        ("environment.sensor_delay_ms", delay_ms, "ms", "environment"),
        ("environment.map_id", "esmini:e6mini", "id", "environment"),
        ("sensor.frame_ref", int(round(t / DT)), "index", "sensor"),
        ("requirement.collision", 1.0 if collided else 0.0, "bool", "requirement"),
        ("requirement.ttc_s", round(ttc, 6), "s", "requirement"),
    ]
    for topic, value, unit, module in sim:
        messages.append({"t": t, "topic": topic, "value": value, "unit": unit, "module": module,
                         "clock_domain": "sim", "alignment_offset_s": 0.0})
    stamp = round(t + delay_ms / 1000.0, 6)
    seen = [
        ("perception.lead_distance_m", round(perceived_gap if perceived_gap is not None else aeb.FOLLOW_DISTANCE_M, 6), "m"),
        ("perception.lead_decel_mps2", perceived_decel, "m/s^2"),
        ("perception.lead_speed_mps", round(perceived_speed, 6), "m/s"),
    ]
    for topic, value, unit in seen:
        messages.append({"t": stamp, "topic": topic, "value": value, "unit": unit, "module": "perception",
                         "clock_domain": "sensor", "alignment_offset_s": round(delay_ms / 1000.0, 6)})


def _channels() -> list[dict]:
    return [
        {"topic": "perception.lead_distance_m", "clock_domain": "sensor", "unit": "m"},
        {"topic": "planning.target_decel_mps2", "clock_domain": "sim", "unit": "m/s^2"},
        {"topic": "control.brake_decel_mps2", "clock_domain": "sim", "unit": "m/s^2"},
        {"topic": "requirement.collision", "clock_domain": "sim", "unit": "bool"},
        {"topic": "environment.sensor_delay_ms", "clock_domain": "sim", "unit": "ms"},
    ]


def _manifest(planning: str, home: Path, cut_in_distance_m: float) -> dict:
    digest = aeb.BUILD_HASH if planning == "buggy" else aeb.REFERENCE_DIGEST
    return {
        "scenario_id": aeb.SCENARIO_ID,
        "requirement_id": aeb.REQUIREMENT_ID,
        "baseline_run_id": aeb.RUN_ID,
        "seed": aeb.SEED,
        "simulator": f"esmini {esmini_version(home)}",
        "scenario_format": "OpenSCENARIO 1.2",
        "scenario_file": "aeb_cutin_137.xosc",
        "road_file": "e6mini.xodr",
        "ego_speed_kmh": aeb.EGO_SPEED_KMH,
        "cut_in_distance_m": cut_in_distance_m,
        "lead_decel_mps2": LEAD_DECEL,
        "map_hash": "esmini:e6mini",
        "vehicle_hash": aeb.VEHICLE_ID,
        "build_hash": digest,
        "image_digest": f"esmini:{esmini_version(home)}",
        "reference_planning_digest": aeb.REFERENCE_DIGEST,
        "planning": planning,
        "module_digests": {
            "perception": "sha256:perception-demo",
            "planning": digest,
            "control": "sha256:control-demo",
            "environment": "sha256:env-demo",
        },
        "hardware": {"gpu": "none", "instance_type": "local"},
        "timing": {"dt_s": DT, "step_s": STEP_S, "sensor_delay_s": SENSOR_DELAY_S},
        "actuator_lag_s": 0.0,
        "expected_behavior": "끼어든 차와 충돌하지 않을 것",
        "ttc_limit_s": aeb.TTC_LIMIT_S,
    }


def run_isolated(*, planning: str = "buggy", home: Path | None = None,
                 cut_in_distance_m: float = CUT_IN_DISTANCE_M, timeout: float = 120.0) -> GeneratedLog:
    """Headless run in a child process, so a crash in the DLL cannot take the API down."""
    home = esmini_home(home)
    if home is None:
        raise FileNotFoundError("ESMINI_HOME이 없다")
    with tempfile.TemporaryDirectory(prefix="esmini_aeb_") as tmp:
        out = Path(tmp) / "log.json"
        subprocess.run([sys.executable, "-m", "sim_stack.esmini_aeb", "--planning", planning, "--esmini", str(home),
                        "--cut-in", str(cut_in_distance_m), "--json", str(out), "--dir", tmp],
                       check=True, timeout=timeout, cwd=str(Path(__file__).resolve().parents[1]),
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        data = json.loads(out.read_text(encoding="utf-8"))
    return GeneratedLog(**data)


def open_viewer(*, planning: str = "buggy", home: Path | None = None) -> int:
    """Start the esmini window in its own process and return its pid."""
    home = esmini_home(home)
    if home is None:
        raise FileNotFoundError("ESMINI_HOME이 없다")
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen([sys.executable, "-m", "sim_stack.esmini_aeb", "--play", "--planning", planning, "--esmini", str(home)],
                            cwd=str(Path(__file__).resolve().parents[1]), creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.pid


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--planning", choices=sorted(PLANNING), default="buggy")
    parser.add_argument("--esmini", default=None, help="esmini 릴리스 폴더 (기본 ESMINI_HOME)")
    parser.add_argument("--play", action="store_true", help="esmini 창으로 실시간 재생")
    parser.add_argument("--json", type=Path, default=None, help="생성 로그를 JSON으로 저장")
    parser.add_argument("--dir", type=Path, default=None, help="시나리오 폴더")
    parser.add_argument("--cut-in", type=float, default=CUT_IN_DISTANCE_M)
    args = parser.parse_args(argv)
    log = run(planning=args.planning, home=args.esmini, viewer=args.play,
              cut_in_distance_m=args.cut_in, scenario_dir=args.dir)
    if args.json:
        args.json.write_text(json.dumps(asdict(log)), encoding="utf-8")
    verdict = "충돌 없음" if log.failure_time_s is None else f"충돌 t={log.failure_time_s:.2f}s"
    print(f"{log.manifest['simulator']} · planning={args.planning} · {verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
