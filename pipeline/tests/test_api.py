import json
from pathlib import Path

from fastapi.testclient import TestClient

from handoff.api import create_app
from handoff.convert import load_capsule_dir
from handoff.db import DiagnosisRecord
from handoff.resources import DLQ_NAME, QUEUE_NAME, Settings, build_services
from handoff.workflow import process_one

ROOT = Path(__file__).resolve().parents[1]
CUT_IN = ROOT / "fixtures" / "capsules" / "cut_in_gap_m_14_seed1"


def _body(folder: Path) -> dict:
    capsule = load_capsule_dir(folder)
    return {
        "manifest": json.loads(capsule.manifest.model_dump_json()),
        "result": json.loads(capsule.result.model_dump_json()),
        "local_csv": (folder / "telemetry" / "local.csv").read_text(encoding="utf-8"),
        "sil_csv": (folder / "telemetry" / "sil.csv").read_text(encoding="utf-8"),
    }


def test_ingest_is_idempotent_and_the_diagnosis_is_readable(tmp_path):
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db", llm_provider="mock"))
    client = TestClient(create_app(services))
    body = _body(CUT_IN)

    queued = client.post("/v1/capsules", json=body)
    assert queued.status_code == 202
    assert queued.json()["status"] == "queued"
    key = queued.json()["capsule_key"]
    assert services.queue.depth(QUEUE_NAME) == 1

    duplicate = client.post("/v1/capsules", json=body)
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "in_progress"
    assert services.queue.depth(QUEUE_NAME) == 1

    assert process_one(services)
    stored = client.get(f"/v1/capsules/{key}")
    assert stored.status_code == 200
    payload = stored.json()
    assert payload["status"] == "diagnosed"
    assert payload["idempotency_key"] == key
    assert payload["diagnoses"]["rules"]["primary_layer"] == "control"
    assert payload["diagnoses"]["agent"]["primary_layer"] == "control"
    assert payload["diagnoses"]["agent"]["hypotheses"][0]["layer"] == "control"
    assert payload["diagnoses"]["agent"]["hypotheses"][0]["evidence_ids"]

    again = client.post("/v1/capsules", json=body)
    assert again.json()["status"] == "already_processed"
    assert process_one(services) is False
    with services.sessions() as session:
        assert session.query(DiagnosisRecord).filter(DiagnosisRecord.capsule_key == key).count() == 2

    audit = client.get(f"/v1/capsules/{key}/audit").json()["entries"]
    tools = [row for row in audit if row["actor"] == "sender"]
    assert any(row["decision"] == "deny" for row in tools)
    assert any(row["tool_name"] == "CheckIdempotency" for row in audit)
    listed = client.get("/v1/capsules").json()["capsules"]
    assert listed[0]["capsule_key"] == key
    parquet = services.objects.get_bytes(f"demo/{key}/telemetry/sil.parquet")
    assert parquet.startswith(b"PAR1")

    tampered = json.loads(json.dumps(body))
    tampered["manifest"]["capsule_key"] = "cap_not_the_identity"
    tampered["manifest"]["idempotency_key"] = "cap_not_the_identity"
    rejected = client.post("/v1/capsules", json=tampered)
    assert rejected.status_code == 422


def test_poison_message_lands_in_the_dead_letter_queue(tmp_path):
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db", llm_provider="mock"))
    services.queue.publish(QUEUE_NAME, {"source": "test", "detail-type": "CapsuleSubmitted", "detail": {"attempt": 1}})
    for _ in range(3):
        assert process_one(services)
    assert services.queue.depth(QUEUE_NAME) == 0
    assert services.queue.depth(DLQ_NAME) == 1
    assert "MissingCapsule" in services.queue.queues[DLQ_NAME][0]["dlq_reason"]
