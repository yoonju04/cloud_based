"""SQS and S3 backends against moto's in-process AWS fakes.

Skipped when moto is not installed: pip install -r requirements-dev.txt
"""

from __future__ import annotations

import pytest

moto = pytest.importorskip("moto")
boto3 = pytest.importorskip("boto3")

from handoff.resources import (  # noqa: E402
    DLQ_NAME,
    QUEUE_NAME,
    MemoryObjectStore,
    MemoryQueue,
    RedisQueue,
    S3ObjectStore,
    Settings,
    SQSQueue,
    build_object_store,
    build_queue,
)

REGION = "us-east-1"


@pytest.fixture(autouse=True)
def fake_aws(monkeypatch):
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "AWS_DEFAULT_REGION": REGION,
    }.items():
        monkeypatch.setenv(name, value)
    with moto.mock_aws():
        yield


def _queues():
    sqs = boto3.client("sqs", region_name=REGION)
    dlq = sqs.create_queue(QueueName="handoff-events-dlq")["QueueUrl"]
    main = sqs.create_queue(QueueName="handoff-events", Attributes={"VisibilityTimeout": "900"})["QueueUrl"]
    return main, dlq


def test_sqs_publish_receive_ack():
    main, dlq = _queues()
    queue = SQSQueue(main, dlq, REGION, wait_seconds=0)
    queue.publish(QUEUE_NAME, {"detail": {"capsule_key": "cap_1"}})
    assert queue.depth(QUEUE_NAME) == 1
    message = queue.receive(QUEUE_NAME, timeout=0)
    assert message is not None and message.receipt
    assert message.body["detail"]["capsule_key"] == "cap_1"
    queue.ack(message)
    assert queue.receive(QUEUE_NAME, timeout=0) is None
    assert queue.depth(QUEUE_NAME) == 0


def test_sqs_unacked_message_stays_invisible_not_lost():
    main, dlq = _queues()
    queue = SQSQueue(main, dlq, REGION, wait_seconds=0)
    queue.publish(QUEUE_NAME, {"n": 1})
    assert queue.receive(QUEUE_NAME, timeout=0) is not None
    # Not acked: hidden by the visibility timeout, but still in the queue.
    assert queue.receive(QUEUE_NAME, timeout=0) is None
    attributes = queue.client.get_queue_attributes(QueueUrl=main, AttributeNames=["ApproximateNumberOfMessagesNotVisible"])
    assert attributes["Attributes"]["ApproximateNumberOfMessagesNotVisible"] == "1"


def test_sqs_dead_letter_keeps_reason():
    main, dlq = _queues()
    queue = SQSQueue(main, dlq, REGION, wait_seconds=0)
    queue.publish(QUEUE_NAME, {"detail": {"capsule_key": "cap_2"}})
    message = queue.receive(QUEUE_NAME, timeout=0)
    queue.dead_letter(message, "RuntimeError: boom")
    queue.ack(message)
    dead = queue.receive(DLQ_NAME, timeout=0)
    assert dead is not None and dead.body["dlq_reason"] == "RuntimeError: boom"
    assert queue.depth(QUEUE_NAME) == 0


def test_s3_store_roundtrip_with_default_credentials():
    boto3.client("s3", region_name=REGION).create_bucket(Bucket="handoff-capsules-test")
    settings = Settings(s3_bucket="handoff-capsules-test", s3_region=REGION, object_store="s3")
    store = build_object_store(settings)
    assert isinstance(store, S3ObjectStore)
    store.put_bytes("demo/cap_1/capsule.json", b"{}", "application/json")
    assert store.exists("demo/cap_1/capsule.json")
    assert not store.exists("demo/cap_1/missing.json")
    assert store.get_bytes("demo/cap_1/capsule.json") == b"{}"


def test_backend_selection_from_settings():
    assert isinstance(build_queue(Settings()), MemoryQueue)
    assert isinstance(build_object_store(Settings()), MemoryObjectStore)
    main, dlq = _queues()
    assert isinstance(build_queue(Settings(sqs_queue_url=main, sqs_dlq_url=dlq, aws_region=REGION)), SQSQueue)
    assert isinstance(build_queue(Settings(redis_url="redis://localhost:6379/0")), RedisQueue)
    with pytest.raises(RuntimeError):
        build_queue(Settings(queue_backend="sqs"))
    with pytest.raises(RuntimeError):
        build_queue(Settings(queue_backend="kafka"))


def test_worker_retries_then_dead_letters_over_sqs(monkeypatch):
    """process_one's retry/DLQ path works unchanged on SQS."""
    from handoff import workflow
    from handoff.resources import build_services

    main, dlq = _queues()
    services = build_services(Settings(database_url="sqlite://", sqs_queue_url=main, sqs_dlq_url=dlq, aws_region=REGION, sqs_wait_seconds=0))

    def boom(services, body):
        raise RuntimeError("boom")

    monkeypatch.setattr(workflow, "investigate", boom)
    services.events.put_event("test", "CapsuleIngested", {"capsule_key": "cap_x", "tenant_id": "demo"})
    for _ in range(workflow.MAX_ATTEMPTS):
        assert workflow.process_one(services)
    assert services.queue.depth(QUEUE_NAME) == 0
    assert services.queue.depth(DLQ_NAME) == 1
