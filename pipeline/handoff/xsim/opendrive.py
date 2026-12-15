"""OpenDRIVE + OpenSCENARIO for the cross-simulator scenarios, written from the same road the Python and CARLA worlds use.

The road's reference line follows the ego lane centre with a lane offset, so the right-hand lanes
are: the left neighbour (if any), the ego lane, the right neighbour (if any). Geometry: one <line>
or <arc> per run of equal curvature samples (curve_evasive: the Town04 bend as CARLA reports it).
"""

from __future__ import annotations

from pathlib import Path

from handoff.xsim.common import Road
from handoff.xsim.scenarios import XScenario


def _segments(road: Road) -> list[tuple[float, float, float]]:
    """(s0, length, curvature) runs."""
    segs = []
    ks = road.kappa[:-1]
    i = 0
    while i < len(ks):
        j = i
        while j + 1 < len(ks) and abs(ks[j + 1] - ks[i]) < 2e-4:
            j += 1
        k = sum(ks[i:j + 1]) / (j - i + 1)
        segs.append((i * road.ds, (j - i + 1) * road.ds, k))
        i = j + 1
    return segs


def xodr(road: Road) -> str:
    w = road.lane_width
    n_right = road.lanes_left + 1 + road.lanes_right
    geo = []
    x = y = h = 0.0
    import math

    for s0, length, k in _segments(road):
        shape = "<line/>" if abs(k) < 1e-6 else f'<arc curvature="{k:.8f}"/>'
        geo.append(f'      <geometry s="{s0:.4f}" x="{x:.4f}" y="{y:.4f}" hdg="{h:.8f}" length="{length:.4f}">{shape}</geometry>')
        if abs(k) < 1e-6:
            x, y = x + length * math.cos(h), y + length * math.sin(h)
        else:
            x, y = x + (math.sin(h + k * length) - math.sin(h)) / k, y - (math.cos(h + k * length) - math.cos(h)) / k
            h += k * length
    lanes = "\n".join(
        f'            <lane id="-{i}" type="driving" level="false"><link/><width sOffset="0" a="{w}" b="0" c="0" d="0"/>'
        f'<roadMark sOffset="0" type="{"solid" if i == n_right else "broken"}" weight="standard" color="standard" width="0.15"/></lane>'
        for i in range(1, n_right + 1))
    length = road.ds * (len(road.kappa) - 1)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenDRIVE>
  <header revMajor="1" revMinor="5" name="handoff_xsim" version="1.0"/>
  <road name="xsim" length="{length:.4f}" id="1" junction="-1">
    <link/>
    <planView>
{chr(10).join(geo)}
    </planView>
    <elevationProfile/>
    <lateralProfile/>
    <lanes>
      <laneOffset s="0" a="{(road.lanes_left + 0.5) * w}" b="0" c="0" d="0"/>
      <laneSection s="0">
        <center><lane id="0" type="none" level="false"><link/><roadMark sOffset="0" type="solid" weight="standard" color="standard" width="0.15"/></lane></center>
        <right>
{lanes}
        </right>
      </laneSection>
    </lanes>
  </road>
</OpenDRIVE>
"""


def _vehicle(name: str, length: float, width: float) -> str:
    return f"""        <Vehicle name="{name}" vehicleCategory="car">
          <ParameterDeclarations/>
          <Performance maxSpeed="70" maxAcceleration="10" maxDeceleration="10"/>
          <BoundingBox><Center x="{0.0}" y="0" z="0.75"/><Dimensions width="{width}" length="{length}" height="1.5"/></BoundingBox>
          <Axles>
            <FrontAxle maxSteering="0.5" wheelDiameter="0.7" trackWidth="1.6" positionX="2.8" positionZ="0.35"/>
            <RearAxle maxSteering="0" wheelDiameter="0.7" trackWidth="1.6" positionX="0" positionZ="0.35"/>
          </Axles>
          <Properties><Property name="model_id" value="{0 if name == 'Ego' else 1}"/></Properties>
        </Vehicle>"""


def xosc(sc: XScenario, road: Road, xodr_name: str) -> str:
    ego_lane = -(road.lanes_left + 1)
    entities = []
    for name, s, speed in (("Ego", sc.ego_s, sc.speed_mps), ("Stopped", sc.obstacle_s, 0.0)):
        entities.append(f"""    <ScenarioObject name="{name}">
{_vehicle(name, 4.9 if name == 'Ego' else 4.8, 2.1)}
    </ScenarioObject>""")
    inits = []
    for name, s, speed in (("Ego", sc.ego_s, sc.speed_mps), ("Stopped", sc.obstacle_s, 0.0)):
        inits.append(f"""        <Private entityRef="{name}">
          <PrivateAction><TeleportAction><Position><LanePosition roadId="1" laneId="{ego_lane}" offset="0" s="{s}"/></Position></TeleportAction></PrivateAction>
          <PrivateAction><LongitudinalAction><SpeedAction><SpeedActionDynamics dynamicsShape="step" value="0" dynamicsDimension="time"/>
            <SpeedActionTarget><AbsoluteTargetSpeed value="{speed:.4f}"/></SpeedActionTarget></SpeedAction></LongitudinalAction></PrivateAction>
        </Private>""")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSCENARIO>
  <FileHeader revMajor="1" revMinor="1" date="2026-12-14T00:00:00" description="{sc.key}: {sc.title} (handoff xsim; Ego is driven from Python through esmini's external position reporting)" author="handoff"/>
  <ParameterDeclarations/>
  <CatalogLocations/>
  <RoadNetwork><LogicFile filepath="{xodr_name}"/><SceneGraphFile filepath=""/></RoadNetwork>
  <Entities>
{chr(10).join(entities)}
  </Entities>
  <Storyboard>
    <Init>
      <Actions>
{chr(10).join(inits)}
      </Actions>
    </Init>
    <Story name="hold"><Act name="hold"><ManeuverGroup maximumExecutionCount="1" name="hold"><Actors selectTriggeringEntities="false"><EntityRef entityRef="Stopped"/></Actors></ManeuverGroup>
      <StartTrigger><ConditionGroup><Condition name="start" delay="0" conditionEdge="none"><ByValueCondition><SimulationTimeCondition value="0" rule="greaterThan"/></ByValueCondition></Condition></ConditionGroup></StartTrigger>
    </Act></Story>
    <StopTrigger><ConditionGroup><Condition name="end" delay="0" conditionEdge="rising"><ByValueCondition><SimulationTimeCondition value="{sc.duration_s + 2}" rule="greaterThan"/></ByValueCondition></Condition></ConditionGroup></StopTrigger>
  </Storyboard>
</OpenSCENARIO>
"""


def write(sc: XScenario, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    road = sc.road()
    (folder / f"{sc.key}.xodr").write_text(xodr(road), encoding="utf-8")
    path = folder / f"{sc.key}.xosc"
    path.write_text(xosc(sc, road, f"{sc.key}.xodr"), encoding="utf-8")
    return path
