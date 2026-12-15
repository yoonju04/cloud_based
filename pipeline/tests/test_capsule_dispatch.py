"""캡슐 동봉 → 전송 → 개발팀 (AI 분석 · 캡슐 실행), and the local side's video next to CARLA's.

A case the test team opens stays a draft capsule with them; the dev team sees it only after 전송.
"""

import base64

import pytest

from handoff import videos
from handoff.xsim import scenarios as S
from handoff.xsim.package import build_zip

from test_carla_jobs import AUTH, claim, client  # noqa: F401  (fixture)
from test_xsim_jobs import xsim_result
from pathlib import Path

DATA = Path(__file__).parent / "xsim_data"


def _failed_curve_job(client):
    blob = base64.b64encode(build_zip("curve_evasive", None, S.demo_source("curve_evasive", "v1"))).decode()
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "curve_evasive_v1.zip", "content": blob, "encoding": "base64"}).json()
    got = claim(client)
    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"], DATA / "curve_evasive_v1_carla_run.json")},
                       headers=AUTH).json()
    return job, done


@pytest.mark.skipif(videos.ffmpeg() is None, reason="ffmpeg is needed to encode the local video")
def test_an_xsim_job_gets_the_local_video_next_to_the_carla_video(client):
    from handoff.workflow import process_one

    job, done = _failed_curve_job(client)
    lv = done["local_video"]
    assert lv and lv["url"] and lv["level"] == "local" and lv["source"] == "local_renderer" and lv["simulator"].startswith("python"), lv
    assert client.get(lv["url"]).content[4:8] == b"ftyp"
    assert client.post(f"/v1/carla/jobs/{job['id']}/local-video").json()["id"] == lv["id"]  # drawn once, found again
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})
    process_one(client.services)
    v1 = client.get(f"/v1/capsules/{key}/videos").json()["versions"]["v1"]
    assert v1["local_python"] and v1["local_python"]["id"] == lv["id"] and v1["sil_carla"]


def test_a_new_case_is_a_draft_capsule_until_the_test_team_sends_it(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case?by=정윤주").json()["capsule_key"]
    process_one(client.services)
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["dispatch"]["state"] == "draft" and view["stage"]["state"] == "draft" and view["stage"]["turn"] == "test"
    listed = [c for c in client.get("/v1/capsules").json()["capsules"] if c["capsule_key"] == key][0]
    assert listed["dispatch"]["state"] == "draft"

    edited = client.patch(f"/v1/capsules/{key}/dispatch", json={"by": "정윤주", "notes": "곡선 진입 직후 바깥으로 밀림", "severity": "high",
                                                                  "exclude_files": ["telemetry/local.parquet", "manifest.json"], "evidence": {"local_video": False},
                                                                  "run": {"target": "both", "repeats": 2}})
    assert edited.status_code == 200, edited.text
    d = edited.json()
    assert d["severity"] == "high" and d["exclude_files"] == ["telemetry/local.parquet"] and d["evidence"]["local_video"] is False
    assert d["run"] == {"target": "both", "repeats": 2} and d["history"][-1]["by"] == "정윤주"
    assert client.patch(f"/v1/capsules/{key}/dispatch", json={"severity": "urgent"}).status_code == 422

    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    path = next(iter(files))
    early = client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "x", "files": {path: files[path] + "\n# x\n"}})
    assert early.status_code == 409 and "전송" in early.json()["detail"]
    assert client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "local"}).status_code == 422

    sent = client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"}).json()
    assert sent["state"] == "sent" and sent["sent_by"] == "정윤주"
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["stage"]["turn"] == "dev" and view["flow"]["analyses"] and view["llm"]["provider"] == "mock" and view["llm"]["real"] is False
    assert any(e["step"] == "CapsuleSent" and e["capsule_key"] == key for e in client.get("/v1/events").json()["events"])
    assert client.patch(f"/v1/capsules/{key}/dispatch", json={"notes": "late"}).status_code == 422


def test_the_dev_team_runs_the_received_capsule_without_moving_the_case(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    client.patch(f"/v1/capsules/{key}/dispatch", json={"run": {"target": "both", "repeats": 2}})
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})
    process_one(client.services)
    out = client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "both"})
    assert out.status_code == 200, out.text
    runs = out.json()["runs"]
    carla = next(r for r in runs if r["target"] == "carla")
    local = next(r for r in runs if r["target"] == "local")
    assert local["state"] == "done" and local["verdict"] in ("PASS", "FAIL") and local["simulator"].startswith("python")
    got = claim(client)
    assert got["job"]["id"] == carla["job_id"] and got["job"]["origin"] == "capsule_run" and got["bundle"]["repeats"] == 2
    done = client.post(f"/v1/runner/jobs/{carla['job_id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"], DATA / "curve_evasive_v1_carla_run.json")},
                       headers=AUTH).json()
    assert done["state"] == "done" and "캡슐 실행" in (done["case_note"] or "")
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["flow"]["state"] == "dev_fix" and len(view["dispatch"]["runs"]) == 2
