"""An emoji is stored as two halves in some formats. Services and files sometimes cut it apart."""

import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.accounts.store import add_first_account
from ragitup.characters import without_halves
from ragitup.db import Connection, migrate, single
from ragitup.knowledge import parsing
from tests.conftest import Outside, openrouter
from tests.test_assistants import chat

FIRST, SECOND = "\ud83d", "\ude00"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Yes 😀 ä", "Yes 😀 ä"),
        (f"{FIRST}{SECOND}!", "😀!"),
        (f"a {FIRST} b", "a \ufffd b"),
        (f"{SECOND}a{FIRST}", "\ufffda\ufffd"),
        ("", ""),
    ],
)
def test_halves_are_joined_or_replaced(text: str, expected: str) -> None:
    assert without_halves(text) == expected


def test_database_saves_text_with_half_a_character(db: Connection) -> None:
    migrate(db)
    add_first_account(db, f"ada{FIRST}", "hash")
    assert single(db, "SELECT username FROM account")["username"] == "ada\ufffd"


@pytest.mark.parametrize(
    ("pieces", "expected"),
    [
        (("Yes ", FIRST, f"{SECOND} fine"), "Yes 😀 fine"),
        (("Yes ", FIRST, " fine"), "Yes \ufffd fine"),
        (("Yes fine ", FIRST), "Yes fine \ufffd"),
    ],
)
def test_answer_with_a_cut_character_is_shown(
    assistant: TestClient, outside: Outside, pieces: tuple[str, ...], expected: str
) -> None:
    events = "".join(
        f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n" for piece in pieces
    )

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, text=events + "data: [DONE]\n\n")
        return openrouter(request)

    outside.reply = reply
    lines = chat(assistant, "How many vacation days?")
    assert "".join(line.get("text", "") for line in lines).strip() == expected
    assert expected in lines[-1]["html"]


def test_file_fails_with_the_reason_of_the_provider(builder: TestClient, outside: Outside) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/embeddings"):
            message = json.dumps({"error": {"message": f"Bad text {FIRST}"}})
            return httpx.Response(400, text=message)
        return openrouter(request)

    outside.reply = reply
    files = {"files": ("a.txt", b"Some text here.")}
    builder.post("/knowledge/1/files", files=files)
    deadline = time.monotonic() + 10
    while "did not accept the request" not in builder.get("/knowledge/1").text:
        assert time.monotonic() < deadline
        time.sleep(0.1)


def pdf(code: str) -> bytes:
    """Return a page with "Hello A", whose font says that A means this UTF-16 code."""
    meaning = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def"
        " 1 begincodespacerange <00> <FF> endcodespacerange"
        f" 1 beginbfchar <41> <{code}> endbfchar endcmap end end"
    )
    page = "BT /F1 20 Tf 50 700 Td (Hello A) Tj ET"
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R"
        "/Resources<</Font<</F1 5 0 R>>>>>>",
        f"<</Length {len(page)}>>stream\n{page}\nendstream",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica/ToUnicode 6 0 R>>",
        f"<</Length {len(meaning)}>>stream\n{meaning}\nendstream",
    ]
    text, places = "%PDF-1.4\n", []
    for number, item in enumerate(objects, 1):
        places.append(len(text))
        text += f"{number} 0 obj\n{item}\nendobj\n"
    start = len(text)
    text += "xref\n0 7\n0000000000 65535 f \n"
    text += "".join(f"{place:010} 00000 n \n" for place in places)
    text += f"trailer<</Size 7/Root 1 0 R>>\nstartxref\n{start}\n%%EOF"
    return text.encode()


@pytest.mark.parametrize(("code", "expected"), [("D83D", "\ufffd"), ("D83DDE00", "😀")])
def test_pdf_with_half_a_character_can_be_read(tmp_path: Path, code: str, expected: str) -> None:
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(code))
    [block] = parsing.read_blocks(path, "pdf")
    assert block.text.strip() == f"Hello {expected}"
