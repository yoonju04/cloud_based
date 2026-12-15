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
from handoff.xsim.package import build_zip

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


def test_xsim_handover_runs_in_carla_then_becomes_a_local_reproduction_package(client):
    v1 = S.demo_source("sensor_race", "v1")
    blob = build_zip("sensor_race", None, v1)
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "sensor_race_v1.zip",
                                             "content": base64.b64encode(blob).decode(), "encoding": "base64"}).json()
    assert job["state"] == "queued" and job["baseline"] and job["predicted"]["verdict"] == "PASS" and job["xsim_key"] == "sensor_race"
    got = claim(client)
    assert got["bundle"]["repeats"] == 8 and list(got["bundle"]["overrides"]) == ["xsim/sensor_race/controller.py"]
    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"])}, headers=AUTH).json()
    assert done["state"] == "done" and done["result"]["verdict"] == "FAIL", done["message"]
    rp = done["details"]["repeats"]
    assert rp["label"] == "같은 조건 반복 실행 시 판정 불일치율" and len(rp["rows"]) == 5 and rp["columns"][0]["key"] == "verdict"
    assert "반복 5번" in done["message"] and any("Python 월드 예측: PASS" in line for line in done["analysis"])

    cap = client.post(f"/v1/carla/jobs/{job['id']}/local-package").json()
    assert cap["race"]["stale_reads"] > 0
    assert client.get(f"/v1/carla/jobs/{job['id']}").json()["local_package"]["lines"]
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/v1/carla/jobs/{job['id']}/local-package").content))
    root = z.namelist()[0].split("/")[0]
    capsule = json.loads(z.read(f"{root}/capsule.json"))
    assert capsule["race"]["sensor_lags"] and z.read(f"{root}/controller.py").decode() == v1


def test_xsim_handover_rejects_code_without_controller(client):
    blob = build_zip("curve_evasive", None, "print(1)\n")
    bad = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "x.zip", "content": base64.b64encode(blob).decode(), "encoding": "base64"})
    assert bad.status_code == 422 and "Controller" in bad.json()["detail"]


def test_xsim_job_opens_a_case_with_the_generic_analysis_and_its_own_local_package(client):
    from handoff.workflow import process_one

    v1 = S.demo_source("sensor_race", "v1")
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "sensor_race_v1.zip",
                                             "content": base64.b64encode(build_zip("sensor_race", None, v1)).decode(), "encoding": "base64"}).json()
    got = claim(client)
    client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"])}, headers=AUTH)
    case = client.post(f"/v1/carla/jobs/{job['id']}/case").json()
    process_one(client.services)
    view = client.get(f"/v1/capsules/{case['capsule_key']}").json()
    a = view["flow"]["analyses"][-1]
    assert a["kpi"]["local"]["verdict"] == "PASS" and a["kpi"]["sil"]["verdict"] == "FAIL"
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/v1/capsules/{case['capsule_key']}/local-package").content))
    root = z.namelist()[0].split("/")[0]
    assert json.loads(z.read(f"{root}/capsule.json"))["race"]["sensor_lags"]
