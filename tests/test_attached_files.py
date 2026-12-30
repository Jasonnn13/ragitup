import json
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from ragitup.assistants import attachments
from ragitup.db import Connection
from ragitup.web import MAX_BODY_BYTES
from tests.conftest import FORM, Outside
from tests.test_assistants import change, chat, chat_requests, says
from tests.test_publishing import LOOK, public_id, set_state

INVOICE = b"Invoice 4711 from Acme.\nThe total is 1,250 euros."
QUESTION = "What is the total of the invoice?"
File = tuple[str, bytes]


@pytest.fixture
def open_to_files(assistant: TestClient) -> TestClient:
    """The assistant with ID 1 accepts files."""
    assert change(assistant, allow_files="on").status_code == 303
    return assistant


def attach(
    client: TestClient,
    *files: File,
    question: str = QUESTION,
    conversation: str = "",
    address: str = "/assistants/1/chat",
) -> dict[str, Any]:
    """Ask with files, and return the last line of the answer."""
    form = {"question": question, "conversation": conversation}
    response = client.post(address, data=form, files=[("files", file) for file in files])
    assert response.status_code == 200, response.text
    last: dict[str, Any] = json.loads(response.text.splitlines()[-1])
    return last


def prompt(outside: Outside) -> str:
    """Return what the answer model was told last."""
    return str(chat_requests(outside)[-1]["messages"][0]["content"])


def count(db: Connection, table: str) -> int:
    [row] = db.execute(f"SELECT count(*) AS count FROM {table}").fetchall()  # noqa: S608
    return int(row["count"])


def test_files_are_refused_until_the_builder_allows_them(assistant: TestClient) -> None:
    assert 'type="file"' not in assistant.get("/assistants/1").text
    assert "does not accept files" in attach(assistant, ("a.txt", INVOICE))["error"]
    large = {"files": ("a.txt", b"x" * (MAX_BODY_BYTES + 1))}
    refused = assistant.post("/assistants/1/chat", data={"question": QUESTION}, files=large)
    assert refused.status_code == 413
    change(assistant, allow_files="on")
    assert 'type="file"' in assistant.get("/assistants/1").text


def test_answer_uses_and_cites_the_file(open_to_files: TestClient, outside: Outside) -> None:
    outside.reply = says("1,250 euros [1].")
    # Nothing in the knowledge matches, so the file has the first number.
    change(open_to_files, allow_files="on", threshold="100")
    last = attach(open_to_files, ("C:\\scans\\<b>invoice.txt", INVOICE))
    assert "The total is 1,250 euros." in prompt(outside)
    assert "attached by the person who asks" in prompt(outside)
    assert "Attached: &lt;b&gt;invoice.txt" in last["html"]
    assert "From an attached file." in last["html"]
    assert "This passage has been replaced" not in last["html"]
    page = open_to_files.get(f"/assistants/1?conversation={last['conversation']}").text
    assert "Attached: " in page
    assert "From an attached file." in page


def test_file_counts_only_in_its_conversation(open_to_files: TestClient, outside: Outside) -> None:
    token = attach(open_to_files, ("invoice.txt", INVOICE))["conversation"]
    chat(open_to_files, "How many vacation days?", token)
    assert "Invoice 4711" in prompt(outside)
    chat(open_to_files, "How many vacation days?")
    assert "Invoice 4711" not in prompt(outside)
    found = open_to_files.get("/search", params={"question": QUESTION, "threshold": "0"}).text
    assert "Invoice 4711" not in found
    assert "invoice.txt" not in open_to_files.get("/knowledge/1").text


def test_file_is_deleted_with_its_conversation(open_to_files: TestClient, db: Connection) -> None:
    token = attach(open_to_files, ("invoice.txt", INVOICE))["conversation"]
    assert count(db, "attached_file") == 1
    open_to_files.post("/assistants/1/chat/delete", data={"conversation": token})
    assert count(db, "attached_file") == 0


def test_failed_question_keeps_no_file(
    open_to_files: TestClient, outside: Outside, db: Connection
) -> None:
    outside.reply = says("")
    assert "empty answer" in attach(open_to_files, ("invoice.txt", INVOICE))["error"]
    assert count(db, "attached_file") == 0


def test_visitor_of_a_published_chat_can_attach_files(
    open_to_files: TestClient, outside: Outside
) -> None:
    open_to_files.post("/assistants/1/publish", data=LOOK)
    set_state(open_to_files, "publish")
    address = f"/chat/{public_id(open_to_files)}"
    open_to_files.cookies.clear()
    assert 'type="file"' in open_to_files.get(address).text
    attach(open_to_files, ("invoice.txt", INVOICE), address=address)
    assert "Invoice 4711" in prompt(outside)


def without_text() -> bytes:
    pdf, target = PdfWriter(), BytesIO()
    pdf.add_blank_page(100, 100)
    pdf.write(target)
    return target.getvalue()


@pytest.mark.parametrize(
    ("files", "problem"),
    [
        ([("a.txt", b"A")] * 4, "at most 3 files"),
        ([("a.exe", b"A")], "a.exe: this type of file"),
        ([("a.png", b"A")], "a.png: this type of file"),
        ([("a.txt", b"")], "a.txt: This file is empty."),
        ([("a.txt", b"A"), ("b.pdf", b"broken")], "b.pdf: "),
        ([("scan.pdf", without_text())], "scanned pages cannot be read here"),
        ([("a.txt", b"word " * 10_001)], "a.txt: The file has more than 50,000 characters"),
        ([("a.txt", b"word " * 6_000)] * 2, "of this conversation have more than 50,000"),
    ],
)
def test_unsuitable_files_are_refused_with_the_reason(
    open_to_files: TestClient, outside: Outside, files: list[File], problem: str
) -> None:
    assert problem in attach(open_to_files, *files)["error"]
    assert chat_requests(outside) == []


def test_large_file_is_refused(open_to_files: TestClient) -> None:
    large = ("a.txt", b"x" * (attachments.MAX_FILE_BYTES + 1))
    assert "larger than 10 MB" in attach(open_to_files, large)["error"]


def test_files_of_a_conversation_have_a_limit_together(open_to_files: TestClient) -> None:
    long = ("a.txt", b"word " * 6_000)
    token = attach(open_to_files, long)["conversation"]
    assert "start a new conversation" in attach(open_to_files, long, conversation=token)["error"]
    # Without another file, the conversation goes on.
    assert "html" in chat(open_to_files, "And now?", token)[-1]


def test_reading_has_a_time_limit(
    open_to_files: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(attachments, "SECONDS", 0.01)
    assert "took too long" in attach(open_to_files, ("a.txt", INVOICE))["error"]
    monkeypatch.undo()
    # The place for reading is free again.
    for _ in range(3):
        assert "html" in attach(open_to_files, ("a.txt", INVOICE))


def test_only_a_few_files_are_read_at_the_same_time(
    open_to_files: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(attachments, "WAIT_SECONDS", 0)
    with attachments._places, attachments._places:
        assert "Try again in a minute" in attach(open_to_files, ("a.txt", INVOICE))["error"]
    assert "html" in attach(open_to_files, ("a.txt", INVOICE))


def test_saved_test_does_not_expect_an_attached_file(
    open_to_files: TestClient, outside: Outside
) -> None:
    outside.reply = says("1,250 euros [1].")
    change(open_to_files, allow_files="on", threshold="100")
    attach(open_to_files, ("invoice.txt", INVOICE))
    page = open_to_files.get("/assistants/1/tests/new?message=1").text
    assert "1,250 euros" in page
    assert "invoice.txt" not in page


def test_reason_for_a_bad_answer_mentions_the_files(open_to_files: TestClient) -> None:
    attach(open_to_files, ("invoice.txt", INVOICE))
    assert "Attached: invoice.txt." in open_to_files.get("/assistants/1/messages/1/why").text


def test_setting_is_kept(open_to_files: TestClient) -> None:
    page = open_to_files.get("/assistants/1/settings").text
    assert 'name="allow_files" aria-describedby="files-help" checked' in page
    assert "allow_files" in FORM
