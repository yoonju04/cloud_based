import json

import boto3


def _create(client):
    response = client.post("/api/v1/demo/carla-run", json={"tenant_id": "demo", "project_id": "aeb"})
    assert response.status_code == 200, response.text
    return response.json()


def test_p0_writes_the_carla_capsule_and_leaves_root_cause_null(client):
    body = _create(client)
    capsule = body["capsule"]
    document = body["document"]
    assert capsule["root_cause"] is None
    assert document["root_cause"] is None
    assert document["source"]["kind"] == "carla"
    assert document["source"]["sample"] is True
    assert document["failure_context"]["failure_time_s"] == 41.05
    assert document["summary_card"]["priority_module"] == "Planning"
    assert document["camera"]["frames"]
    assert document["map"]["town"] == "Town10HD_Opt"
    planning = next(item for item in body["hypotheses"] if item["dedupe_key"] == "cause:planning")
    assert planning["state"] == "proposed"
    assert "drift" in planning["rationale"]

    s3 = boto3.client("s3", region_name="us-east-1")
    key = f"demo/{capsule['id']}/rev/1/capsule.json"
    stored = json.loads(s3.get_object(Bucket="sil-capsules", Key=key)["Body"].read())
    assert stored["signals_sha256"] == document["signals_sha256"]

    package = client.get(f"/api/v1/capsules/{capsule['id']}/package")
    assert package.status_code == 200
    assert "X-Amz-Expires=900" in package.json()["presigned_url"]
    assert package.json()["expires_in"] == 900
    media = client.get("/api/v1/demo/carla-media/" + document["camera"]["frames"][0]["file"])
    assert media.status_code == 200
    assert media.content.startswith(b"\xff\xd8")


def test_a2a_revision_handoff_and_root_cause_guard(client):
    created = _create(client)
    capsule_id = created["capsule"]["id"]
    first_hash = created["document"]["signals_sha256"]
    planning = next(item for item in created["hypotheses"] if item["dedupe_key"] == "cause:planning")

    extra = client.post(
        f"/api/v1/capsules/{capsule_id}/a2a",
        json={
            "topic": "measured_speed_mps",
            "t_start": 38.0,
            "t_end": 44.0,
            "reason": "속력도 같이 보자",
            "tenant_id": "demo",
        },
    )
    assert extra.status_code == 200, extra.text
    view = extra.json()
    assert view["capsule"]["current_revision"] == 2
    assert view["capsule"]["root_cause"] is None
    request = next(item for item in view["a2a"] if item["topic"] == "measured_speed_mps")
    assert request["decision"] == "allow_presigned"
    assert request["expires_in"] == 900
    assert "measured_speed_mps" in {lane["topic"] for lane in view["document"]["trace"]["lanes"]}
    frozen = client.get(f"/api/v1/capsules/{capsule_id}/revisions/1")
    assert frozen.json()["document"]["signals_sha256"] == first_hash
    assert "measured_speed_mps" not in {lane["topic"] for lane in frozen.json()["document"]["trace"]["lanes"]}

    missing = client.post(
        f"/api/v1/capsules/{capsule_id}/a2a",
        json={"topic": "lead_distance_m", "t_start": 38, "t_end": 44, "tenant_id": "demo"},
    )
    pending = next(item for item in missing.json()["a2a"] if item["topic"] == "lead_distance_m")
    assert pending["decision_reason"] == "unrecorded_topic"
    resolved = client.post(
        f"/api/v1/a2a/{pending['id']}/resolve",
        json={"approved": True, "actor": "sil.owner"},
    )
    outcome = next(item for item in resolved.json()["a2a"] if item["id"] == pending["id"])
    assert outcome["status"] == "unavailable"
    assert outcome["presigned_url"] is None

    secret = client.post(
        f"/api/v1/capsules/{capsule_id}/a2a",
        json={"topic": "raw.camera", "t_start": 39, "t_end": 44, "tenant_id": "demo"},
    )
    camera = next(item for item in secret.json()["a2a"] if item["topic"] == "raw.camera")
    assert camera["decision"] == "needs_approval"
    assert camera["status"] == "pending"
    assert camera["presigned_url"] is None

    blocked = client.post(
        f"/api/v1/capsules/{capsule_id}/root-cause/confirm",
        json={"hypothesis_id": planning["id"], "acknowledge": True},
    )
    assert blocked.status_code == 409

    handoff = client.post(f"/api/v1/capsules/{capsule_id}/handoff", json={})
    assert handoff.status_code == 200, handoff.text
    card = handoff.json()["handoff"]["document"]
    assert card["root_cause"] is None
    names = {item["name"] for item in card["artifacts"]}
    assert {"맵", "주변 차량", "환경 Manifest", "관련 로그 및 그래프"} <= names
    town = next(item for item in card["artifacts"] if item["name"] == "맵")
    assert town["detail"]["town"] == "Town10HD_Opt"
    vehicles = next(item for item in card["artifacts"] if item["name"] == "주변 차량")
    assert vehicles["present"] is False


def test_p3_endpoints_are_explicit_stubs(client):
    simphera = client.post("/api/v1/integrations/simphera/events")
    assert simphera.status_code == 501
    assert simphera.json()["phase"] == "P3"
