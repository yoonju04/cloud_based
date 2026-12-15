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


def xsim_result(bundle: dict, path: Path | None = None) -> dict:
    run = json.loads((path or RUN).read_text(encoding="utf-8"))
    run["handoff_rerun"] = {"capsule_key": bundle.get("capsule_key"), "version": bundle.get("version"), "code_sha": bundle["code_sha"]}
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
    client.post(f"/v1/capsules/{case['capsule_key']}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    view = client.get(f"/v1/capsules/{case['capsule_key']}").json()
    a = view["flow"]["analyses"][-1]
    assert a["kpi"]["local"]["verdict"] == "PASS" and a["kpi"]["sil"]["verdict"] == "FAIL"
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/v1/capsules/{case['capsule_key']}/local-package").content))
    root = z.namelist()[0].split("/")[0]
    assert json.loads(z.read(f"{root}/capsule.json"))["race"]["sensor_lags"]


def test_fixed_zip_uploaded_on_the_case_becomes_the_next_version_and_goes_to_carla(client):
    from handoff.workflow import process_one

    data = Path(__file__).parent / "xsim_data"
    zipped = lambda which: base64.b64encode(build_zip("curve_evasive", None, S.demo_source("curve_evasive", which))).decode()  # noqa: E731
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "curve_evasive_v1.zip", "content": zipped("v1"), "encoding": "base64"}).json()
    got = claim(client)
    client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"], data / "curve_evasive_v1_carla_run.json")}, headers=AUTH)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    assert client.get(f"/v1/capsules/{key}").json()["flow"]["state"] == "dev_fix"

    same = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "curve_evasive_v1.zip", "content": zipped("v1"), "encoding": "base64"})
    assert same.status_code == 422
    up = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "curve_evasive_fix.zip", "content": zipped("fix"), "encoding": "base64"})
    assert up.status_code == 200, up.text
    view = up.json()
    assert view["flow"]["current"] == "v2" and view["flow"]["state"] == "rerun"
    st = client.get(f"/v1/carla/status?capsule_key={key}").json()
    assert st["jobs"][0]["version"] == "v2" and st["jobs"][0]["state"] == "queued"

    z = zipfile.ZipFile(io.BytesIO(client.get(f"/v1/capsules/{key}/local-package").content))
    root = z.namelist()[0].split("/")[0]
    assert root == "curve_evasive_v2_local_package" and z.read(f"{root}/controller.py").decode() == S.demo_source("curve_evasive", "fix")
    assert "vehicle" in json.loads(z.read(f"{root}/capsule.json"))

    got = claim(client)
    assert got["bundle"]["version"] == "v2" and got["bundle"]["repeats"] == 1
    assert list(got["bundle"]["overrides"].values()) == [S.demo_source("curve_evasive", "fix")]
    done = client.post(f"/v1/runner/jobs/{got['job']['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"], data / "curve_evasive_fix_carla_run.json")}, headers=AUTH).json()
    assert done["state"] == "done" and done["result"]["verdict"] == "PASS", done["message"]
    assert "재실행 결과로 반영" in (done["case_note"] or ""), done["case_note"]
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["flow"]["state"] == "passed" and view["flow"]["reruns"][-1]["source"] == "carla_pc"


def test_cut_in_case_rejects_a_zip(client):
    from handoff.workflow import process_one

    key = client.post("/v1/integrations/simphera/runs/cut_in_carla_sil").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    blob = base64.b64encode(build_zip("curve_evasive", None, S.demo_source("curve_evasive", "fix"))).decode()
    r = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "x.zip", "content": blob, "encoding": "base64"})
    assert r.status_code == 422
