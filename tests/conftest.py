from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app

ADMIN = {"username": "ada", "password": "correct horse battery"}


class Outside:
    """Stands in for Qdrant and OpenRouter. Tests replace `reply` to change the answers."""

    def __init__(self) -> None:
        self.reply: Callable[[httpx.Request], httpx.Response] = lambda request: httpx.Response(200)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        return self.reply(request)


@pytest.fixture
def outside() -> Outside:
    return Outside()


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        data_dir=tmp_path / "data",
        qdrant_url="http://qdrant:6333",
        allowed_hosts=("testserver",),
    )


@pytest.fixture
def visitor(config: Config, outside: Outside) -> Iterator[TestClient]:
    app = create_app(config, httpx.MockTransport(outside))
    with TestClient(app, follow_redirects=False) as client:
        yield client


@pytest.fixture
def admin(visitor: TestClient) -> TestClient:
    assert visitor.post("/setup", data=ADMIN).status_code == 303
    return visitor
