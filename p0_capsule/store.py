"""S3-compatible object store.

The demo points this at MinIO (or moto). Keys are tenant-prefixed.
Presigned URLs last 15 minutes, which is the architecture's Rev+1 rule.
"""

from __future__ import annotations

import json

import boto3
from botocore.client import Config


class ObjectStore:
    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        access_key: str,
        secret_key: str,
        endpoint_url: str | None,
        public_endpoint_url: str | None = None,
    ):
        self.bucket = bucket
        config = Config(signature_version="s3v4", s3={"addressing_style": "path"})
        self.client = _client(region, access_key, secret_key, endpoint_url, config)
        if public_endpoint_url and public_endpoint_url != endpoint_url:
            self.presign_client = _client(region, access_key, secret_key, public_endpoint_url, config)
        else:
            self.presign_client = self.client

    def ensure_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception:
            self.client.create_bucket(Bucket=self.bucket)

    def put_json(self, key: str, payload: dict) -> str:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType="application/json")
        return self.uri(key)

    def put_bytes(self, key: str, payload: bytes, content_type: str = "application/json") -> str:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=payload, ContentType=content_type)
        return self.uri(key)

    def get_json(self, key: str) -> dict:
        obj = self.client.get_object(Bucket=self.bucket, Key=key)
        return json.loads(obj["Body"].read())

    def presign(self, key: str, ttl_seconds: int) -> str:
        return self.presign_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=ttl_seconds,
        )

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"


def _client(region: str, access_key: str, secret_key: str, endpoint_url: str | None, config: Config):
    kwargs = {
        "region_name": region,
        "aws_access_key_id": access_key,
        "aws_secret_access_key": secret_key,
        "config": config,
    }
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    return boto3.client("s3", **kwargs)


def raw_log_key(tenant_id: str, capsule_id: str) -> str:
    return f"{tenant_id}/{capsule_id}/raw/log.json"


def capsule_object_key(tenant_id: str, capsule_id: str, revision: int) -> str:
    return f"{tenant_id}/{capsule_id}/rev/{revision}/capsule.json"


def camera_object_key(tenant_id: str, capsule_id: str) -> str:
    return f"{tenant_id}/{capsule_id}/raw/camera.json"
