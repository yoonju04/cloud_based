"""Turn a CARLA run folder into an esmini (OpenSCENARIO) replay.

The simulation team records the run in CARLA (`run_capture.py` writes
`map.xodr` and `poses.json`). The engineer who receives it replays the same
motion on a laptop with esmini, without CARLA:

    py -m carla_capture.to_esmini runs\\run_137
    py -m carla_capture.to_esmini runs\\run_137 --from 35 --to 45 --play

Every vehicle follows its recorded poses as a timed polyline, so esmini shows
what happened rather than re-simulating it. Scenario time 0 is CARLA time
`--from`.

CARLA's world frame is left-handed (y to the right). OpenDRIVE and esmini are
right-handed, so y and yaw change sign. `Map.to_opendrive()` already writes
the road in the OpenDRIVE frame.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

MODELS = ["car_red.osgb", "car_blue.osgb", "car_yellow.osgb", "bus_blue.osgb"]


def carla_to_odr(x: float, y: float, yaw_deg: float) -> tuple[float, float, float]:
    return x, -y, _wrap(-math.radians(yaw_deg))


def build_scenario(run_dir: Path, *, t_from: float | None = None, t_to: float | None = None) -> str:
    run_dir = Path(run_dir)
    poses = json.loads((run_dir / "poses.json").read_text(encoding="utf-8"))
    if not (run_dir / "map.xodr").exists():
        raise FileNotFoundError(f"{run_dir / 'map.xodr'} 없음. run_capture.py로 다시 녹화해야 한다.")
    samples = [row for row in poses["samples"]
               if (t_from is None or row["t"] >= t_from - 1e-9) and (t_to is None or row["t"] <= t_to + 1e-9)]
    if len(samples) < 2:
        raise ValueError("구간 안에 샘플이 두 개 이상 있어야 한다.")
    t0 = samples[0]["t"]
    duration = samples[-1]["t"] - t0
    manifest = _manifest(run_dir)

    entities, inits, groups = [], [], []
    others = 0
    for vehicle in poses["vehicles"]:
        key = str(vehicle["id"])
        track = [(row["t"] - t0, *carla_to_odr(*row["poses"][key][:2], row["poses"][key][3]))
                 for row in samples if key in row["poses"]]
        if len(track) < 2:
            continue
        if vehicle["role"] == "ego":
            name, model = "Ego", "car_white.osgb"
        else:
            name, model = f"Actor{vehicle['id']}", MODELS[others % len(MODELS)]
            others += 1
        entities.append(_vehicle(name, model, vehicle))
        _, x, y, h = track[0]
        inits.append(f"""      <Private entityRef="{name}">
        <PrivateAction><TeleportAction><Position><WorldPosition x="{x:.3f}" y="{y:.3f}" h="{h:.5f}"/></Position></TeleportAction></PrivateAction>
      </Private>""")
        groups.append(_follow(name, track))

    description = (f"CARLA run {manifest.get('run_id', run_dir.name)} {manifest.get('town', '')}, "
                   f"fault {manifest.get('fault_mode', '?')} at {manifest.get('fault_start_s', '?')}s. "
                   f"Scenario t=0 is CARLA t={t0:.2f}s")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSCENARIO>
  <FileHeader revMajor="1" revMinor="2" date="2026-01-01T00:00:00" author="carla_capture.to_esmini" description={quoteattr(description)}/>
  <ParameterDeclarations/>
  <CatalogLocations/>
  <RoadNetwork>
    <LogicFile filepath="../map.xodr"/>
  </RoadNetwork>
  <Entities>
{chr(10).join(entities)}
  </Entities>
  <Storyboard>
    <Init>
      <Actions>
{chr(10).join(inits)}
      </Actions>
    </Init>
    <Story name="replay">
      <Act name="replay">
{chr(10).join(groups)}
        <StartTrigger>
          <ConditionGroup>
            <Condition name="start" delay="0" conditionEdge="none">
              <ByValueCondition><SimulationTimeCondition value="0" rule="greaterOrEqual"/></ByValueCondition>
            </Condition>
          </ConditionGroup>
        </StartTrigger>
      </Act>
    </Story>
    <StopTrigger>
      <ConditionGroup>
        <Condition name="end" delay="0" conditionEdge="rising">
          <ByValueCondition><SimulationTimeCondition value="{duration + 0.5:.2f}" rule="greaterThan"/></ByValueCondition>
        </Condition>
      </ConditionGroup>
    </StopTrigger>
  </Storyboard>
</OpenSCENARIO>
"""


def _vehicle(name: str, model: str, vehicle: dict) -> str:
    length = vehicle.get("length") or 4.5
    width = vehicle.get("width") or 1.9
    height = vehicle.get("height") or 1.5
    return f"""    <ScenarioObject name="{name}">
      <Vehicle name={quoteattr(vehicle.get('type', 'vehicle'))} vehicleCategory="car" model3d="{model}">
        <ParameterDeclarations/>
        <BoundingBox>
          <Center x="0" y="0" z="{height / 2:.3f}"/>
          <Dimensions width="{width:.3f}" length="{length:.3f}" height="{height:.3f}"/>
        </BoundingBox>
        <Performance maxSpeed="70" maxAcceleration="20" maxDeceleration="20"/>
        <Axles>
          <FrontAxle maxSteering="0.6" wheelDiameter="0.7" trackWidth="1.6" positionX="{length * 0.3:.3f}" positionZ="0.35"/>
          <RearAxle maxSteering="0" wheelDiameter="0.7" trackWidth="1.6" positionX="{-length * 0.3:.3f}" positionZ="0.35"/>
        </Axles>
        <Properties/>
      </Vehicle>
    </ScenarioObject>"""


def _follow(name: str, track: list[tuple[float, float, float, float]]) -> str:
    vertices = "\n".join(
        f'                        <Vertex time="{t:.3f}"><Position><WorldPosition x="{x:.3f}" y="{y:.3f}" h="{h:.5f}"/></Position></Vertex>'
        for t, x, y, h in track)
    return f"""        <ManeuverGroup name="{name}_group" maximumExecutionCount="1">
          <Actors selectTriggeringEntities="false"><EntityRef entityRef="{name}"/></Actors>
          <Maneuver name="{name}_replay">
            <Event name="{name}_follow" priority="override" maximumExecutionCount="1">
              <Action name="{name}_trajectory">
                <PrivateAction><RoutingAction><FollowTrajectoryAction>
                  <TrajectoryRef>
                    <Trajectory name="{name}_recorded" closed="false">
                      <ParameterDeclarations/>
                      <Shape><Polyline>
{vertices}
                      </Polyline></Shape>
                    </Trajectory>
                  </TrajectoryRef>
                  <TimeReference><Timing domainAbsoluteRelative="absolute" scale="1" offset="0"/></TimeReference>
                  <TrajectoryFollowingMode followingMode="position"/>
                </FollowTrajectoryAction></RoutingAction></PrivateAction>
              </Action>
              <StartTrigger>
                <ConditionGroup>
                  <Condition name="{name}_go" delay="0" conditionEdge="none">
                    <ByValueCondition><SimulationTimeCondition value="0" rule="greaterOrEqual"/></ByValueCondition>
                  </Condition>
                </ConditionGroup>
              </StartTrigger>
            </Event>
          </Maneuver>
        </ManeuverGroup>"""


def _manifest(run_dir: Path) -> dict:
    path = run_dir / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def find_esmini(explicit: str | None) -> Path | None:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.getenv("ESMINI_HOME"):
        candidates.append(Path(os.environ["ESMINI_HOME"]))
    for root in candidates:
        for exe in (root / "bin" / "esmini.exe", root / "bin" / "esmini", root / "esmini.exe"):
            if exe.exists():
                return exe
    found = shutil.which("esmini")
    return Path(found) if found else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--from", dest="t_from", type=float, default=None, help="CARLA 시각(초)부터")
    parser.add_argument("--to", dest="t_to", type=float, default=None, help="CARLA 시각(초)까지")
    parser.add_argument("--play", action="store_true", help="만든 뒤 esmini 창으로 재생")
    parser.add_argument("--esmini", default=None, help="esmini 폴더 (기본: ESMINI_HOME, 그다음 PATH)")
    args = parser.parse_args(argv)

    xosc = args.run_dir / "esmini" / "replay.xosc"
    xosc.parent.mkdir(parents=True, exist_ok=True)
    xosc.write_text(build_scenario(args.run_dir, t_from=args.t_from, t_to=args.t_to), encoding="utf-8")
    print(f"wrote {xosc}")
    exe = find_esmini(args.esmini)
    models = exe.parent.parent / "resources" / "models" if exe else None
    command = [str(exe or "esmini"), "--window", "60", "60", "1280", "720", "--osc", str(xosc.resolve())]
    if models and models.exists():
        command += ["--path", str(models)]
    print("play: " + subprocess.list2cmdline(command))
    if args.play:
        if exe is None:
            sys.exit("esmini를 못 찾았다. --esmini <폴더> 또는 ESMINI_HOME을 지정한다.")
        return subprocess.call(command)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
