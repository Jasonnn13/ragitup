import io
import time
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.files import BUCKET, Files, FilesUnavailable
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from tests.conftest import (
    ADMIN,
    STORAGE,
    Outside,
    ask,
    passages,
    saved_files,
    storage,
    upload,
    wait_for_files,
)

RULES = b"Refunds are possible within 14 days."


@pytest.fixture
def files(config: Config) -> Files:
    return Files(config.files_url, config.files_password, config.files_prefix)


@pytest.mark.parametrize("size", [0, 5, 9 * 1024 * 1024])
def test_file_comes_back_as_it_was_saved(files: Files, size: int) -> None:
    files.save(1, io.BytesIO(b"x" * size))
    with files.open(1) as path:
        assert path.read_bytes() == b"x" * size
    assert not path.exists()


def test_saving_again_replaces_and_removing_deletes(files: Files, config: Config) -> None:
    files.save(1, b"old")
    files.save(1, b"new")
    with files.open(1) as path:
        assert path.read_bytes() == b"new"
    files.remove([1, 2])
    assert saved_files(config) == []
    with pytest.raises(FileNotFoundError), files.open(1):
        pass


def test_files_need_the_password(files: Files, config: Config) -> None:
    files.save(1, RULES)
    with pytest.raises(FilesUnavailable, match="HTTP 403"):
        Files(STORAGE, "wrong").check()
    assert httpx.get(f"{STORAGE}/{BUCKET}/{config.files_prefix}1").status_code == 403


def test_problems_are_explained_while_the_storage_is_down(
    builder: TestClient, config: Config, outside: Outside, index: Index
) -> None:
    upload(builder, "rules.txt", RULES)
    builder.app.state.worker.stop()  # type: ignore[attr-defined]
    down = replace(config, files_url="http://127.0.0.1:9")
    app = create_app(down, httpx.MockTransport(outside), index)
    with TestClient(app, follow_redirects=False) as offline:
        offline.post("/login", data=ADMIN)
        added = offline.post("/knowledge/1/files", files={"files": ("more.txt", RULES)})
        assert "more.txt: not added. The file storage is not responding." in added.text
        for url in ("/documents/1/delete", "/knowledge/1/delete"):
            response = offline.post(url)
            assert response.status_code == 400
            assert "Nothing was deleted" in response.text
        assert len(passages(ask(offline, "refunds"))) == 1
        offline.post("/documents/1/process")
        deadline = time.monotonic() + 15
        while "Trying again soon" not in (page := offline.get("/knowledge/1/files").text):
            assert time.monotonic() < deadline, page
            time.sleep(0.05)
        assert "The file storage is not responding." in page
    assert "more.txt" not in builder.get("/knowledge/1").text


def test_missing_file_is_explained(builder: TestClient, config: Config) -> None:
    upload(builder, "rules.txt", RULES)
    storage().delete_object(Bucket=BUCKET, Key=f"{config.files_prefix}1")
    builder.post("/documents/1/process")
    assert "The saved file is missing" in wait_for_files(builder)


def test_files_of_an_older_installation_are_copied_once(
    builder: TestClient, config: Config, outside: Outside, index: Index
) -> None:
    upload(builder, "rules.txt", RULES)
    builder.app.state.worker.stop()  # type: ignore[attr-defined]
    storage().delete_object(Bucket=BUCKET, Key=f"{config.files_prefix}1")
    folder = config.data_dir / "files"
    folder.mkdir()
    (folder / "1").write_bytes(b"Refunds are possible within 30 days.")
    (folder / "1.new").write_bytes(b"half")

    for _ in range(2):
        app = create_app(config, httpx.MockTransport(outside), index)
        with TestClient(app, follow_redirects=False) as client:
            client.post("/login", data=ADMIN)
            client.post("/documents/1/process")
            assert "Ready" in wait_for_files(client)
            assert "30 days" in ask(client, "refunds")
    assert saved_files(config) == [f"{config.files_prefix}1"]
    assert not folder.exists()
    [kept] = config.data_dir.glob("files-copied-*")
    assert sorted(path.name for path in kept.iterdir()) == ["1", "1.new"]
