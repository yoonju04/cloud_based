"""Local replacements for EventBridge, SQS (+ DLQ), S3, and the LLM client.

Interfaces are small on purpose. Compose wires Redis, MinIO, and Postgres.
AWS (infra/aws-phase1) wires real SQS, S3, and RDS through the same methods.
Tests wire the in-memory implementations of the same methods.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from handoff.db import DbAudit, init_db, make_engine, make_session_factory
import handoff.carla_jobs  # noqa: F401,E402  (registers the CARLA job tables before init_db)
import handoff.esmini_jobs  # noqa: F401,E402  (registers the esmini job tables before init_db)
from handoff.llm import BedrockProvider, LLMProvider, MockProvider, OpenAIProvider


QUEUE_NAME = "handoff-events"
DLQ_NAME = "handoff-events-dlq"


@dataclass
class Settings:
    database_url: str = "sqlite:///handoff.db"
    database_admin_url: str | None = None
    s3_endpoint_url: str | None = None
    s3_bucket: str = "capsules"
    video_bucket: str | None = None  # simulator videos; falls back to the capsule store
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    redis_url: str | None = None
    object_store: str = "auto"
    queue_backend: str = "auto"
    sqs_queue_url: str | None = None
    sqs_dlq_url: str | None = None
    sqs_wait_seconds: int = 10
    llm_provider: str = "mock"
    tenant: str = "demo"
    bedrock_model_id: str | None = None
    aws_region: str = "us-east-1"
    bedrock_region: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4.1-mini"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", "sqlite:///handoff.db"),
            database_admin_url=os.environ.get("DATABASE_ADMIN_URL") or None,
            s3_endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None,
            s3_bucket=os.environ.get("S3_BUCKET", "capsules"),
            video_bucket=os.environ.get("HANDOFF_VIDEO_BUCKET") or None,
            s3_access_key=os.environ.get("S3_ACCESS_KEY", ""),
            s3_secret_key=os.environ.get("S3_SECRET_KEY", ""),
            s3_region=os.environ.get("S3_REGION", "us-east-1"),
            redis_url=os.environ.get("REDIS_URL") or None,
            object_store=os.environ.get("HANDOFF_OBJECT_STORE", "auto"),
            queue_backend=os.environ.get("HANDOFF_QUEUE_BACKEND", "auto"),
            sqs_queue_url=os.environ.get("SQS_QUEUE_URL") or None,
            sqs_dlq_url=os.environ.get("SQS_DLQ_URL") or None,
            sqs_wait_seconds=int(os.environ.get("SQS_WAIT_SECONDS", "10")),
            llm_provider=os.environ.get("HANDOFF_LLM_PROVIDER", "mock"),
            tenant=os.environ.get("HANDOFF_TENANT", "demo"),
            bedrock_model_id=os.environ.get("BEDROCK_MODEL_ID") or None,
            aws_region=os.environ.get("AWS_REGION", "us-east-1"),
            bedrock_region=os.environ.get("BEDROCK_REGION") or None,
            openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
            openai_base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            openai_model=os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"),
        )


class ObjectStore(Protocol):
    """Stand-in for Amazon S3."""

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    def get_bytes(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    def get_bytes(self, key: str) -> bytes:
        return self.objects[key][0]

    def exists(self, key: str) -> bool:
        return key in self.objects


class FileObjectStore:
    """A folder, for one person on one laptop."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_bytes(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def exists(self, key: str) -> bool:
        return (self.root / key).is_file()


class S3ObjectStore:
    """MinIO locally, Amazon S3 on AWS. `endpoint_url` is set only for MinIO.

    With no keys in the environment boto3 uses the default credential chain,
    which on ECS Fargate is the task role.
    """

    def __init__(self, settings: Settings) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            region_name=settings.s3_region,
            # MinIO needs path-style URLs; real S3 prefers virtual-hosted ones.
            config=Config(s3={"addressing_style": "path" if settings.s3_endpoint_url else "virtual"}),
        )

    def ensure_bucket(self) -> None:
        import time

        from botocore.exceptions import ClientError

        last_error: Exception | None = None
        for _ in range(30):
            try:
                self.client.head_bucket(Bucket=self.bucket)
                return
            except ClientError as exc:
                last_error = exc
                try:
                    self.client.create_bucket(Bucket=self.bucket)
                    return
                except ClientError as create_error:
                    last_error = create_error
            except Exception as exc:  # endpoint not up yet
                last_error = exc
            time.sleep(1)
        raise RuntimeError(f"could not open bucket {self.bucket}: {last_error}")

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key: str) -> bytes:
        body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return body

    def presigned_url(self, key: str, expires_s: int = 3600) -> str:
        """A time-limited GET URL, so a browser streams a private video straight from S3 (Range requests included)."""
        return self.client.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires_s)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError:
            return False
        return True


@dataclass
class Message:
    queue: str
    body: dict[str, Any]
    receipt: str | None = None  # SQS receipt handle, needed to delete (ack) the message


class Queue(Protocol):
    """Stand-in for Amazon SQS. `dead_letter` is the DLQ path."""

    def publish(self, queue: str, body: dict) -> None: ...
    def receive(self, queue: str, timeout: float) -> Message | None: ...
    def ack(self, message: Message) -> None: ...
    def dead_letter(self, message: Message, reason: str) -> None: ...


class MemoryQueue:
    def __init__(self) -> None:
        self.queues: dict[str, list[dict]] = {}

    def publish(self, queue: str, body: dict) -> None:
        self.queues.setdefault(queue, []).append(json.loads(json.dumps(body)))

    def receive(self, queue: str, timeout: float) -> Message | None:
        rows = self.queues.get(queue) or []
        if not rows:
            return None
        return Message(queue=queue, body=rows.pop(0))

    def ack(self, message: Message) -> None:
        return None

    def dead_letter(self, message: Message, reason: str) -> None:
        body = dict(message.body)
        body["dlq_reason"] = reason
        self.publish(DLQ_NAME, body)

    def depth(self, queue: str) -> int:
        return len(self.queues.get(queue) or [])


class RedisQueue:
    """Redis lists with the SQS method names. A crash between pop and retry can drop a message.

    Real SQS keeps the message invisible until ack or the visibility timeout.
    That swap is the production step; the call sites stay the same.
    """

    def __init__(self, url: str) -> None:
        import redis

        self.client = redis.Redis.from_url(url)

    def publish(self, queue: str, body: dict) -> None:
        self.client.rpush(queue, json.dumps(body))

    def receive(self, queue: str, timeout: float) -> Message | None:
        item = self.client.blpop(queue, timeout=max(1, int(timeout)))
        if item is None:
            return None
        raw = item[1].decode() if isinstance(item[1], bytes) else item[1]
        return Message(queue=queue, body=json.loads(raw))

    def ack(self, message: Message) -> None:
        return None

    def dead_letter(self, message: Message, reason: str) -> None:
        body = dict(message.body)
        body["dlq_reason"] = reason
        self.publish(DLQ_NAME, body)


class SQSQueue:
    """Amazon SQS with a dead-letter queue.

    A received message stays invisible to other workers until `ack` deletes it
    or the visibility timeout runs out, so a crashed worker does not lose it.
    `dead_letter` sends to the DLQ explicitly (with the reason); the queue's
    redrive policy is the safety net for messages that crash the worker.
    """

    def __init__(self, queue_url: str, dlq_url: str | None, region: str, wait_seconds: int = 10, client: Any = None) -> None:
        if client is None:
            import boto3

            client = boto3.client("sqs", region_name=region)
        self.client = client
        self.urls = {QUEUE_NAME: queue_url}
        if dlq_url:
            self.urls[DLQ_NAME] = dlq_url
        self.wait_seconds = max(0, min(20, int(wait_seconds)))

    def _url(self, queue: str) -> str:
        try:
            return self.urls[queue]
        except KeyError:
            raise RuntimeError(f"no SQS URL configured for queue {queue}") from None

    def publish(self, queue: str, body: dict) -> None:
        self.client.send_message(QueueUrl=self._url(queue), MessageBody=json.dumps(body))

    def receive(self, queue: str, timeout: float) -> Message | None:
        # Long polling: one request waits up to wait_seconds, which keeps an idle worker cheap.
        wait = max(0, min(20, max(int(timeout), self.wait_seconds)))
        response = self.client.receive_message(QueueUrl=self._url(queue), MaxNumberOfMessages=1, WaitTimeSeconds=wait)
        items = response.get("Messages") or []
        if not items:
            return None
        item = items[0]
        return Message(queue=queue, body=json.loads(item["Body"]), receipt=item["ReceiptHandle"])

    def ack(self, message: Message) -> None:
        if message.receipt:
            self.client.delete_message(QueueUrl=self._url(message.queue), ReceiptHandle=message.receipt)

    def dead_letter(self, message: Message, reason: str) -> None:
        body = dict(message.body)
        body["dlq_reason"] = reason
        self.publish(DLQ_NAME, body)

    def depth(self, queue: str) -> int:
        attributes = self.client.get_queue_attributes(QueueUrl=self._url(queue), AttributeNames=["ApproximateNumberOfMessages"])
        return int(attributes["Attributes"]["ApproximateNumberOfMessages"])


class EventBus:
    """Stand-in for Amazon EventBridge. `put_event` is PutEvents."""

    def __init__(self, queue: Queue, queue_name: str = QUEUE_NAME) -> None:
        self.queue = queue
        self.queue_name = queue_name

    def put_event(self, source: str, detail_type: str, detail: dict) -> None:
        self.queue.publish(self.queue_name, {"source": source, "detail-type": detail_type, "detail": detail})


def build_provider(settings: Settings) -> LLMProvider:
    name = settings.llm_provider
    if name == "mock":
        return MockProvider()
    if name == "bedrock":
        if not settings.bedrock_model_id:
            raise RuntimeError("BEDROCK_MODEL_ID is required when HANDOFF_LLM_PROVIDER=bedrock")
        return BedrockProvider(settings.bedrock_model_id, settings.bedrock_region or settings.aws_region,
                               max_rpm=float(os.environ.get("BEDROCK_MAX_RPM") or 0) or None)
    if name == "openai":
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is required when HANDOFF_LLM_PROVIDER=openai")
        return OpenAIProvider(settings.openai_api_key, settings.openai_model, settings.openai_base_url)
    raise RuntimeError(f"unknown HANDOFF_LLM_PROVIDER {name}")


@dataclass
class Services:
    settings: Settings
    engine: Any
    sessions: Any
    objects: ObjectStore
    queue: Queue
    events: EventBus
    provider: LLMProvider
    audit: DbAudit
    _owns_memory: bool = field(default=False)
    videos: Any = None  # ObjectStore for simulator videos (HANDOFF_VIDEO_BUCKET); None means "objects"


def build_services(settings: Settings, *, objects: ObjectStore | None = None, queue: Queue | None = None) -> Services:
    admin_engine = make_engine(settings.database_admin_url or settings.database_url)
    init_db(admin_engine)
    engine = admin_engine
    if settings.database_admin_url and settings.database_admin_url != settings.database_url:
        engine = make_engine(settings.database_url)
    sessions = make_session_factory(engine)
    if objects is None:
        objects = build_object_store(settings)
    if queue is None:
        queue = build_queue(settings)
    return Services(
        settings=settings,
        engine=engine,
        sessions=sessions,
        objects=objects,
        queue=queue,
        events=EventBus(queue),
        provider=build_provider(settings),
        audit=DbAudit(sessions),
        videos=build_video_store(settings, objects),
    )


def build_video_store(settings: Settings, objects: ObjectStore) -> ObjectStore:
    """Videos go to their own private bucket on AWS (HANDOFF_VIDEO_BUCKET); elsewhere they share the capsule store."""
    if not settings.video_bucket:
        return objects
    from dataclasses import replace

    store = S3ObjectStore(replace(settings, s3_bucket=settings.video_bucket))
    if settings.s3_endpoint_url:  # MinIO creates buckets on demand; on AWS Terraform made it
        store.ensure_bucket()
    return store


def build_object_store(settings: Settings) -> ObjectStore:
    """HANDOFF_OBJECT_STORE: auto (MinIO when S3_ENDPOINT_URL is set, else memory), s3, or memory."""
    choice = (settings.object_store or "auto").lower()
    if choice == "memory":
        return MemoryObjectStore()
    if choice == "s3" or (choice == "auto" and settings.s3_endpoint_url):
        store = S3ObjectStore(settings)
        store.ensure_bucket()
        return store
    if choice != "auto":
        raise RuntimeError(f"unknown HANDOFF_OBJECT_STORE {settings.object_store}")
    return MemoryObjectStore()


def build_queue(settings: Settings) -> Queue:
    """HANDOFF_QUEUE_BACKEND: auto (SQS if SQS_QUEUE_URL is set, else Redis if REDIS_URL is set, else memory), sqs, redis, or memory."""
    choice = (settings.queue_backend or "auto").lower()
    if choice == "sqs" or (choice == "auto" and settings.sqs_queue_url):
        if not settings.sqs_queue_url:
            raise RuntimeError("SQS_QUEUE_URL is required when HANDOFF_QUEUE_BACKEND=sqs")
        return SQSQueue(settings.sqs_queue_url, settings.sqs_dlq_url, settings.aws_region, settings.sqs_wait_seconds)
    if choice == "redis" or (choice == "auto" and settings.redis_url):
        if not settings.redis_url:
            raise RuntimeError("REDIS_URL is required when HANDOFF_QUEUE_BACKEND=redis")
        return RedisQueue(settings.redis_url)
    if choice in {"memory", "auto"}:
        return MemoryQueue()
    raise RuntimeError(f"unknown HANDOFF_QUEUE_BACKEND {settings.queue_backend}")


def object_key(tenant: str, capsule_key: str, name: str) -> str:
    return f"{tenant}/{capsule_key}/{name}"
