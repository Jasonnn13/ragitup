import json
import math
import re
import time
import uuid
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import cache
from pathlib import Path
from typing import Any

import boto3
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.sql import SQL, Identifier
from pypdf import PdfReader
from qdrant_client import QdrantClient

from ragitup.assistants.service import NEW
from ragitup.config import Config
from ragitup.db import Connection, Database, migrate, open_database
from ragitup.files import BUCKET, USER
from ragitup.knowledge import parsing
from ragitup.main import create_app
from ragitup.retrieval.index import Index

QDRANT = "http://127.0.0.1:6333"
POSTGRES = "postgresql://ragitup:ragitup@127.0.0.1:5432/ragitup"
STORAGE = "http://127.0.0.1:8333"
ADMIN = {"username": "ada", "password": "correct horse battery"}
KEY = "sk-or-v1-valid"
OPENROUTER = "https://openrouter.ai/api/v1"
CONNECTION = {"name": "OpenRouter", "api_key": KEY, "base_url": OPENROUTER}
DEFAULTS = {"llm": "1:acme/chat", "embedding": "1:acme/embed", "rerank": "1:acme/rank"}
MODELS = {"text": "acme/chat", "embeddings": "acme/embed", "rerank": "acme/rank"}

LEAVE = b"Every employee has 25 vacation days a year."
FORM = {**NEW.model_dump(), "name": "HR helper", "purpose": "Helps staff", "knowledge": ["1"]}


def fake_vector(text: str) -> list[float]:
    """Texts that share words get similar vectors, a rough stand-in for shared meaning."""
    vector = [0.01] * 256
    for word in re.findall(r"\w{3,}", text.lower()):
        vector[zlib.crc32(word[:5].encode()) % 256] += 1
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector]


def chat_events(*pieces: str) -> str:
    events = [json.dumps({"choices": [{"delta": {"content": piece}}]}) for piece in pieces]
    return "".join(f"data: {event}\n\n" for event in [*events, "[DONE]"])


def openrouter(request: httpx.Request) -> httpx.Response:
    if request.headers["authorization"] != f"Bearer {KEY}":
        return httpx.Response(401, json={"error": {"message": "User not found."}})
    path = request.url.path
    if path.endswith("/key"):
        return httpx.Response(200, json={"data": {}})
    if path.endswith("/models"):
        model = MODELS[request.url.params["output_modalities"]]
        reads = {"input_modalities": ["text", "image"]}
        listed = {"id": model, "name": model.title(), "architecture": reads}
        return httpx.Response(200, json={"data": [listed]})
    body = json.loads(request.content)
    if path.endswith("/embeddings"):
        items = [{"index": n, "embedding": fake_vector(t)} for n, t in enumerate(body["input"])]
        return httpx.Response(200, json={"data": items[::-1]})
    if path.endswith("/chat/completions"):
        return httpx.Response(200, text=": OPENROUTER PROCESSING\n\n" + chat_events("Yes ", "[1]."))
    assert path.endswith("/rerank")
    # Prefers short texts, so a test can tell reranked results from others.
    scores = [{"index": n, "relevance_score": 1 / len(t)} for n, t in enumerate(body["documents"])]
    return httpx.Response(200, json={"results": scores})


class Outside:
    """Stands in for OpenRouter. Tests replace `reply` to change the answers."""

    def __init__(self) -> None:
        self.reply: Callable[[httpx.Request], httpx.Response] = openrouter
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)


def plain_layout(path: Path, first: int, last: int) -> list[dict[str, Any]]:
    """Stands in for Docling, which needs seconds and 2.5 GB. test_layout.py uses the real one."""
    lines = [
        (number, line)
        for number, page in enumerate(PdfReader(path).pages, 1)
        if first <= number <= last
        for line in page.extract_text().splitlines()
    ]
    return [{"text": line, "heading": False, "page": number} for number, line in lines]


@pytest.fixture(scope="session", autouse=True)
def no_docling() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(parsing, "read_layout", plain_layout)
        yield


@pytest.fixture
def outside() -> Outside:
    return Outside()


@pytest.fixture(scope="session")
def postgres() -> Iterator[Connection]:
    with open_database(POSTGRES) as pool, pool.connection() as db:
        yield db


@contextmanager
def new_database(postgres: Connection, copy_of: str = "template1") -> Iterator[str]:
    """Yield the address of a database on a real PostgreSQL server, and remove it afterwards."""
    name = f"test_{uuid.uuid4().hex[:12]}"
    query = SQL("CREATE DATABASE {} TEMPLATE {}")
    postgres.execute(query.format(Identifier(name), Identifier(copy_of)))
    try:
        yield f"{POSTGRES.rpartition('/')[0]}/{name}"
    finally:
        postgres.execute(SQL("DROP DATABASE {} WITH (FORCE)").format(Identifier(name)))


@pytest.fixture(scope="session")
def with_tables(postgres: Connection) -> Iterator[str]:
    """The name of a database with all tables. Copying it is faster than creating them."""
    with new_database(postgres) as url:
        with open_database(url) as pool, pool.connection() as db:
            migrate(db)
        yield url.rpartition("/")[2]


@pytest.fixture
def database_url(
    request: pytest.FixtureRequest, postgres: Connection, with_tables: str
) -> Iterator[str]:
    """The address of a database for this test, which has all tables unless it asks for none."""
    empty = request.node.get_closest_marker("empty_database")
    with new_database(postgres, "template1" if empty else with_tables) as url:
        yield url


@pytest.fixture
def database(database_url: str) -> Iterator[Database]:
    with open_database(database_url) as pool:
        yield pool


@pytest.fixture
def db(database: Database) -> Iterator[Connection]:
    with database.connection() as connection:
        yield connection


@pytest.fixture
def config(tmp_path: Path, database_url: str) -> Iterator[Config]:
    config = Config(
        data_dir=tmp_path / "data",
        database_url=database_url,
        qdrant_url=QDRANT,
        files_url=STORAGE,
        files_password="ragitup",
        files_prefix=f"test-{uuid.uuid4().hex[:12]}/",
        allowed_hosts=("testserver", "localhost"),
    )
    yield config
    for key in saved_files(config):
        storage().delete_object(Bucket=BUCKET, Key=key)


@cache
def storage() -> Any:
    """A client of a real SeaweedFS server, which is not the one that the app uses."""
    return boto3.client(
        "s3",
        endpoint_url=STORAGE,
        aws_access_key_id=USER,
        aws_secret_access_key="ragitup",
        region_name="us-east-1",
    )


def saved_files(config: Config) -> list[str]:
    with suppress(storage().exceptions.NoSuchBucket):
        listing = storage().list_objects_v2(Bucket=BUCKET, Prefix=config.files_prefix)
        return [item["Key"] for item in listing.get("Contents", [])]
    return []


@pytest.fixture(scope="session")
def qdrant() -> Iterator[QdrantClient]:
    """One client for all tests, because creating one takes half a second."""
    client = QdrantClient(url=QDRANT, check_compatibility=False)
    yield client
    client.close()


@pytest.fixture
def index(qdrant: QdrantClient) -> Iterator[Index]:
    """A search index in a real Qdrant server, because its local mode lacks keyword search."""
    prefix = f"test-{uuid.uuid4().hex[:12]}"
    yield Index(qdrant, prefix)
    for collection in qdrant.get_collections().collections:
        if collection.name.startswith(prefix):
            qdrant.delete_collection(collection.name)


@pytest.fixture
def broken_index() -> Iterator[Index]:
    client = QdrantClient(url="http://127.0.0.1:9", timeout=2, check_compatibility=False)
    yield Index(client)
    client.close()


@pytest.fixture
def visitor(config: Config, outside: Outside, index: Index) -> Iterator[TestClient]:
    app = create_app(config, httpx.MockTransport(outside), index)
    with TestClient(app, follow_redirects=False) as client:
        yield client


@pytest.fixture
def admin(visitor: TestClient) -> TestClient:
    assert visitor.post("/setup", data=ADMIN).status_code == 303
    return visitor


def join(admin: TestClient, username: str, role: str = "builder") -> TestClient:
    """Add an account and return a second browser in which that person is signed in."""
    page = admin.post("/accounts", data={"username": username, "role": role}).text
    assert isinstance(admin.app, FastAPI)
    # The app is already running, so this client must not start it again.
    client = TestClient(admin.app, follow_redirects=False)
    form = {"token": link_token(page), "password": f"password of {username}"}
    assert client.post("/join", data=form).headers["location"] == "/"
    return client


def link_token(page: str) -> str:
    [token] = re.findall(r"/join#name=[^&]*&amp;token=([\w-]+)<", page)
    return str(token)


@pytest.fixture
def connected(admin: TestClient) -> TestClient:
    assert admin.post("/models/new/openrouter", data=CONNECTION).status_code == 303
    return admin


@pytest.fixture
def builder(connected: TestClient) -> TestClient:
    """An admin with default models and one empty knowledge base, which has the ID 1."""
    assert connected.post("/models/defaults", data=DEFAULTS).status_code == 303
    assert connected.post("/knowledge", data={"name": "Handbook"}).status_code == 303
    return connected


@pytest.fixture
def assistant(builder: TestClient) -> TestClient:
    """An admin with one assistant, which has the ID 1 and answers from one file."""
    assert "Ready" in upload(builder, "leave.txt", LEAVE)
    assert builder.post("/assistants/new", data=FORM).status_code == 303
    return builder


def stored_data(config: Config) -> bytes:
    """Return everything the app has saved, to check that a secret is not in it."""
    data = [file.read_bytes() for file in config.data_dir.rglob("*") if file.is_file()]
    with open_database(config.database_url) as pool, pool.connection() as db:
        tables = db.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        ).fetchall()
        for table in tables:
            # The binary format shows encrypted columns as they are, not as hexadecimal text.
            query = SQL("COPY {} TO STDOUT (FORMAT binary)").format(Identifier(table["tablename"]))
            with db.cursor() as cursor, cursor.copy(query) as copy:
                data += [bytes(piece) for piece in copy]
    return b"".join(data)


def upload(client: TestClient, name: str, content: bytes) -> str:
    """Upload a file to knowledge base 1, wait until it is processed, and return the file list."""
    response = client.post("/knowledge/1/files", files={"files": (name, content)})
    assert response.status_code == 303, response.text
    return wait_for_files(client)


def wait_for_files(client: TestClient, base: int = 1) -> str:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = client.get(f"/knowledge/{base}/files")
        assert response.status_code == 200, f"There is no knowledge base {base}"
        page: str = response.text
        if "hx-get" not in page:
            return page
        time.sleep(0.05)
    raise AssertionError(f"Still working: {page}")


def ask(client: TestClient, question: str, **settings: str) -> str:
    form = {"threshold": "20", "keyword_weight": "30", "candidates": "64", "top_n": "8"}
    page: str = client.post("/knowledge/1/test", data=form | settings | {"question": question}).text
    return page


def passages(page: str) -> list[str]:
    assert 'role="alert"' not in page, page
    return re.findall(r'<p class="passage">(.*?)</p>', page, re.DOTALL)
