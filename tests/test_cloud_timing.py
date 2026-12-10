import pytest

from adapters.replay_adapter import timeline_from_telemetry
from evaluation.scenario_runner import run
from our_product.evidence_agent import investigate
from sim_stack.esmini_aeb import esmini_home


def test_same_stack_passes_locally_and_fails_under_cloud_load():
    local = run(simulator="kinematic", workload="local")["assertion"]
    cloud = run(simulator="kinematic", workload="cloud_contention")["assertion"]
    assert local["verdict"] == "PASS" and local["min_gap_m"] > 1.0
    assert cloud["verdict"] == "FAIL"


def test_capsule_context_brings_the_failure_back_at_the_same_time():
    cloud = run(simulator="kinematic", workload="cloud_contention")
    timeline = timeline_from_telemetry(cloud["perception"], cloud["planning"])
    replay = run(simulator="kinematic", timeline=timeline)
    assert replay["assertion"]["verdict"] == "FAIL"
    assert replay["assertion"]["failure_time_s"] == pytest.approx(cloud["assertion"]["failure_time_s"], abs=0.01)
    assert run(simulator="kinematic", timeline=timeline, consumption="latest")["assertion"]["verdict"] == "PASS"
    assert run(simulator="kinematic", timeline=timeline, staleness_guard=True)["assertion"]["verdict"] == "PASS"


def test_evidence_agent_finds_stale_consumption_without_being_told():
    report = investigate(run(simulator="kinematic", workload="cloud_contention"))
    keys = {f.key: f.state for f in report.findings}
    assert keys["planning_input_staleness"] == "proposed"
    assert keys["control_tracking"] == "rejected"
    assert report.stale and report.stale[0]["consumed"] < report.stale[0]["latest"]
    assert report.window["t_start"] < report.stale[0]["t"] < report.window["t_end"]


def test_api_flow_from_cloud_failure_to_handoff(client):
    created = client.post("/api/v1/demo/cloud-sil", json={})
    assert created.status_code == 200, created.text
    body = created.json()
    cid = body["capsule"]["id"]
    assert body["document"]["source"]["kind"] == "timing"
    assert set(body["document"]["capsule_files"]) >= {"manifest.json", "execution_timeline.json", "replay_test.py"}

    body = client.post(f"/api/v1/capsules/{cid}/reproduce", json={}).json()
    repro = next(e for e in body["experiments"] if e["mode"] == "open_loop")
    verdicts = {row["run"]: row["verdict"] for row in repro["result"]["rows"]}
    assert verdicts == {"클라우드 SIL": "FAIL", "로컬 재실행 (맥락 없음)": "PASS", "로컬 재생 (캡슐 맥락)": "FAIL"}

    body = client.post(f"/api/v1/capsules/{cid}/diagnose", json={}).json()
    for exp in [e for e in body["experiments"] if e["mode"] == "replay"]:
        client.post(f"/api/v1/experiments/{exp['id']}/approval", json={"approved": True, "actor": "dev.lead"})
        body = client.post(f"/api/v1/experiments/{exp['id']}/run", json={}).json()
    states = {h["dedupe_key"]: h["state"] for h in body["hypotheses"]}
    assert states["cause:planning_input_staleness"] == "supported"
    assert states["cause:perception_latency"] == "rejected"
    assert states["cause:planning_logic"] == "rejected"
    assert states["cause:control_tracking"] == "rejected"
    assert body["root_cause"] is None

    body = client.post(f"/api/v1/capsules/{cid}/handoff", json={}).json()
    card = body["handoff"]["document"]
    assert card["to_team"] == "개발팀"
    assert "대역" in " ".join(card["uncertainties"])


@pytest.mark.skipif(esmini_home() is None, reason="ESMINI_HOME 없음")
def test_esmini_agrees_with_the_stand_in():
    from evaluation.scenario_runner import run_isolated

    cloud = run_isolated(workload="cloud_contention")
    timeline = timeline_from_telemetry(cloud["perception"], cloud["planning"])
    assert run_isolated(workload="local")["assertion"]["verdict"] == "PASS"
    assert cloud["assertion"]["verdict"] == "FAIL"
    assert run_isolated(timeline=timeline)["assertion"]["failure_time_s"] == cloud["assertion"]["failure_time_s"]


def test_budget_sends_code_defects_to_dev_and_unrealistic_load_to_sil(client):
    routes = {}
    for workload in ("cloud_contention", "cloud_overload"):
        body = client.post("/api/v1/demo/cloud-sil", json={"workload": workload}).json()
        cid = body["capsule"]["id"]
        assert body["document"]["timing_budget"]["classification"] == (
            "code_defect" if workload == "cloud_contention" else "environment_problem")
        client.post(f"/api/v1/capsules/{cid}/reproduce", json={})
        body = client.post(f"/api/v1/capsules/{cid}/diagnose", json={}).json()
        for exp in [e for e in body["experiments"] if e["mode"] == "replay"]:
            client.post(f"/api/v1/experiments/{exp['id']}/approval", json={"approved": True, "actor": "dev.lead"})
            body = client.post(f"/api/v1/experiments/{exp['id']}/run", json={}).json()
        verdicts = {e["changeset"]["experiment"]: e["verdict"] for e in body["experiments"] if e["mode"] == "replay"}
        states = {h["dedupe_key"]: h["state"] for h in body["hypotheses"]}
        card = client.post(f"/api/v1/capsules/{cid}/handoff", json={}).json()["handoff"]["document"]
        routes[workload] = (verdicts, states, card["to_team"])
    verdicts, states, team = routes["cloud_contention"]
    assert verdicts == {"budget-clamp": "fail", "consume-latest": "pass", "staleness-guard": "pass"}
    assert states["cause:environment_timing"] == "rejected" and states["cause:planning_input_staleness"] == "supported"
    assert team == "개발팀"
    verdicts, states, team = routes["cloud_overload"]
    assert verdicts == {"budget-clamp": "pass"}
    assert states["cause:environment_timing"] == "supported"
    assert team.startswith("SIL 팀")


def test_llm_agents_fall_back_without_a_key(client):
    from our_product import llm_investigator, llm_reproducer

    cloud = run(simulator="kinematic", workload="cloud_contention")
    out = llm_investigator.investigate(cloud, api_key="", model="m")
    assert out["used"] is False
    from our_product import capsule_builder

    files = capsule_builder.build(cloud, investigate(cloud), run_id="T", environment={"label": "t"})
    assert llm_reproducer.reproduce(files, lambda **kw: run(**kw), simulator="kinematic", api_key="")["used"] is False
