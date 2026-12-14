"""Routes the screen needs: the SIMPHERA stand-in and the notification events."""

import json

from fastapi.testclient import TestClient

import handoff.api as api
from handoff.resources import Settings, build_services
from handoff.workflow import process_one
from tests.test_harness import FIXTURES


def _client(tmp_path, monkeypatch):
    sil = json.loads((FIXTURES / "fidelity" / "cut_in_sil_python.json").read_text(encoding="utf-8"))
    local = json.loads((FIXTURES / "fidelity" / "cut_in_local_python.json").read_text(encoding="utf-8"))
    sil["simulator"] = local["simulator"] = "carla (test)"
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "cut_in_carla_sil.json").write_text(json.dumps(sil), encoding="utf-8")
    monkeypatch.setattr(api, "SIMPHERA_RUNS", runs)
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    return TestClient(api.create_app(services)), services, local


def test_a_sil_run_from_simphera_becomes_a_capsule_and_each_handoff_is_an_event(tmp_path, monkeypatch):
    client, services, local = _client(tmp_path, monkeypatch)
    listed = client.get("/v1/integrations/simphera/runs").json()["runs"]
    assert [(r["run_id"], r["verdict"]) for r in listed] == [("cut_in_carla_sil", "FAIL")]
    assert client.post("/v1/integrations/simphera/runs/nope").status_code == 404
    assert client.post("/v1/integrations/simphera/runs/..%2Fhandoff").status_code == 404

    pulled = client.post("/v1/integrations/simphera/runs/cut_in_carla_sil")
    assert pulled.status_code == 202
    key = pulled.json()["capsule_key"]
    assert client.get("/v1/events").json()["events"] == []  # nothing for a person until it is diagnosed
    process_one(services)

    summary = client.get("/v1/capsules").json()["capsules"][0]
    assert summary["verdicts"] == {"local": "PASS", "sil": "FAIL"} and summary["sil_simulator"] == "waiting_for_approval"
    url = f"/v1/capsules/{key}/sil-simulator"
    client.post(f"{url}/decision", json={"approved": True, "by": "전수빈"})
    client.post(f"{url}/result", json=local)

    events = client.get("/v1/events").json()["events"]
    # AnalysisReady is the workflow-v2 notice that the AI analysis reached the development team.
    assert [e["step"] for e in events] == ["SilSimulatorResult", "Approval", "AnalysisReady", "PersistHypotheses"]
    assert events[1]["reason"] == "전수빈: approved" and events[0]["scenario"] == "cut_in"
    assert [e["step"] for e in client.get(f"/v1/events?after={events[1]['id']}").json()["events"]] == ["SilSimulatorResult"]
    assert client.get("/v1/events", headers={"x-tenant": "other"}).json()["events"] == []
