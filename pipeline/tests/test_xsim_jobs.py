"""코드 인계 → CARLA → 로컬 재현 패키지, for the cross-simulator scenes (handoff.xsim).

The runner result here is a real CARLA 0.9.16 run of sensor_race v1 (5 repetitions, 2026-12-14, tests/xsim_data);
the MP4 is a stored sample clip, since only the plumbing is under test.
"""

import base64
import io
import json
import zipfile
from pathlib import Path

from handoff import videos
from handoff.xsim import scenarios as S

from test_carla_jobs import AUTH, INDEX, claim, client  # noqa: F401  (fixture)

RUN = Path(__file__).parent / "xsim_data" / "sensor_race_v1_carla_run.json"


def xsim_result(bundle: dict) -> dict:
    run = json.loads(RUN.read_text(encoding="utf-8"))
    run["handoff_rerun"] = {"capsule_key": None, "version": None, "code_sha": bundle["code_sha"]}
    sample = INDEX["cut_in_sil_carla_44136fa3"]
    meta = {"scenario": run["scenario"], "simulator": run["simulator"], "seed": 0, "level": "sil", "fps": 20, "t0": 0.0, "code_sha": bundle["code_sha"],
            "value": bundle["parameter_value"], "duration_s": 4.4, "frames": [], "conditions": "SIL: wet 0.8 g, sync dt 0.05s"}
    run["handoff_video"] = {"meta": meta, "mp4_base64": base64.b64encode((videos.SAMPLES / sample["file"]).read_bytes()).decode(),
                            "recording": run.pop("recording", None)}
    return run


def test_xsim_scenes_dev_package_and_demo_files(client):
    scenes = {s["run_id"]: s for s in client.get("/v1/handovers/scenes").json()["scenes"]}
    assert {"xsim:curve_evasive", "xsim:sensor_race", "cut_in_carla_sil"} <= set(scenes)
    z = client.get("/v1/xsim/curve_evasive/package")
    assert z.status_code == 200 and "controller.py" in " ".join(zipfile.ZipFile(io.BytesIO(z.content)).namelist())
    assert "for_frame" in client.get("/v1/xsim/sensor_race/demo/fix").text
    assert client.get("/v1/xsim/nope/package").status_code == 404


def test_xsim_handover_runs_in_carla_then_becomes_a_local_reproduction_package(client):
    v1 = S.demo_source("sensor_race", "v1")
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "xsim:sensor_race", "filename": "sensor_race_v1.py", "content": v1}).json()
    assert job["state"] == "queued" and job["baseline"] and job["predicted"]["verdict"] == "PASS" and job["xsim_key"] == "sensor_race"
    got = claim(client)
    assert got["bundle"]["repeats"] == 8 and list(got["bundle"]["overrides"]) == ["xsim/sensor_race/controller.py"]
    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"])}, headers=AUTH).json()
    assert done["state"] == "done" and done["result"]["verdict"] == "FAIL", done["message"]
    assert done["xsim"]["repeats"]["label"] == "같은 조건 반복 실행 시 판정 불일치율" and len(done["xsim"]["repeats"]["runs"]) == 5
    assert any("판정 불일치율" in line for line in done["analysis"]) and "반복 5번" in done["message"]
    assert client.post(f"/v1/carla/jobs/{job['id']}/case").status_code == 409

    cap = client.post(f"/v1/carla/jobs/{job['id']}/xsim-capsule").json()
    assert cap["race"]["stale_reads"] > 0
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/v1/carla/jobs/{job['id']}/xsim-package").content))
    root = z.namelist()[0].split("/")[0]
    capsule = json.loads(z.read(f"{root}/capsule.json"))
    assert capsule["race"]["sensor_lags"] and z.read(f"{root}/controller.py").decode() == v1


def test_xsim_handover_rejects_code_without_controller(client):
    bad = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "xsim:curve_evasive", "filename": "x.py", "content": "print(1)\n"})
    assert bad.status_code == 422 and "Controller" in bad.json()["detail"]
