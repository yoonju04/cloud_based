"""workflow-v2: package -> SIL -> AI analysis -> dev fix -> rerun -> conclusion, through the API."""

import json

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import codeflow
from handoff.resources import Settings, build_services
from handoff.sandbox import read_source, run_jobs
from handoff.workflow import process_one
from tests.test_harness import FIXTURES

RECORDS = api.SIMPHERA_RUNS


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    client = TestClient(api.create_app(services))

    def open_case(run_id: str) -> str:
        key = client.post(f"/v1/integrations/simphera/runs/{run_id}").json()["capsule_key"]
        client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
        process_one(services)
        return key

    return client, open_case


def test_the_sandbox_runs_an_edit_without_touching_the_file():
    path = "sil-failure-platform/fidelity/stack.py"
    before = read_source(path)
    edited = before.replace("IN_PATH_M = 1.8", "IN_PATH_M = 2.6")
    jobs = [{"id": "sil", "scenario": "cut_in", "value": 14.0, "seed": 0, "realism": "sil"}]
    assert run_jobs({}, jobs)[0]["result"]["verdict"] == "FAIL"
    assert run_jobs({path: edited}, jobs)[0]["result"]["verdict"] == "PASS"
    assert read_source(path) == before
    with pytest.raises(ValueError):
        run_jobs({"sil-failure-platform/fidelity/run.py": "x = 1"}, jobs)


def test_cut_in_analysis_names_lines_and_a_change_that_was_tried(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["stage"]["index"] == 3 and view["stage"]["turn"] == "dev"
    flow = view["flow"]
    assert flow["package"]["version"] == "v1" and flow["package"]["seed"] == 0
    analysis = flow["analyses"][0]
    assert analysis["cause"]["kind"] == "code_robustness" and "브레이크" in analysis["cause"]["text"]
    assert analysis["suspect"]["path"].endswith("fidelity/stack.py") and analysis["suspect"]["lines"]
    suggestion = analysis["suggestion"]
    assert (suggestion["name"], suggestion["to"], suggestion["passes"]) == ("IN_PATH_M", "2.6", True)
    assert "+IN_PATH_M = 2.6" in suggestion["patch"]
    audit = client.get(f"/v1/capsules/{key}/audit").json()["entries"]
    assert {"a2a.handoff", "a2a.hypothesis", "analysis"} <= {a["tool_name"] for a in audit}


def test_a_fix_that_does_not_help_loops_back_and_the_suggested_one_passes(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    planning = codeflow.PLANNING
    assert client.post(f"/v1/capsules/{key}/reruns", json={"by": "정윤주"}).status_code == 409  # dev's turn first
    assert client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "x", "files": {planning: files[planning]}}).status_code == 422
    broken = client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "x", "files": {planning: files[planning] + "\ndef (:\n"}})
    assert broken.status_code == 422 and "문법 오류" in broken.json()["detail"]

    v2 = codeflow.with_constant(files[planning], "TTC_THRESHOLD_S", "2.0")
    sent = client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "TTC 문턱 올림", "files": {planning: v2}}).json()
    assert sent["stage"]["turn"] == "test" and sent["flow"]["current"] == "v2"
    assert "+TTC_THRESHOLD_S = 2.0" in sent["flow"]["versions"][-1]["patch"]
    after = client.post(f"/v1/capsules/{key}/reruns", json={"by": "정윤주"}).json()
    assert after["stage"]["index"] == 3 and after["flow"]["round"] == 2  # FAIL -> back to the analysis and the dev team
    assert [r["verdict"] for r in after["flow"]["reruns"]] == ["FAIL", "FAIL"]
    again = after["flow"]["analyses"][-1]
    assert again["version"] == "v2" and any("제동 시점을 바꾸지 못했어요" in p for p in again["proofs"])
    # The same experiments as rows for the page: one per sentence, the v2 one marked as what matters.
    assert len(again["experiments"]) == len(again["proofs"]) and again["onset"]["sil"] is not None
    assert {"test": "v2 변경 후 재실행", "means": "다른 곳이 원인", "key": True}.items() <= again["experiments"][-1].items()

    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    fix = codeflow.with_constant(files[again["suggestion"]["path"]], again["suggestion"]["name"], again["suggestion"]["to"])
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "AI 제안 적용", "files": {again["suggestion"]["path"]: fix}})
    done = client.post(f"/v1/capsules/{key}/reruns", json={"by": "정윤주"}).json()
    assert done["stage"]["state"] == "passed" and done["flow"]["reruns"][-1]["verdict"] == "PASS"
    runs = client.get(f"/v1/capsules/{key}/replay").json()["runs"]
    assert {"local", "sil", "v3-server-sil", "v1-server-sil"} <= {r["id"] for r in runs}
    events = [e["step"] for e in client.get("/v1/events").json()["events"]]
    assert events.count("RerunDone") == 2 and events.count("VersionSent") == 2


def test_hidden_stopped_car_gets_its_own_fix(case):
    client, open_case = case
    key = open_case("hidden_stopped_car_carla_sil")
    suggestion = client.get(f"/v1/capsules/{key}").json()["flow"]["analyses"][0]["suggestion"]
    assert (suggestion["name"], suggestion["to"], suggestion["passes"]) == ("CONFIRM_HITS", "2", True)


def test_a_carla_upload_is_checked_with_korean_reasons(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    stack = codeflow.STACK
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "경로 기준 넓힘", "files": {stack: codeflow.with_constant(files[stack], "IN_PATH_M", "2.6")}})
    wrong = json.loads((RECORDS / "cut_in_carla_sil.json").read_text(encoding="utf-8"))
    refused = client.post(f"/v1/capsules/{key}/reruns/carla", json=wrong)
    assert refused.status_code == 422 and "이 케이스용으로 만든 파일이 아니에요" in refused.json()["detail"]
    assert client.post(f"/v1/capsules/{key}/reruns/carla", json={"a": 1}).status_code == 422

    from handoff.sandbox import run_in_process

    bundle = client.get(f"/v1/capsules/{key}/bundle").json()
    [out] = run_in_process(bundle["overrides"], [{"id": "sil", "scenario": "cut_in", "value": 14.0, "seed": 0, "realism": "sil", "backend": "python"}])
    run = out["result"] | {"simulator": "carla (Town04, test)", "handoff_rerun": {"capsule_key": key, "version": "v2", "code_sha": bundle["code_sha"]}}
    taken = client.post(f"/v1/capsules/{key}/reruns/carla", json=run).json()
    assert taken["stage"]["state"] == "passed" and taken["flow"]["reruns"][-1]["source"] == "carla_pc"
