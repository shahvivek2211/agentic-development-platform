import pytest
from fastapi.testclient import TestClient

from factory_api.core.config import Settings
from factory_api.main import create_app


@pytest.fixture
def client():
    s = Settings(mode="demo", database_url="sqlite:///:memory:", api_key="", agents="analyst,iris,data")
    with TestClient(create_app(s)) as c:
        c.headers["X-Reviewer"] = "Alex"
        yield c
