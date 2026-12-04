import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from backend.app import create_app
from backend.settings import Settings


@pytest.fixture
def client():
    with mock_aws():
        settings = Settings(
            database_url="sqlite://",
            s3_endpoint_url=None,
            s3_public_endpoint_url=None,
            s3_access_key="testing",
            s3_secret_key="testing",
            s3_bucket="sil-capsules",
            s3_region="us-east-1",
        )
        app = create_app(settings)
        with TestClient(app) as test_client:
            yield test_client
