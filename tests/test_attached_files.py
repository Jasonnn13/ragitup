import json
from collections.abc import Callable
from io import BytesIO
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from ragitup.assistants import attachments, excerpts
from ragitup.db import Connection
from ragitup.web import MAX_BODY_BYTES
from tests.conftest import DEFAULTS, FORM, Outside, chat_events, openrouter
from tests.test_assistants import change, chat, chat_requests, says
from tests.test_parsing import pdf
from tests.test_pictures import picture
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
        ([("a.txt", b"word " * 200_001)], "a.txt: The file has more than 1,000,000 characters"),
        ([("a.txt", b"word " * 120_000)] * 2, "of this conversation have more than 1,000,000"),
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
    long = ("a.txt", b"word " * 120_000)
    token = attach(open_to_files, long)["conversation"]
    assert "start a new conversation" in attach(open_to_files, long, conversation=token)["error"]
    # Without another file, the conversation goes on.
    assert "html" in chat(open_to_files, "And now?", token)[-1]


LAST_PAGE = "The spare key of the boiler room hangs behind the red cabinet."
KEY_QUESTION = "Where is the spare key of the boiler room?"


def long_pdf() -> bytes:
    """A file of 200 pages. Only the last one mentions the key."""
    pages = [
        " ".join(
            f"BT /F1 9 Tf 40 {750 - line * 14} Td (Part {page}.{line}: check machine {line} each"
            " week and write the result into the list of the month.) Tj ET"
            for line in range(20)
        )
        for page in range(1, 200)
    ]
    return pdf(*pages, f"BT /F1 9 Tf 40 700 Td ({LAST_PAGE}) Tj ET")


def embedded(outside: Outside) -> list[list[str]]:
    """Return the texts of each request to the embedding model."""
    paths = [item for item in outside.requests if item.url.path.endswith("/embeddings")]
    return [json.loads(item.content)["input"] for item in paths]


def test_question_about_the_last_page_of_a_long_file(
    open_to_files: TestClient, outside: Outside, db: Connection
) -> None:
    outside.reply = says("Behind the red cabinet [1].")
    change(open_to_files, allow_files="on", threshold="100")
    last = attach(open_to_files, ("manual.pdf", long_pdf()), question=KEY_QUESTION)
    told = prompt(outside)
    assert LAST_PAGE in told
    assert "one passage of a long file" in told
    # What the file is about is there too, but most of it is not.
    assert "Part 1.0" in told
    assert len(told) < excerpts.CHOSEN_CHARACTERS + 5_000
    assert "Only the passages that fit the question were used." in last["html"]
    why = open_to_files.get("/assistants/1/messages/1/why").text
    assert "only the passages that fit the question" in why

    # The next question needs no new vectors for the file.
    outside.requests.clear()
    [answered] = chat(open_to_files, "Who checks the machine?", last["conversation"])[-1:]
    assert "Only the passages that fit the question were used." in answered["html"]
    assert all(len(texts) == 1 for texts in embedded(outside))

    # Nothing else can find the file, and it is gone after its conversation is deleted.
    outside.requests.clear()
    change(open_to_files, allow_files="on", threshold="0")
    chat(open_to_files, KEY_QUESTION)
    assert LAST_PAGE not in prompt(outside)
    found = open_to_files.get("/search", params={"question": KEY_QUESTION, "threshold": "0"}).text
    assert "red cabinet" not in found
    open_to_files.post("/assistants/1/chat/delete", data={"conversation": last["conversation"]})
    assert count(db, "attached_file") == 0


def test_short_files_become_long_together(
    open_to_files: TestClient, outside: Outside, db: Connection
) -> None:
    short = b"Nothing of interest is written here. " * 800
    first = attach(open_to_files, ("a.txt", LAST_PAGE.encode() + b"\n" + short))
    assert "Only the passages" not in first["html"]
    assert "one passage of a long file" not in prompt(outside)
    token = first["conversation"]
    second = attach(open_to_files, ("b.txt", short), question=KEY_QUESTION, conversation=token)
    assert "Only the passages" in second["html"]
    assert LAST_PAGE in prompt(outside)
    saved = db.execute("SELECT embedding_model, length(vectors) AS size FROM attached_file")
    assert all(row["embedding_model"] and row["size"] for row in saved)
    # The first answer was given with the whole file, and its page still says nothing else.
    page = open_to_files.get(f"/assistants/1?conversation={token}").text
    assert page.count("Only the passages that fit the question were used.") == 1


def test_changed_embedding_model_reads_long_files_again(
    open_to_files: TestClient, outside: Outside, db: Connection
) -> None:
    token = attach(open_to_files, ("manual.pdf", long_pdf()))["conversation"]
    with db.transaction():
        db.execute("UPDATE attached_file SET embedding_model = '1:acme/old', vectors = 'ab'")
    chat(open_to_files, KEY_QUESTION, token)
    assert LAST_PAGE in prompt(outside)
    [row] = db.execute("SELECT embedding_model FROM attached_file").fetchall()
    assert row["embedding_model"] != "1:acme/old"


def test_failed_embedding_model_saves_no_long_file(
    open_to_files: TestClient, outside: Outside, db: Connection
) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(402, json={"error": {"message": "Pay"}})
        return openrouter(request)

    outside.reply = reply
    assert "error" in attach(open_to_files, ("manual.pdf", long_pdf()))
    assert count(db, "message") == count(db, "attached_file") == 0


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


NETWORK = "Diagram: the router in the cellar feeds two switches."


def look_or_answer(
    description: str | httpx.Response = NETWORK,
) -> Callable[[httpx.Request], httpx.Response]:
    """An OpenRouter that describes pictures, names them in the search, and answers the rest."""

    def reply(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/chat/completions"):
            return openrouter(request)
        [system, *_] = json.loads(request.content)["messages"]
        if "You describe pictures" in system["content"]:
            if isinstance(description, httpx.Response):
                return description
            return httpx.Response(200, text=chat_events(description))
        if "Last question:" in str(json.loads(request.content)["messages"]):
            return httpx.Response(200, text=chat_events("Where is the router?"))
        return httpx.Response(200, text=chat_events("In the cellar [1]."))

    return reply


@pytest.fixture
def open_to_pictures(assistant: TestClient, outside: Outside) -> TestClient:
    settings = {"allow_files": "on", "threshold": "100", "picture_model": "1:acme/chat"}
    assert change(assistant, **settings).status_code == 303
    outside.reply = look_or_answer()
    return assistant


def test_pictures_need_files_and_a_picture_model(assistant: TestClient, outside: Outside) -> None:
    outside.reply = look_or_answer()
    page = "/assistants/1"
    change(assistant, allow_files="on")
    assert ".png" not in assistant.get(page).text
    chosen = DEFAULTS | {"picture": "1:acme/chat"}
    assert assistant.post("/models/defaults", data=chosen).status_code == 303
    assert ".png" in assistant.get(page).text
    assert "html" in attach(assistant, ("a.png", picture()))
    change(assistant, allow_files="")
    assert "does not accept files" in attach(assistant, ("a.png", picture()))["error"]


def test_unknown_picture_model_is_refused(assistant: TestClient) -> None:
    assert change(assistant, picture_model="1:acme/none").status_code == 400


def test_answer_uses_the_description_of_the_picture(
    open_to_pictures: TestClient, outside: Outside, db: Connection
) -> None:
    last = attach(open_to_pictures, ("plan.webp", picture(format="WEBP")), question="Where is it?")
    look, rewrite, answered = chat_requests(outside)
    [shown, asked] = look["messages"][1]["content"]
    assert shown["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "Where is it?" in asked["text"]
    # The search looks for what the picture shows.
    assert NETWORK in str(rewrite["messages"])
    [embedded] = [item for item in outside.requests if item.url.path.endswith("/embeddings")][-1:]
    assert "Where is the router?" in embedded.content.decode()
    assert NETWORK in answered["messages"][0]["content"]
    assert "Picture, described by a model" in last["html"]

    # Later questions use the description. The picture itself is not kept or sent again.
    [saved] = db.execute("SELECT * FROM attached_file").fetchall()
    assert NETWORK in str(saved)
    chat(open_to_pictures, "And the switches?", last["conversation"])
    later = chat_requests(outside)[3:]
    assert NETWORK in later[-1]["messages"][0]["content"]
    assert "image_url" not in str(later)
    assert "Picture:" not in str(later[0]["messages"])


def test_visitor_of_a_published_chat_can_attach_a_picture(
    open_to_pictures: TestClient, outside: Outside
) -> None:
    open_to_pictures.post("/assistants/1/publish", data=LOOK)
    set_state(open_to_pictures, "publish")
    address = f"/chat/{public_id(open_to_pictures)}"
    open_to_pictures.cookies.clear()
    assert ".png" in open_to_pictures.get(address).text
    attach(open_to_pictures, ("a.jpg", picture(format="JPEG")), address=address)
    assert NETWORK in prompt(outside)


@pytest.mark.parametrize(
    ("name", "content", "problem"),
    [
        ("a.png", b"broken", "a.png: This picture is damaged or too large."),
        ("a.tiff", b"A", "a.tiff: this type of file"),
    ],
)
def test_unsuitable_picture_is_refused_with_the_reason(
    open_to_pictures: TestClient, outside: Outside, name: str, content: bytes, problem: str
) -> None:
    assert problem in attach(open_to_pictures, (name, content))["error"]
    assert chat_requests(outside) == []


def test_failed_picture_model_saves_nothing(
    open_to_pictures: TestClient, outside: Outside, db: Connection
) -> None:
    outside.reply = look_or_answer(httpx.Response(402, json={"error": {"message": "Pay"}}))
    assert "error" in attach(open_to_pictures, ("a.png", picture()))
    assert count(db, "message") == count(db, "attached_file") == 0
