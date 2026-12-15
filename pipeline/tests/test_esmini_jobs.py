"""esmini job queue: the case page asks, the developer's PC runs esmini (local + SIL conditions), the page shows both."""

import json
import os

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import esmini_jobs, rerun_local
from handoff.resources import Settings, build_services
from handoff.workflow import process_one

TOKEN = "test-runner-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    monkeypatch.setenv(esmini_jobs.TOKEN_ENV, TOKEN)
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    c = TestClient(api.create_app(services))
    c.services = services
    c.tmp = tmp_path
    return c


def case(client) -> str:
    key = client.post("/v1/integrations/simphera/runs/cut_in_carla_sil").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    return key


def claim(client) -> dict:
    got = client.post("/v1/esmini-runner/claim", json={"runner_id": "dev-1", "name": "개발자 PC", "info": {"esmini": "v3.12.1"}}, headers=AUTH).json()["claimed"]
    assert got is not None
    return got


def runs_for(client, bundle: dict, backend: str) -> dict:
    """What runner/esmini_runner.py uploads: rerun_local's JSON for each level."""
    (client.tmp / "bundle.json").write_text(json.dumps(bundle), encoding="utf-8")
    out = {}
    for level in ("local", "sil"):
        path = client.tmp / f"{level}.json"
        assert rerun_local.main([str(client.tmp / "bundle.json"), "--backend", backend, "--level", level, "-o", str(path)]) == 0
        out[level] = json.loads(path.read_text(encoding="utf-8"))
    return out


def test_runner_endpoints_need_the_token(client, monkeypatch):
    assert client.post("/v1/esmini-runner/claim", json={"runner_id": "x"}).status_code == 401
    monkeypatch.delenv(esmini_jobs.TOKEN_ENV)
    assert client.post("/v1/esmini-runner/claim", json={"runner_id": "x"}, headers=AUTH).status_code == 503


def test_case_page_queues_the_version_and_the_pc_result_comes_back(client):
    key = case(client)
    job = client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈"}).json()
    assert job["state"] == "queued" and job["version"] == "v1" and job["recorded"]["verdict"] == "FAIL"
    st = client.get(f"/v1/esmini/status?capsule_key={key}").json()
    assert st["online"] is False and st["jobs"][0]["id"] == job["id"]
    # the CARLA runner never takes it
    assert client.post("/v1/runner/claim", json={"runner_id": "pc-1"}, headers=AUTH).json()["claimed"] is None
    got = claim(client)
    assert got["bundle"]["capsule_key"] == key and got["bundle"]["code_sha"] == job["code_sha"] and got["levels"] == ["local", "sil"]
    assert client.get("/v1/esmini/status").json()["online"] is True
    runs = runs_for(client, got["bundle"], "python")
    for run in runs.values():
        run["simulator"] = "esmini"  # the PC runs esmini; the queue logic is what this test is about
    done = client.post(f"/v1/esmini-runner/jobs/{job['id']}/result", json={"runner_id": "dev-1", "runs": runs, "info": {"host": "DEV-PC"}}, headers=AUTH).json()
    assert done["state"] == "done", done["message"]
    assert done["results"]["local"]["verdict"] == "PASS" and done["results"]["sil"]["verdict"] == "FAIL"
    assert any("내 PC에서 다시 일어났어요" in line for line in done["analysis"])
    assert any("클라우드 SIL 기록" in line for line in done["analysis"])


def test_suggestion_variant_carries_the_ai_change(client):
    key = case(client)
    view = client.get(f"/v1/capsules/{key}").json()
    if not any(a.get("suggestion") for a in view["flow"]["analyses"]):
        pytest.skip("no AI suggestion for this case")
    plain = client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈"}).json()
    ai = client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈", "variant": "suggestion"}).json()
    assert ai["code_sha"] != plain["code_sha"] and "AI 제안" in ai["label"]


def test_a_result_that_is_not_esmini_or_other_code_fails_the_job(client):
    key = case(client)
    job = client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈"}).json()
    got = claim(client)
    runs = runs_for(client, got["bundle"], "python")
    done = client.post(f"/v1/esmini-runner/jobs/{job['id']}/result", json={"runner_id": "dev-1", "runs": runs}, headers=AUTH).json()
    assert done["state"] == "failed" and "esmini 결과가 아니에요" in done["message"]

    client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈"})
    got = claim(client)
    runs = runs_for(client, {**got["bundle"], "code_sha": "deadbeef"}, "python")
    for run in runs.values():
        run["simulator"] = "esmini"
    done = client.post(f"/v1/esmini-runner/jobs/{got['job']['id']}/result", json={"runner_id": "dev-1", "runs": runs}, headers=AUTH).json()
    assert done["state"] == "failed" and "코드" in done["message"]


def test_runner_failure_shows_on_the_page_and_unknown_cases_are_refused(client):
    key = case(client)
    client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈"})
    got = claim(client)
    client.post(f"/v1/esmini-runner/jobs/{got['job']['id']}/fail", json={"runner_id": "dev-1", "reason": "esmini 라이브러리를 찾지 못했어요"}, headers=AUTH)
    assert client.get(f"/v1/esmini/status?capsule_key={key}").json()["jobs"][0]["state"] == "failed"
    assert client.post("/v1/capsules/cap_nope/esmini-jobs", json={"by": "전수빈"}).status_code == 409


@pytest.mark.skipif(not os.environ.get("ESMINI_LIB_PATH"), reason="needs esmini (ESMINI_LIB_PATH)")
def test_real_esmini_reproduces_the_cut_in_failure(client):
    key = case(client)
    client.post(f"/v1/capsules/{key}/esmini-jobs", json={"by": "전수빈"})
    got = claim(client)
    runs = runs_for(client, got["bundle"], "esmini")
    done = client.post(f"/v1/esmini-runner/jobs/{got['job']['id']}/result", json={"runner_id": "dev-1", "runs": runs}, headers=AUTH).json()
    assert done["state"] == "done" and done["results"]["local"]["verdict"] == "PASS" and done["results"]["sil"]["verdict"] == "FAIL"
