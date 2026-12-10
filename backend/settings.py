from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    database_url: str = "sqlite:///./var/demo.db"
    s3_endpoint_url: str | None = "http://127.0.0.1:9000"
    s3_public_endpoint_url: str | None = None
    s3_access_key: str = "silminio"
    s3_secret_key: str = "silminio-secret"
    s3_bucket: str = "sil-capsules"
    s3_region: str = "us-east-1"
    demo_mode: bool = True
    # esmini release folder. Set: the AEB capsule runs on esmini. Unset: kinematic stand-in.
    esmini_home: str | None = None
    # OpenAI investigation agent. Unset key: rule-based evidence agent only.
    openai_api_key: str | None = None
    openai_model: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        endpoint = os.getenv("S3_ENDPOINT_URL", "http://127.0.0.1:9000")
        if endpoint == "":
            endpoint = None
        public = os.getenv("S3_PUBLIC_ENDPOINT_URL") or endpoint
        return cls(
            database_url=os.getenv("DATABASE_URL", "sqlite:///./var/demo.db"),
            s3_endpoint_url=endpoint,
            s3_public_endpoint_url=public,
            s3_access_key=os.getenv("S3_ACCESS_KEY", "silminio"),
            s3_secret_key=os.getenv("S3_SECRET_KEY", "silminio-secret"),
            s3_bucket=os.getenv("S3_BUCKET", "sil-capsules"),
            s3_region=os.getenv("S3_REGION", "us-east-1"),
            demo_mode=os.getenv("DEMO_MODE", "1") != "0",
            esmini_home=os.getenv("ESMINI_HOME") or None,
            openai_api_key=os.getenv("OPENAI_API_KEY") or None,
            openai_model=os.getenv("OPENAI_MODEL") or None,
        )
