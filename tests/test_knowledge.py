import html
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.db import Connection
from ragitup.jobs import store as jobs
from ragitup.knowledge import parsing
from ragitup.knowledge.layout import LayoutError
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from tests.conftest import (
    ADMIN,
    DEFAULTS,
    Outside,
    ask,
    openrouter,
    passages,
    saved_files,
    upload,
    wait_for_files,
)
from tests.test_parsing import (
    email,
    excel_file,
    pdf,
    pdf_with_text,
    pdf_without_text,
    scanned_pdf,
    slides_file,
    word_file,
)

SETTINGS = {
    "name": "Handbook",
    "parser": "general",
    "chunk_size": "50",
    "overlap": "0",
    "delimiters": r"\n .",
    "pdf_reader": "fast",
    "read_scans": "",
    "heading_level": "0",
    "combine_sections": "on",
    "table_context": "0",
    "part_size": "0",
    "name_weight": "0",
    "priority": "0",
    "write_keywords": "0",
    "write_questions": "0",
    "picture_limit": "0",
}
RULES = b"Refunds are paid within 14 days.\nThe office opens at nine."


def test_knowledge_base_needs_default_models(connected: TestClient) -> None:
    assert "choose the default models" in connected.get("/knowledge").text
    assert connected.get("/knowledge/new").headers["location"] == "/knowledge"
    assert connected.post("/knowledge", data={"name": "Handbook"}).status_code == 400
    connected.post("/models/defaults", data=DEFAULTS)
    assert "/knowledge/new" in connected.get("/knowledge").text
    assert 'name="name"' in connected.get("/knowledge/new").text
    assert connected.post("/knowledge", data={"name": "Handbook"}).status_code == 303


@pytest.mark.parametrize(("name", "message"), [(" ", "Enter a name"), ("HANDBOOK", "already a")])
def test_bad_names_are_explained(builder: TestClient, name: str, message: str) -> None:
    response = builder.post("/knowledge", data={"name": name})
    assert response.status_code == 400
    assert message in response.text


def test_splitting_is_chosen_with_the_first_settings(builder: TestClient) -> None:
    form = {"name": "FAQ", "parser": "qa"}
    assert builder.post("/knowledge", data=form).status_code == 303
    assert '<option value="qa" selected>' in builder.get("/knowledge/2/settings").text
    response = builder.post("/knowledge", data={**form, "parser": "other"})
    assert response.status_code == 400
    assert "Choose how files are split" in response.text


def test_files_are_not_read_before_the_sign_in_check(builder: TestClient) -> None:
    # Reading this broken form would answer with 400.
    broken: dict[str, Any] = {"content": b"x", "headers": {"Content-Type": "multipart/form-data"}}
    assert builder.post("/knowledge/1/files", **broken).status_code == 400
    builder.cookies.clear()
    assert builder.post("/knowledge/1/files", **broken).headers["location"] == "/login"


def test_rename(builder: TestClient) -> None:
    form = {**SETTINGS, "name": "Staff handbook"}
    assert builder.post("/knowledge/1/settings", data=form).status_code == 303
    assert "Staff handbook" in builder.get("/knowledge").text


@pytest.mark.parametrize(
    "change",
    [
        {"chunk_size": "10"},
        {"chunk_size": "many"},
        {"overlap": "90"},
        {"delimiters": " "},
        {"parser": "magic"},
        {"pdf_reader": "magic"},
        {"heading_level": "7"},
        {"table_context": "501"},
        {"part_size": "1025"},
        {"part_size": "19"},
        {"name_weight": "51"},
        {"priority": "101"},
        {"write_keywords": "21"},
        {"write_questions": "11"},
        {"name": ""},
    ],
)
def test_bad_settings_are_refused(builder: TestClient, change: dict[str, str]) -> None:
    response = builder.post("/knowledge/1/settings", data={**SETTINGS, **change})
    assert response.status_code == 400
    assert 'role="alert"' in response.text


@pytest.mark.parametrize(
    ("name", "content", "question"),
    [
        ("rules.pdf", pdf_with_text("Refunds are paid within 14 days"), "refunds"),
        ("table.docx", word_file(), "lunch"),
        ("rules.txt", RULES, "refunds"),
        ("limits.xlsx", excel_file({"Limits": [["City", "Hotel"], ["Bonn", 120]]}), "hotel"),
        ("mail.eml", email().as_bytes(), "limit"),
        ("page.HTM", b"<h1>Refunds</h1><p>are paid within 14 days", "refunds"),
    ],
)
def test_each_file_type_becomes_searchable(
    builder: TestClient, name: str, content: bytes, question: str
) -> None:
    assert "Ready" in upload(builder, name, content)
    assert question in ask(builder, question).lower()
    assert len(passages(ask(builder, question))) == 1


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("damaged.pdf", b"not a pdf", "damaged"),
        ("empty.txt", b"", "empty"),
        ("scan.pdf", pdf_without_text(), "No text was found."),
    ],
)
def test_unusable_files_fail_with_a_reason(
    builder: TestClient, name: str, content: bytes, message: str
) -> None:
    page = upload(builder, name, content)
    assert "Failed" in page
    assert message in page
    assert "Try again" in page


def test_unsupported_type_is_refused_but_other_files_are_kept(builder: TestClient) -> None:
    files = [("files", ("virus.exe", b"MZ")), ("files", ("../../rules.txt", RULES))]
    response = builder.post("/knowledge/1/files", files=files)
    assert response.status_code == 400
    assert "virus.exe: this type of file cannot be added" in response.text
    page = wait_for_files(builder)
    assert ">rules.txt<" in page
    assert "virus" not in page


def test_questions_and_answers(builder: TestClient) -> None:
    builder.post("/knowledge/1/settings", data={**SETTINGS, "parser": "qa"})
    upload(builder, "faq.txt", b"Q: When is lunch?\nA: At noon.\nQ: Who pays?\nA: The company.")
    page = builder.get("/documents/1").text
    assert passages(page) == [
        "Question: When is lunch?\nAnswer: At noon.",
        "Question: Who pays?\nAnswer: The company.",
    ]
    assert "No questions were found" in upload(builder, "rules.txt", RULES)


GUIDE = b"# Leave\n## Vacation\n25 days.\n## Sick days\nCall us.\n# Pay\nMonthly.\n"


@pytest.mark.parametrize(
    ("change", "found"),
    [
        (
            {"combine_sections": ""},
            ["Leave > Vacation\n25 days.", "Leave > Sick days\nCall us.", "Pay\nMonthly."],
        ),
        ({}, ["Leave\nVacation\n25 days.\n\nSick days\nCall us.", "Pay\nMonthly."]),
        (
            {"combine_sections": "", "heading_level": "1"},
            ["Leave\n## Vacation\n25 days.\n## Sick days\nCall us.", "Pay\nMonthly."],
        ),
    ],
)
def test_split_by_section(builder: TestClient, change: dict[str, str], found: list[str]) -> None:
    builder.post("/knowledge/1/settings", data={**SETTINGS, "parser": "manual", **change})
    upload(builder, "guide.md", GUIDE)
    page = builder.get("/documents/1").text
    assert passages(page) == [html.escape(text) for text in found]


TITLE_SLIDE = "Travel rules\nBook early\nAsk Ada\nfirst\nMention the new form."
LIMITS_SLIDE = "Limits\nCity\tLimits\nBonn\t120\t30\nBonn\t90\t20\nIn a group"


@pytest.mark.parametrize(
    ("parser", "name", "content", "found"),
    [
        (
            "table",
            "limits.csv",
            b"City,Hotel\nBonn,120\nOslo,210\n",
            ["City: Bonn\nHotel: 120", "City: Oslo\nHotel: 210"],
        ),
        ("slides", "talk.pptx", slides_file(), [TITLE_SLIDE, LIMITS_SLIDE]),
        ("slides", "talk.pdf", pdf_with_text("Our plan", "Questions"), ["Our plan", "Questions"]),
        ("whole", "guide.md", GUIDE, [GUIDE.decode().strip()]),
    ],
)
def test_split_by_row_page_or_not_at_all(
    builder: TestClient, parser: str, name: str, content: bytes, found: list[str]
) -> None:
    builder.post("/knowledge/1/settings", data={**SETTINGS, "parser": parser})
    assert "Ready" in upload(builder, name, content)
    assert passages(builder.get("/documents/1").text) == found


@pytest.mark.parametrize(
    ("parser", "status", "message"),
    [
        ("manual", "Ready", "No headings were found, so this file was split like General"),
        ("table", "Ready", "No table was found, so this file was split like General"),
        ("slides", "Failed", "Only PDF and PowerPoint files have pages"),
        ("whole", "Failed", "too long for one passage"),
    ],
)
def test_file_that_does_not_fit_the_way_to_split_is_explained(
    builder: TestClient, parser: str, status: str, message: str
) -> None:
    builder.post("/knowledge/1/settings", data={**SETTINGS, "parser": parser})
    page = upload(builder, "rules.txt", RULES * 400)
    assert status in page
    assert message in page


def test_only_the_thorough_reader_uses_docling(
    builder: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop(path: Path, first: int, last: int) -> list[dict[str, Any]]:
        raise LayoutError("Choose the fast PDF reader in the settings.")

    monkeypatch.setattr(parsing, "read_layout", stop)
    assert '<option value="thorough" selected>' in builder.get("/knowledge/1/settings").text
    page = upload(builder, "rules.pdf", pdf_with_text("Refunds take 14 days"))
    assert "Failed" in page
    assert "Choose the fast PDF reader" in page
    builder.post("/knowledge/1/settings", data=SETTINGS)
    builder.post("/knowledge/1/process")
    assert "Failed" not in wait_for_files(builder)


def test_scanned_pages_are_read_until_that_is_turned_off(
    builder: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read_scans(path: Path, pages: list[int]) -> list[dict[str, Any]]:
        return [{"text": "Refunds take 14 days.", "heading": False, "page": 1}]

    monkeypatch.setattr(parsing, "read_scans", read_scans)
    upload(builder, "scan.pdf", scanned_pdf())
    assert passages(builder.get("/documents/1").text) == ["Refunds take 14 days."]
    builder.post("/knowledge/1/settings", data=SETTINGS)
    builder.post("/knowledge/1/process")
    assert "turn on “Read scanned pages”" in wait_for_files(builder)
    upload(builder, "photo.JPG", b"always read")
    assert passages(builder.get("/documents/2").text) == ["Refunds take 14 days."]


def test_new_knowledge_base_cleans_files_and_an_existing_choice_is_kept(
    builder: TestClient,
) -> None:
    contents = "Contents\nLeave ..... 2\nPay ..... 3\nTravel ..... 4\n"
    text = (contents + "You have 25 vacation days.\n").encode()
    upload(builder, "rules.txt", text)
    assert passages(builder.get("/documents/1").text) == ["You have 25 vacation days."]
    builder.post("/knowledge/1/settings", data=SETTINGS)
    builder.post("/knowledge/1/process")
    wait_for_files(builder)
    assert "Contents" in passages(builder.get("/documents/1").text)[0]


def test_repeated_page_headers_are_left_out(builder: TestClient) -> None:
    lines = "BT /F1 12 Tf 20 TL 72 720 Td (Staff handbook) Tj T* (Rule {}.) Tj ET"
    file = pdf(*[lines.format(name) for name in ("one", "two", "three")])
    builder.post("/knowledge/1/settings", data={**SETTINGS, "skip_page_edges": "on"})
    upload(builder, "rules.pdf", file)
    [passage] = passages(builder.get("/documents/1").text)
    assert passage.split("\n") == ["Staff handbook", "Rule one.", "Rule two.", "Rule three."]


def test_choosing_the_pages_of_a_pdf(builder: TestClient) -> None:
    upload(builder, "talk.pdf", pdf_with_text("Cover", "Our plan", "Thanks"))
    assert "Pages to read" in builder.get("/documents/1").text
    assert builder.post("/documents/1/pages", data={"pages": "2"}).status_code == 303
    wait_for_files(builder)
    page = builder.get("/documents/1").text
    assert passages(page) == ["Our plan"]
    assert 'value="2"' in page
    response = builder.post("/documents/1/pages", data={"pages": "two"})
    assert response.status_code == 400
    assert "Enter pages like 1-10, 15" in response.text
    builder.post("/documents/1/pages", data={"pages": "9"})
    assert "only 3 pages" in wait_for_files(builder)
    builder.post("/documents/1/pages", data={"pages": ""})
    wait_for_files(builder)
    assert "Cover" in passages(builder.get("/documents/1").text)[0]


def test_only_pdfs_have_pages(builder: TestClient) -> None:
    upload(builder, "rules.txt", RULES)
    assert "Pages to read" not in builder.get("/documents/1").text
    assert builder.post("/documents/1/pages", data={"pages": "1"}).status_code == 400


def test_processing_again_applies_new_settings(builder: TestClient) -> None:
    upload(builder, "rules.txt", b"The office opens at nine every day. " * 20)
    before = len(passages(builder.get("/documents/1").text))
    builder.post("/knowledge/1/settings", data=SETTINGS)
    builder.post("/knowledge/1/process")
    wait_for_files(builder)
    after = passages(builder.get("/documents/1").text)
    assert len(after) > before
    assert len(passages(ask(builder, "office", top_n="50"))) == len(after)


def chunk_ids(client: TestClient) -> list[str]:
    return re.findall(r'id="passage-(\d+)"', client.get("/documents/1").text)


def test_editing_a_passage_changes_the_next_search(builder: TestClient) -> None:
    upload(builder, "rules.txt", RULES)
    [chunk] = chunk_ids(builder)
    text = "Parking is free for visitors."
    response = builder.post(f"/passages/{chunk}", data={"action": "save", "text": text})
    assert response.status_code == 303
    assert passages(ask(builder, "parking visitors")) == [text]
    assert passages(ask(builder, "refunds paid")) == []


def test_turning_a_passage_off_and_on_changes_the_next_search(builder: TestClient) -> None:
    upload(builder, "rules.txt", RULES)
    [chunk] = chunk_ids(builder)
    builder.post(f"/passages/{chunk}", data={"action": "disable"})
    assert passages(ask(builder, "refunds")) == []
    # Editing must not turn it back on.
    builder.post(f"/passages/{chunk}", data={"action": "save", "text": "Refunds are slow."})
    assert passages(ask(builder, "refunds")) == []
    builder.post(f"/passages/{chunk}", data={"action": "enable"})
    assert passages(ask(builder, "refunds")) == ["Refunds are slow."]


def test_adding_and_deleting_a_passage(builder: TestClient) -> None:
    upload(builder, "rules.txt", RULES)
    builder.post("/documents/1/passages", data={"text": "Parking is free."})
    assert passages(ask(builder, "parking")) == ["Parking is free."]
    builder.post(f"/passages/{chunk_ids(builder)[1]}", data={"action": "delete"})
    assert passages(ask(builder, "parking")) == []
    assert len(chunk_ids(builder)) == 1


def test_bad_passage_is_explained_and_the_text_is_kept(builder: TestClient) -> None:
    upload(builder, "rules.txt", RULES)
    assert builder.post("/documents/1/passages", data={"text": " "}).status_code == 400
    long = "x" * 20_001
    response = builder.post(
        f"/passages/{chunk_ids(builder)[0]}", data={"action": "save", "text": long}
    )
    assert response.status_code == 400
    assert long in response.text


def test_finding_and_paging_passages(builder: TestClient) -> None:
    builder.post("/knowledge/1/settings", data=SETTINGS)
    text = "\n".join(f"Rule {n} says 100% of things {'x' * 150}." for n in range(60))
    upload(builder, "rules.txt", text.encode())
    assert "Page 1 of 3" in builder.get("/documents/1").text
    assert len(passages(builder.get("/documents/1?page=3").text)) == 10
    assert len(passages(builder.get("/documents/1", params={"q": "RULE 42 "}).text)) == 1
    assert "Page 1 of 3" in builder.get("/documents/1", params={"q": "100%"}).text


def test_deleting_a_file_removes_everything(builder: TestClient, config: Config) -> None:
    upload(builder, "rules.txt", RULES)
    assert builder.post("/documents/1/delete").headers["location"] == "/knowledge/1"
    assert builder.get("/documents/1").status_code == 404
    assert passages(ask(builder, "refunds")) == []
    assert saved_files(config) == []


def test_deleting_a_knowledge_base_removes_everything(
    builder: TestClient, config: Config, index: Index
) -> None:
    upload(builder, "rules.txt", RULES)
    assert builder.post("/knowledge/1/delete").headers["location"] == "/knowledge"
    assert builder.get("/knowledge/1").status_code == 404
    assert saved_files(config) == []
    assert index.find("1:acme/embed", [1], "refunds", [0.1] * 256, 10) == {}


def test_nothing_is_deleted_while_search_is_down(
    builder: TestClient, config: Config, outside: Outside, broken_index: Index
) -> None:
    upload(builder, "rules.txt", RULES)
    app = create_app(config, httpx.MockTransport(outside), broken_index)
    with TestClient(app, follow_redirects=False) as offline:
        offline.post("/login", data=ADMIN)
        for url in ("/documents/1/delete", "/knowledge/1/delete"):
            response = offline.post(url)
            assert response.status_code == 400
            assert "Nothing was deleted" in response.text
        assert "not responding" in ask(offline, "refunds")
    assert passages(ask(builder, "refunds")) != []


def test_file_interrupted_by_a_restart_is_finished(
    builder: TestClient, config: Config, db: Connection, outside: Outside, index: Index
) -> None:
    upload(builder, "rules.txt", RULES)
    # Two workers on one database would remove each other's search entries.
    builder.app.state.worker.stop()  # type: ignore[attr-defined]
    # The state left behind when the app stops in the middle of processing.
    with db.transaction():
        jobs.enqueue(db, 1)
    jobs.start_next(db, 2**40)
    db.execute("UPDATE document SET status = 'processing'")
    app = create_app(config, httpx.MockTransport(outside), index)
    with TestClient(app, follow_redirects=False) as restarted:
        restarted.post("/login", data=ADMIN)
        assert "Ready" in wait_for_files(restarted)
        assert len(passages(ask(restarted, "refunds"))) == 1


def test_file_waits_while_openrouter_is_down(builder: TestClient, outside: Outside) -> None:
    normal = outside.reply
    outside.reply = lambda request: httpx.Response(503)
    builder.post("/knowledge/1/files", files={"files": ("rules.txt", RULES)})
    page = ""
    for _ in range(200):
        page = builder.get("/knowledge/1/files").text
        if "Trying again soon" in page:
            break
    assert "HTTP 503" in page
    outside.reply = normal
    builder.post("/documents/1/process")
    assert "Ready" in wait_for_files(builder)


def test_long_file_list_is_split_into_pages(
    builder: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ragitup.knowledge.listing.FILES_PER_PAGE", 2)
    for name in ("first.txt", "second.txt", "third.txt"):
        upload(builder, name, RULES)
    page = builder.get("/knowledge/1").text
    assert "third.txt" in page and "first.txt" not in page
    assert "Page 1 of 2" in page
    page = builder.get("/knowledge/1?page=2").text
    assert "first.txt" in page and "third.txt" not in page


def test_embedding_model_can_change_until_there_are_passages(
    builder: TestClient, outside: Outside
) -> None:
    builder.post("/models/connections/1/models", data={"type": "embedding", "model": "acme/new"})

    def reply(request: httpx.Request) -> httpx.Response:
        if b'"acme/embed"' in request.content:
            return httpx.Response(400, json={"error": {"message": "DEGRADED"}})
        return openrouter(request)

    outside.reply = reply
    page = upload(builder, "rules.txt", RULES)
    assert "The provider says: “DEGRADED”" in page
    assert "Change embedding model" in builder.get("/knowledge/1/settings").text
    unknown = builder.post("/knowledge/1/model", data={"model": "1:acme/unknown"})
    assert "is not in the list" in unknown.text
    # The failed file is processed again with the new model.
    assert builder.post("/knowledge/1/model", data={"model": "1:acme/new"}).status_code == 303
    assert "Ready" in wait_for_files(builder)
    assert passages(ask(builder, "refunds"))

    page = builder.get("/knowledge/1/settings").text
    assert "acme/new (OpenRouter)" in page
    assert "Change embedding model" not in page
    outside.reply = openrouter
    late = builder.post("/knowledge/1/model", data={"model": "1:acme/embed"})
    assert "only while there are no passages" in late.text


def test_embedding_model_cannot_change_during_processing(
    builder: TestClient, outside: Outside
) -> None:
    outside.reply = lambda r: (
        httpx.Response(503) if r.url.path.endswith("/embeddings") else openrouter(r)
    )
    builder.post("/knowledge/1/files", files={"files": ("rules.txt", RULES)})
    response = builder.post("/knowledge/1/model", data={"model": "1:acme/embed"})
    assert "only while there are no passages" in response.text
