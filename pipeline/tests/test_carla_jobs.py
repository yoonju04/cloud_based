"""CARLA job queue: 코드 인계 → runner claims → real-run result (JSON + MP4) → test team sees it; case versions too."""

import base64
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import carla_jobs, codeflow, videos
from handoff.resources import Settings, build_services
from handoff.workflow import process_one

TOKEN = "test-runner-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
STACK_SRC = (Path(api.__file__).resolve().parents[2] / "sil-failure-platform" / "fidelity" / "stack.py").read_text(encoding="utf-8")
INDEX = {i["id"]: i for i in json.loads((videos.SAMPLES / "index.json").read_text())["videos"]}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    monkeypatch.setenv(carla_jobs.TOKEN_ENV, TOKEN)
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    c = TestClient(api.create_app(services))
    c.services = services
    return c


def runner_result(sample: str, bundle: dict) -> dict:
    """What runner/carla_runner.py uploads: rerun_local's JSON with the MP4 inside (here a recorded CARLA sample)."""
    run = json.loads((videos.SAMPLES / f"{sample}.run.json").read_text())
    run["handoff_rerun"] = {"capsule_key": bundle["capsule_key"], "version": bundle["version"], "code_sha": bundle["code_sha"]}
    meta = dict(INDEX[sample])
    run["handoff_video"] = {"meta": meta, "mp4_base64": base64.b64encode((videos.SAMPLES / meta["file"]).read_bytes()).decode(),
                            "recording": run.pop("recording", None)}  # rerun_local moves it next to the clip
    return run


def claim(client) -> dict:
    got = client.post("/v1/runner/claim", json={"runner_id": "pc-1", "name": "사내 PC", "info": {"gpu": "RTX 5070"}}, headers=AUTH).json()["claimed"]
    assert got is not None
    return got


def test_runner_endpoints_need_the_token(client, monkeypatch):
    assert client.post("/v1/runner/claim", json={"runner_id": "x"}).status_code == 401
    assert client.post("/v1/runner/claim", json={"runner_id": "x"}, headers={"Authorization": "Bearer nope"}).status_code == 401
    monkeypatch.delenv(carla_jobs.TOKEN_ENV)
    assert client.post("/v1/runner/claim", json={"runner_id": "x"}, headers=AUTH).status_code == 503
    assert client.get("/v1/carla/status").json()["token_configured"] is False


def test_handover_runs_in_carla_and_the_test_team_sees_video_verdict_and_log(client):
    scenes = {s["run_id"]: s for s in client.get("/v1/handovers/scenes").json()["scenes"]}
    assert "cut_in_carla_sil" in scenes
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "stack.py", "content": STACK_SRC}).json()
    assert job["state"] == "queued" and job["baseline"] and job["code_sha"] == carla_jobs.baseline_sha() and job["value"] == 14.0
    assert job["predicted"]["verdict"] == "FAIL"
    st = client.get("/v1/carla/status").json()
    assert not st["online"] and st["queued"] == 1 and "사내 PC" in st["label"]

    got = claim(client)
    assert got["bundle"]["code_sha"] == job["code_sha"] and got["bundle"]["overrides"] == {} and got["expected_frames"] > 200
    assert client.post("/v1/runner/claim", json={"runner_id": "pc-2"}, headers=AUTH).json()["claimed"] is None  # one job, one runner
    client.post(f"/v1/runner/jobs/{job['id']}/progress", json={"runner_id": "pc-1", "progress": 0.5, "message": "CARLA 시뮬레이션 120/240 틱"}, headers=AUTH)
    st = client.get("/v1/carla/status").json()
    assert st["online"] and st["jobs"][0]["state_label"] == "실행 중" and st["jobs"][0]["progress"] == 0.5
    assert client.post(f"/v1/runner/jobs/{job['id']}/progress", json={"runner_id": "pc-2", "progress": 0.6, "message": "x"}, headers=AUTH).status_code == 409

    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": runner_result("cut_in_sil_carla_44136fa3", got["bundle"])}, headers=AUTH).json()
    assert done["state"] == "done" and done["result"]["verdict"] == "FAIL" and done["result"]["contact_s"] == 4.675
    assert done["result"]["min_ttc_s"] is not None and done["video"]["url"].startswith("/v1/videos/")
    assert any("FAIL" in line and "4.675" in line for line in done["analysis"]) and any("Python 월드 예측" in line for line in done["analysis"])
    assert client.get(done["video"]["url"]).content[4:8] == b"ftyp"
    assert "0.9.16" in done["analysis"][0] and "Town04_Opt" in done["analysis"][0] and done["server_version"] == "0.9.16"
    assert [e["text"] for e in done["log"]][0].startswith("CARLA 작업 등록")

    case = client.post(f"/v1/carla/jobs/{job['id']}/case").json()
    client.post(f"/v1/capsules/{case['capsule_key']}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    view = client.get(f"/v1/capsules/{case['capsule_key']}").json()
    assert view["flow"]["analyses"] and view["sources"]["sil"] == f"handover_{job['id']}.json"
    assert client.get(f"/v1/carla/jobs/{job['id']}").json()["case_key"] == case["capsule_key"]


def test_wrong_code_in_the_result_fails_the_job_and_a_changed_handover_cannot_open_a_case(client):
    fix = STACK_SRC.replace("IN_PATH_M = 1.8", "IN_PATH_M = 2.6")
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "stack.py", "content": fix}).json()
    assert not job["baseline"] and job["changed"][0]["constants"][0]["to"] == "2.6" and job["predicted"]["verdict"] == "PASS"
    got = claim(client)
    bad = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": runner_result("cut_in_sil_carla_44136fa3", {**got["bundle"], "code_sha": "deadbeef"})}, headers=AUTH).json()
    assert bad["state"] == "failed" and "코드" in bad["message"]

    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "stack.py", "content": fix}).json()
    got = claim(client)
    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": runner_result("cut_in_sil_carla_c89fde63", got["bundle"])}, headers=AUTH).json()
    assert done["result"]["verdict"] == "PASS" and done["result"]["min_gap_m"] == 1.857
    assert client.post(f"/v1/carla/jobs/{job['id']}/case").status_code == 409


def test_runner_failure_and_silence_show_as_failed(client):
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "stack.py", "content": STACK_SRC}).json()
    claim(client)
    failed = client.post(f"/v1/runner/jobs/{job['id']}/fail", json={"runner_id": "pc-1", "reason": "CARLA(127.0.0.1:2000)에 연결하지 못했어요 (2번 시도)"}, headers=AUTH).json()
    assert failed["state_label"] == "실패" and "CARLA" in failed["message"]

    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "stack.py", "content": STACK_SRC}).json()
    claim(client)
    session = client.services.sessions()
    row = session.get(carla_jobs.CarlaJobRecord, job["id"])
    row.updated_at = carla_jobs._now() - timedelta(seconds=carla_jobs.STALE_S + 5)
    session.commit()
    session.close()
    assert client.get(f"/v1/carla/status").json()["jobs"][0]["state"] == "failed"


def test_wrong_upload_at_handover_gets_a_korean_reason(client):
    r = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "notes.txt", "content": "x"})
    assert r.status_code == 422 and "지원하지 않는 파일 형식" in r.json()["detail"]
    assert client.post("/v1/handovers", json={"by": "전수빈", "run_id": "nope", "filename": "a.py", "content": "x"}).status_code == 404


def test_a_new_case_version_goes_to_carla_and_its_result_is_the_stage5_rerun(client):
    key = client.post("/v1/integrations/simphera/runs/cut_in_carla_sil").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    v2 = codeflow.with_constant(files[codeflow.STACK], "IN_PATH_M", "2.6")
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "경로 기준 넓힘", "files": {codeflow.STACK: v2}})
    st = client.get(f"/v1/carla/status?capsule_key={key}").json()
    assert st["jobs"][0]["version"] == "v2" and st["jobs"][0]["state"] == "queued"
    got = claim(client)
    assert got["bundle"]["capsule_key"] == key and got["bundle"]["version"] == "v2"
    done = client.post(f"/v1/runner/jobs/{got['job']['id']}/result", json={"runner_id": "pc-1", "run": runner_result("cut_in_sil_carla_c89fde63", got["bundle"])}, headers=AUTH).json()
    assert done["state"] == "done" and "재실행 결과로 반영" in done["case_note"]
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["flow"]["state"] == "passed" and view["flow"]["reruns"][-1]["source"] == "carla_pc"
    assert client.get(f"/v1/capsules/{key}/videos").json()["versions"]["v2"]["sil_carla"]["capsule_key"] == key


def test_windows_font_path_is_escaped_for_drawtext():
    from handoff import videos

    assert videos._font_arg("C:/Windows/Fonts/consola.ttf") == "C\\:/Windows/Fonts/consola.ttf"
    assert videos._font_arg("C:\\Windows\\Fonts\\consola.ttf") == "C\\:/Windows/Fonts/consola.ttf"
    assert videos._font_arg("/usr/share/fonts/DejaVuSans.ttf") == "/usr/share/fonts/DejaVuSans.ttf"
