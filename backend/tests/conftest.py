from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    # El context manager dispara el lifespan, y con él la validación de config.
    with TestClient(create_app()) as test_client:
        yield test_client
