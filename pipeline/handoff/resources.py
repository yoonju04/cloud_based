"""Local replacements for EventBridge, SQS (+ DLQ), S3, and the LLM client.

Interfaces are small on purpose. Compose wires Redis, MinIO, and Postgres.
Tests wire the in-memory implementations of the same methods.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from handoff.db import DbAudit, init_db, make_engine, make_session_factory
from handoff.llm import BedrockProvider, LLMProvider, MockProvider, OpenAIProvider


QUEUE_NAME = "handoff-events"
DLQ_NAME = "handoff-events-dlq"


@dataclass
class Settings:
    database_url: str = "sqlite:///handoff.db"
    database_admin_url: str | None = None
    s3_endpoint_url: str | None = None
    s3_bucket: str = "capsules"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    redis_url: str | None = None
    llm_provider: str = "mock"
    tenant: str = "demo"
    bedrock_model_id: str | None = None
    aws_region: str = "us-east-1"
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
            s3_access_key=os.environ.get("S3_ACCESS_KEY", ""),
            s3_secret_key=os.environ.get("S3_SECRET_KEY", ""),
            s3_region=os.environ.get("S3_REGION", "us-east-1"),
            redis_url=os.environ.get("REDIS_URL") or None,
            llm_provider=os.environ.get("HANDOFF_LLM_PROVIDER", "mock"),
            tenant=os.environ.get("HANDOFF_TENANT", "demo"),
            bedrock_model_id=os.environ.get("BEDROCK_MODEL_ID") or None,
            aws_region=os.environ.get("AWS_REGION", "us-east-1"),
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
    """MinIO locally, S3 later. `endpoint_url` is set only for MinIO."""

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
            config=Config(s3={"addressing_style": "path"}),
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
        return BedrockProvider(settings.bedrock_model_id, settings.aws_region, max_rpm=float(os.environ.get("BEDROCK_MAX_RPM") or 0) or None)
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


def build_services(settings: Settings, *, objects: ObjectStore | None = None, queue: Queue | None = None) -> Services:
    admin_engine = make_engine(settings.database_admin_url or settings.database_url)
    init_db(admin_engine)
    engine = admin_engine
    if settings.database_admin_url and settings.database_admin_url != settings.database_url:
        engine = make_engine(settings.database_url)
    sessions = make_session_factory(engine)
    if objects is None:
        if settings.s3_endpoint_url:
            store: ObjectStore = S3ObjectStore(settings)
            store.ensure_bucket()  # type: ignore[attr-defined]
            objects = store
        else:
            objects = MemoryObjectStore()
    if queue is None:
        queue = RedisQueue(settings.redis_url) if settings.redis_url else MemoryQueue()
    return Services(
        settings=settings,
        engine=engine,
        sessions=sessions,
        objects=objects,
        queue=queue,
        events=EventBus(queue),
        provider=build_provider(settings),
        audit=DbAudit(sessions),
    )


def object_key(tenant: str, capsule_key: str, name: str) -> str:
    return f"{tenant}/{capsule_key}/{name}"
