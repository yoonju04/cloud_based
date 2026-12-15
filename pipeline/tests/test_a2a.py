"""A2A between the test-team agent and the dev-team agent (handoff/a2a.py), through the API."""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import codeflow
from handoff.resources import Settings, build_services
from handoff.workflow import process_one

RECORD = api.SIMPHERA_RUNS / "cut_in_carla_sil.json"


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    client = TestClient(api.create_app(services))
    key = client.post("/v1/integrations/simphera/runs/cut_in_carla_sil").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(services)
    return client, key


def tasks(client, key):
    return client.get(f"/v1/capsules/{key}/a2a/tasks").json()["tasks"]


def rpc(client, agent, method, params, rid=1):
    return client.post(f"/v1/a2a/{agent}", json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).json()


def claims_of(task):
    summary = next(a for a in task["response"]["result"]["artifacts"] if a["name"] == "summary_ko")
    return next(p for p in summary["parts"] if p["type"] == "data")["data"]["claims"]


def test_agent_cards_describe_both_agents_and_their_skills(case):
    client, _ = case
    test = client.get("/v1/a2a/test/.well-known/agent.json").json()
    dev = client.get("/v1/a2a/dev/.well-known/agent.json").json()
    assert [s["id"] for s in test["skills"]] == ["request_evidence"] and [s["id"] for s in dev["skills"]] == ["explain_change"]
    assert test["url"].endswith("/v1/a2a/test") and test["capabilities"]["streaming"] is False and test["protocolVersion"]
    assert {a["card_url"] for a in client.get("/v1/a2a/agents").json()["agents"]} == {"/v1/a2a/test/.well-known/agent.json", "/v1/a2a/dev/.well-known/agent.json"}
    assert client.get("/v1/a2a/nobody/.well-known/agent.json").status_code == 404


def test_a_case_that_opens_makes_the_dev_agent_ask_for_evidence_from_the_real_record(case):
    client, key = case
    [task] = tasks(client, key)
    assert (task["from_agent"], task["to_agent"], task["skill"], task["state"], task["trigger"]) == ("dev", "test", "request_evidence", "completed", "case_opened")
    assert task["request"]["method"] == "tasks/send" and task["request"]["params"]["message"]["parts"][1]["data"]["skill"] == "request_evidence"
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    claims = claims_of(task)
    assert claims and all(c["source"]["file"] and c["source"]["pointer"] for c in claims)  # every claim cites its source
    assert claims[0]["source"] == {"file": "fidelity/records/cut_in_carla_sil.json", "pointer": "contact_s, contact_speed_mps"}
    assert f"{record['contact_s']}초" in claims[0]["text"] and f"{record['brake_request_s']}초" in claims[1]["text"]
    # every [n] in the summary text has a claim
    assert task["summary"].count("[") == len(claims)
    result = task["response"]["result"]
    meta = result["metadata"]
    assert meta["window"]["from_s"] == pytest.approx(record["contact_s"] - 2.0) and meta["window"]["to_s"] == pytest.approx(record["contact_s"] + 0.5)
    trace = next(a for a in result["artifacts"] if a["name"] == "trace_excerpt")
    uri = next(p for p in trace["parts"] if p["type"] == "file" and p["file"]["name"] == "trace_excerpt.csv")["file"]["uri"]
    rows = list(csv.DictReader(io.StringIO(client.get(uri).text)))
    assert rows and all(meta["window"]["from_s"] - 1e-9 <= float(r["t"]) <= meta["window"]["to_s"] + 1e-9 for r in rows)
    for r in rows[::10]:  # the row index points at the record's own tick
        tick = record["ticks"][int(r["row"])]
        assert float(r["t"]) == tick["t"] and float(r["ego_speed"]) == tick["ego_speed"] and float(r["Other.gap"]) == tick["cars"]["Other"]["gap"]
    clip = next(a for a in result["artifacts"] if a["name"] == "video_clip")["parts"][0]["data"]
    assert clip["code_sha"] == codeflow.digest(json.dumps({}, sort_keys=True)) and clip["url"].startswith("/v1/videos/")
    assert client.get("/v1/a2a/tasks/" + task["id"] + "/artifacts/nope.txt").status_code == 404


def test_json_rpc_errors_and_tasks_get(case):
    client, key = case
    wrong = rpc(client, "test", "tasks/send", {"sessionId": key, "message": {"parts": [{"type": "data", "data": {"skill": "explain_change"}}]}})
    assert wrong["error"]["code"] == -32602
    assert rpc(client, "test", "tasks/cancel", {})["error"]["code"] == -32601
    assert client.post("/v1/a2a/test", json={"id": 3, "method": "tasks/send"}).json()["error"]["code"] == -32600
    asked = rpc(client, "test", "tasks/send", {"id": "task-mine", "sessionId": key, "metadata": {"from_agent": "dev"}, "message": {"role": "user", "parts": [
        {"type": "data", "data": {"skill": "request_evidence", "run": "local", "window": {"around": "brake_request", "before_s": 0.5, "after_s": 0.5}, "signals": ["ego_speed", "ttc"]}}]}})
    task = asked["result"]
    assert task["id"] == "task-mine" and task["status"]["state"] == "completed" and task["metadata"]["signals"] == ["ego_speed", "ttc"]
    assert rpc(client, "test", "tasks/get", {"id": "task-mine"})["result"]["id"] == "task-mine"
    assert rpc(client, "test", "tasks/get", {"id": "nope"})["error"]["code"] == -32001
    missing = rpc(client, "test", "tasks/send", {"sessionId": key, "message": {"parts": [{"type": "data", "data": {"skill": "request_evidence", "version": "v9"}}]}})
    assert missing["result"]["status"]["state"] == "failed" and "v9" in missing["result"]["status"]["message"]["parts"][0]["text"]
    assert len(tasks(client, key)) == 3  # the automatic one, task-mine, and the failed one


def test_a_new_version_makes_the_test_agent_ask_what_changed_and_a_failed_rerun_brings_evidence(case):
    client, key = case
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    edited = files[codeflow.STACK].replace("IN_PATH_M = 1.8", "IN_PATH_M = 1.8  # unchanged value, a comment only")
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "주석만", "files": {codeflow.STACK: edited}})
    explain = tasks(client, key)[-1]
    assert (explain["from_agent"], explain["to_agent"], explain["skill"], explain["trigger"]) == ("test", "dev", "explain_change", "version_sent")
    assert all(c["source"]["file"] for c in claims_of(explain)) and "주석만" in explain["summary"]
    client.post(f"/v1/capsules/{key}/reruns", json={"by": "정윤주"})
    evidence = tasks(client, key)[-1]
    assert (evidence["skill"], evidence["trigger"], evidence["state"]) == ("request_evidence", "rerun_failed", "completed")
    assert evidence["response"]["result"]["metadata"]["source"] == "reruns/v2-server.json"
    assert claims_of(evidence)[0]["source"]["file"] == "reruns/v2-server.json"

    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    fixed = files[codeflow.STACK].replace("IN_PATH_M = 1.8", "IN_PATH_M = 2.6")
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "AI 제안 적용", "files": {codeflow.STACK: fixed}})
    explain = tasks(client, key)[-1]
    params = next(a for a in explain["response"]["result"]["artifacts"] if a["name"] == "changed_parameters")["parts"][0]["data"]["parameters"]
    assert [(p["name"], p["from"], p["to"]) for p in params] == [("IN_PATH_M", "1.8", "2.6")] and params[0]["used_at"]
    diff = next(a for a in explain["response"]["result"]["artifacts"] if a["name"] == "changes")["parts"][0]["file"]["uri"]
    assert "+IN_PATH_M = 2.6" in client.get(diff).text
    assert any("AI 분석이 제안한 것과 같아요" in c["text"] for c in claims_of(explain))


def test_an_upload_makes_the_test_agent_ask_for_the_change(case):
    client, key = case
    source = client.get(f"/v1/capsules/{key}/code").json()["files"][codeflow.STACK].replace("CONFIRM_HITS = 3", "CONFIRM_HITS = 2")
    up = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "stack.py", "content": source}).json()
    explain = tasks(client, key)[-1]
    assert (explain["skill"], explain["trigger"]) == ("explain_change", "code_uploaded")
    assert explain["request"]["params"]["message"]["parts"][1]["data"]["upload_id"] == up["id"]
    params = next(a for a in explain["response"]["result"]["artifacts"] if a["name"] == "changed_parameters")["parts"][0]["data"]["parameters"]
    assert ("CONFIRM_HITS", "3", "2") in [(p["name"], p["from"], p["to"]) for p in params]
