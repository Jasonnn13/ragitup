import json
import time
from base64 import urlsafe_b64decode
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.sources.drive import folder_id
from tests.conftest import Outside, openrouter, stored_data, wait_for_files
from tests.test_parsing import word_file
from tests.test_sources import add, found, sync, wait_for_sync

KEY = rsa.generate_private_key(65537, 2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
ACCOUNT = "reader@project.iam.gserviceaccount.com"
FORM = {
    "address": "https://drive.google.com/drive/folders/folder-number-1?usp=sharing",
    "token": json.dumps({"type": "service_account", "client_email": ACCOUNT, "private_key": PEM}),
    "interval_hours": "24",
    "auto_process": "on",
    "remove_deleted": "on",
}
GOOGLE = "application/vnd.google-apps."


def file(
    id: str, name: str, mime: str = "text/plain", edited: str = "2026-01-05"
) -> dict[str, Any]:
    link = f"https://docs.example.com/{id}"
    return {"id": id, "name": name, "mimeType": mime, "modifiedTime": edited, "webViewLink": link}


class Google:
    """Stands in for Google Drive with a folder in a folder."""

    def __init__(self) -> None:
        self.folders = {
            "folder-number-1": [
                file("a", "Leave.txt"),
                file("inner", "More", f"{GOOGLE}folder"),
                file("film", "Party.mp4", "video/mp4"),
            ],
            "inner": [
                file("b", "Canteen", f"{GOOGLE}document"),
                file("folder-number-1", "Loop", f"{GOOGLE}folder"),
            ],
        }
        self.content = {"a": b"Everyone has 25 vacation days.", "b": word_file()}
        self.special: dict[str, httpx.Response] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "openrouter.ai":
            return openrouter(request)
        path = request.url.path.removeprefix("/drive/v3/files")
        if path in self.special:
            return self.special[path]
        if request.url.host == "oauth2.googleapis.com":
            self._check(parse_qs(request.content.decode())["assertion"][0])
            return httpx.Response(200, json={"access_token": "short-lived", "expires_in": 3599})
        assert request.url.host == "www.googleapis.com"
        assert request.headers["authorization"] == "Bearer short-lived"
        if path == "":
            folder = request.url.params["q"].split("'")[1]
            assert request.url.params["q"] == f"'{folder}' in parents and trashed = false"
            # One file per answer, so every test also follows the pages of the list.
            start = int(request.url.params.get("pageToken", 0))
            files = self.folders[folder]
            more = {"nextPageToken": str(start + 1)} if start + 1 < len(files) else {}
            return httpx.Response(200, json={"files": files[start : start + 1]} | more)
        _, id, *export = path.split("/")
        assert bool(export) == (request.url.params.get("alt") != "media")
        return httpx.Response(200, content=self.content[id])

    @staticmethod
    def _check(assertion: str) -> None:
        signed, _, signature = assertion.rpartition(".")
        KEY.public_key().verify(
            urlsafe_b64decode(signature + "=="),
            signed.encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        claims = json.loads(urlsafe_b64decode(signed.split(".")[1] + "=="))
        assert claims["iss"] == ACCOUNT and claims["scope"].endswith("drive.readonly")
        assert claims["iat"] == pytest.approx(time.time(), abs=30)


@pytest.fixture
def google(outside: Outside) -> Google:
    google = Google()
    outside.reply = google
    return google


@pytest.fixture
def drive(builder: TestClient, google: Google) -> TestClient:
    """An admin with a synced folder, which is the source with the ID 1."""
    add(builder, "drive", FORM)
    assert "2 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


def test_changes_show_up_after_the_next_sync(
    drive: TestClient, google: Google, outside: Outside
) -> None:
    everything = found(drive, "vacation days and lunch")
    assert "25 vacation days" in everything and "Lunch" in everything
    page = drive.get("/knowledge/1").text
    assert "Canteen" in page and "Party" not in page
    assert 'href="https://docs.example.com/a"' in drive.get("/documents/1").text

    outside.requests.clear()
    assert "Nothing changed" in sync(drive)
    assert not [r for r in outside.requests if "/files/" in r.url.path]

    google.folders["folder-number-1"][0] = file("a", "Days off.txt", edited="2026-02-01")
    google.content["a"] = b"Everyone has 30 vacation days."
    google.folders["inner"][0] = file("c", "Remote.md")
    google.content["c"] = b"Two days a week at home."
    assert "1 added, 1 changed, 1 removed" in sync(drive)
    everything = found(drive, "vacation days, lunch and working at home")
    assert "30 vacation days" in everything and "Two days a week" in everything
    assert "Lunch" not in everything
    assert "Days off.txt" in drive.get("/knowledge/1").text


def refused(status: int, reason: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"errors": [{"reason": reason}]}})


@pytest.mark.parametrize(
    ("path", "answer", "message"),
    [
        ("/token", refused(400, "x"), "did not accept the key"),
        ("", refused(404, "notFound"), f"not shared with {ACCOUNT}"),
        ("", refused(403, "accessNotConfigured"), "API is not turned on"),
        ("", refused(500, "backendError"), "HTTP 500"),
        ("", httpx.Response(200, json={"files": []}), "Is it shared with"),
        ("", httpx.Response(200, json={"files": [{}]}), "could not be read"),
    ],
)
def test_failed_sync_keeps_the_content_and_shows_the_reason(
    drive: TestClient, google: Google, path: str, answer: httpx.Response, message: str
) -> None:
    google.special[path] = answer
    result = sync(drive)
    assert "Failed" in result and message in result
    assert "25 vacation days" in found(drive, "vacation days")


def test_document_that_is_too_large_for_google_is_named(drive: TestClient, google: Google) -> None:
    google.folders["inner"][0] = file("b", "Canteen", f"{GOOGLE}document", "2026-02-01")
    google.special["/b/export"] = refused(403, "exportSizeLimitExceeded")
    assert "larger than 10 MB" in sync(drive)
    assert "Lunch" in found(drive, "lunch")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"address": "https://example.com/drive/folders/folder-number-1"}, "address of a folder"),
        ({"token": ""}, "Enter the key."),
        ({"token": "{}"}, "whole content of the JSON key file"),
        ({"token": '{"client_email": "a", "private_key": "b"}'}, "whole content of the JSON"),
    ],
)
def test_folder_that_does_not_work_is_not_added(
    builder: TestClient, google: Google, change: dict[str, str], message: str
) -> None:
    response = builder.post("/knowledge/1/sources/new/drive", data=FORM | change)
    assert response.status_code == 400
    assert message in response.text


def test_key_is_never_shown(drive: TestClient, builder: TestClient, config: Config) -> None:
    part = PEM.split("\n")[2]
    assert part not in drive.get("/sources/1").text
    assert part.encode() not in stored_data(config)
    response = builder.post(
        "/knowledge/1/sources/new/drive", data=FORM | {"address": "https://example.com/"}
    )
    assert part not in response.text


@pytest.mark.parametrize(
    ("address", "found"),
    [
        ("https://drive.google.com/drive/folders/1AbC-d_ef99", "1AbC-d_ef99"),
        ("https://drive.google.com/drive/u/0/folders/1AbC-d_ef99?usp=x", "1AbC-d_ef99"),
        ("https://drive.google.com/file/d/1AbC-d_ef99/view", None),
        ("https://drive.google.com/drive/folders/1AbC'%20or%20'", None),
    ],
)
def test_addresses(address: str, found: str | None) -> None:
    assert folder_id(address) == found
