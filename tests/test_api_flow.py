import json

import boto3


def _create(client):
    response = client.post("/api/v1/demo/aeb-137", json={"tenant_id": "demo", "project_id": "aeb"})
    assert response.status_code == 200, response.text
    return response.json()


def test_p0_writes_capsule_json_to_s3_and_leaves_root_cause_null(client):
    body = _create(client)
    capsule = body["capsule"]
    document = body["document"]
    assert capsule["root_cause"] is None
    assert document["root_cause"] is None
    assert document["revision"] == 1
    assert document["window"]["t_start"] == 7.4
    assert document["window"]["t_end"] == 14.4
    assert document["initial_hypothesis"]["target_module"] == "planning"
    assert "raw.camera" not in {row["topic"] for row in document["evidence"]}
    delay = [sample for sample in document["signals"] if sample["topic"] == "environment.sensor_delay_ms"]
    assert min(sample["t"] for sample in delay) >= 7.4 - 1e-6
    assert not any(sample["t"] == 4.0 for sample in delay)

    s3 = boto3.client("s3", region_name="us-east-1")
    key = f"demo/{capsule['id']}/rev/1/capsule.json"
    stored = json.loads(s3.get_object(Bucket="sil-capsules", Key=key)["Body"].read())
    assert stored["signals_sha256"] == document["signals_sha256"]
    assert stored["capsule_id"] == capsule["id"]

    package = client.get(f"/api/v1/capsules/{capsule['id']}/package")
    assert package.status_code == 200
    assert "X-Amz-Expires=900" in package.json()["presigned_url"]
    assert package.json()["expires_in"] == 900


def test_main_flow_reproduces_diagnoses_approves_and_does_not_confirm_cause(client):
    created = _create(client)
    capsule_id = created["capsule"]["id"]
    first = created["document"]

    reproduced = client.post(f"/api/v1/capsules/{capsule_id}/reproduce", json={})
    assert reproduced.status_code == 200, reproduced.text
    view = reproduced.json()
    assert view["capsule"]["current_revision"] == 2
    assert view["capsule"]["root_cause"] is None
    repro = next(item for item in view["experiments"] if item["dedupe_key"] == "repro:aeb-137")
    assert repro["execution_status"] == "succeeded"
    assert repro["verdict"] == "fail"
    assert repro["result"]["variability"] == "3/3"
    assert repro["result"]["sil_failure_time_s"] == 12.4
    assert repro["result"]["replay_failure_time_s"] == 12.5
    assert repro["result"]["open_loop_match_ratio"] == 1
    a2a = view["a2a"][0]
    assert a2a["decision"] == "allow_presigned"
    assert a2a["status"] == "fulfilled"
    assert a2a["expires_in"] == 900
    assert "X-Amz-Expires=900" in a2a["presigned_url"]
    extended = view["document"]
    assert extended["window"]["t_start"] == 2.4
    assert extended["initial_hypothesis"] == first["initial_hypothesis"]
    delay = [sample for sample in extended["signals"] if sample["topic"] == "environment.sensor_delay_ms"]
    assert any(sample["t"] == 4.0 and sample["value"] == 70 for sample in delay)

    frozen = client.get(f"/api/v1/capsules/{capsule_id}/revisions/1")
    assert frozen.status_code == 200
    assert frozen.json()["document"]["window"]["t_start"] == 7.4
    assert frozen.json()["document"]["signals_sha256"] == first["signals_sha256"]

    diagnosed = client.post(f"/api/v1/capsules/{capsule_id}/diagnose", json={})
    assert diagnosed.status_code == 200, diagnosed.text
    view = diagnosed.json()
    by_key = {item["dedupe_key"]: item for item in view["hypotheses"]}
    assert by_key["cause:perception"]["state"] == "rejected"
    assert by_key["cause:control"]["state"] == "rejected"
    assert by_key["cause:planning"]["state"] == "proposed"
    assert by_key["cause:environment"]["state"] == "rejected"
    assert "6.5" in by_key["cause:planning"]["rationale"]
    assert "3.0" in by_key["cause:planning"]["rationale"]
    swap = next(item for item in view["experiments"] if item["dedupe_key"] == "compare:planning-reference")
    assert swap["execution_status"] == "queued"
    assert swap["verdict"] is None
    assert swap["approval_status"] == "pending"
    assert swap["parent_experiment_id"] == repro["id"]
    assert view["root_cause"] is None

    blocked = client.post(f"/api/v1/experiments/{swap['id']}/run", json={})
    assert blocked.status_code == 409
    assert blocked.json()["error"] == "approval_required"

    approved = client.post(
        f"/api/v1/experiments/{swap['id']}/approval",
        json={"approved": True, "actor": "dev.planner"},
    )
    assert approved.status_code == 200, approved.text
    assert next(
        item["state"] for item in approved.json()["hypotheses"] if item["dedupe_key"] == "cause:planning"
    ) == "testing"

    ran = client.post(f"/api/v1/experiments/{swap['id']}/run", json={"actor": "dev.planner"})
    assert ran.status_code == 200, ran.text
    view = ran.json()
    finished = next(item for item in view["experiments"] if item["id"] == swap["id"])
    assert finished["execution_status"] == "succeeded"
    assert finished["verdict"] == "pass"
    assert finished["result"]["implementation"] == "local-stub"
    planning = next(item for item in view["hypotheses"] if item["dedupe_key"] == "cause:planning")
    assert planning["state"] == "supported"
    assert view["root_cause"] is None
    assert view["capsule"]["root_cause"] is None

    early = client.post(
        f"/api/v1/capsules/{capsule_id}/root-cause/confirm",
        json={"hypothesis_id": planning["id"], "acknowledge": False},
    )
    assert early.status_code == 400

    handoff = client.post(f"/api/v1/capsules/{capsule_id}/handoff", json={})
    assert handoff.status_code == 200, handoff.text
    card = handoff.json()["handoff"]
    assert card["document"]["root_cause"] is None
    assert card["document"]["to_team"] == "판단팀"
    assert card["acceptance_status"] == "pending"
    assert card["notification"]["receipts"][0]["delivered"] is False
    states = [item["asl_state"] for item in handoff.json()["audit"]]
    assert "WaitForGpuApproval" in states
    assert "RunSimulation" in states
    assert states.index("WaitForGpuApproval") < states.index("RunSimulation")

    confirmed = client.post(
        f"/api/v1/capsules/{capsule_id}/root-cause/confirm",
        json={"hypothesis_id": planning["id"], "acknowledge": True, "actor": "dev.planner"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["root_cause"] == planning["id"]


def test_confidential_and_unrecorded_requests_wait_for_a_person(client):
    capsule_id = _create(client)["capsule"]["id"]
    secret = client.post(
        f"/api/v1/capsules/{capsule_id}/a2a",
        json={"topic": "raw.camera", "t_start": 0, "t_end": 1, "reason": "원본 영상", "tenant_id": "demo"},
    )
    assert secret.status_code == 200, secret.text
    request = secret.json()["a2a"][0]
    assert request["decision"] == "needs_approval"
    assert request["decision_reason"] == "confidential_topic"
    assert request["status"] == "pending"
    assert request["presigned_url"] is None
    assert secret.json()["capsule"]["flow_state"] == "WaitForDataApproval"
    assert secret.json()["capsule"]["current_revision"] == 1

    denied = client.post(f"/api/v1/a2a/{request['id']}/resolve", json={"approved": False, "actor": "sil.owner"})
    assert denied.status_code == 200
    assert denied.json()["a2a"][0]["status"] == "denied"
    assert denied.json()["capsule"]["current_revision"] == 1

    missing = client.post(
        f"/api/v1/capsules/{capsule_id}/a2a",
        json={"topic": "map.raw_hdmap", "t_start": 0, "t_end": 1, "tenant_id": "demo"},
    )
    pending = next(item for item in missing.json()["a2a"] if item["topic"] == "map.raw_hdmap")
    assert pending["decision_reason"] == "unrecorded_topic"
    resolved = client.post(
        f"/api/v1/a2a/{pending['id']}/resolve",
        json={"approved": True, "actor": "sil.owner"},
    )
    assert resolved.status_code == 200, resolved.text
    outcome = next(item for item in resolved.json()["a2a"] if item["id"] == pending["id"])
    assert outcome["status"] == "unavailable"
    assert outcome["presigned_url"] is None
    assert resolved.json()["capsule"]["current_revision"] == 1

    wrong_tenant = client.post(
        f"/api/v1/capsules/{capsule_id}/a2a",
        json={"topic": "environment.sensor_delay_ms", "t_start": 0, "t_end": 1, "tenant_id": "other"},
    )
    denied_row = next(item for item in wrong_tenant.json()["a2a"] if item["topic"] == "environment.sensor_delay_ms")
    assert denied_row["decision"] == "deny"
    assert denied_row["status"] == "denied"


def test_p3_endpoints_are_explicit_stubs(client):
    simphera = client.post("/api/v1/integrations/simphera/events")
    assert simphera.status_code == 501
    assert simphera.json()["phase"] == "P3"
    permissions = client.post("/api/v1/integrations/permissions/check")
    assert permissions.status_code == 501
