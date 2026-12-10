import json
import math
import xml.etree.ElementTree as ET

import pytest

from carla_capture.to_esmini import build_scenario, carla_to_odr


def _run(tmp_path):
    (tmp_path / "map.xodr").write_text("<OpenDRIVE/>", encoding="utf-8")
    samples = [{"t": round(30 + i * 0.05, 3), "poses": {"7": [10 + i, 2.0, 0.0, 10.0, 8.0], "9": [50.0, -1.0, 0.0, 0.0, 0.0]}}
               for i in range(41)]
    (tmp_path / "poses.json").write_text(json.dumps({
        "vehicles": [{"id": 7, "role": "ego", "type": "vehicle.lincoln.mkz_2017", "length": 4.9, "width": 2.1, "height": 1.5},
                     {"id": 9, "role": "other", "type": "vehicle.audi.a2"}],
        "samples": samples,
    }), encoding="utf-8")
    return tmp_path


def test_carla_frame_flips_y_and_yaw():
    x, y, h = carla_to_odr(1.0, 2.0, 30.0)
    assert (x, y) == (1.0, -2.0)
    assert h == pytest.approx(-math.radians(30.0))


def test_every_vehicle_follows_its_recorded_track(tmp_path):
    root = ET.fromstring(build_scenario(_run(tmp_path), t_from=31.0))
    assert root.find("RoadNetwork/LogicFile").get("filepath") == "../map.xodr"
    names = [obj.get("name") for obj in root.iter("ScenarioObject")]
    assert names == ["Ego", "Actor9"]
    trajectories = {t.get("name"): t for t in root.iter("Trajectory")}
    ego = trajectories["Ego_recorded"].findall(".//Vertex")
    assert len(ego) == 21
    assert float(ego[0].get("time")) == 0.0
    assert float(ego[-1].get("time")) == pytest.approx(1.0)
    first = ego[0].find("Position/WorldPosition")
    assert float(first.get("x")) == pytest.approx(30.0)
    assert float(first.get("y")) == pytest.approx(-2.0)


def test_missing_map_is_reported(tmp_path):
    run = _run(tmp_path)
    (run / "map.xodr").unlink()
    with pytest.raises(FileNotFoundError):
        build_scenario(run)
