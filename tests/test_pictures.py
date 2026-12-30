"""Pictures in files, which a stand-in for the picture model describes."""

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import docx
import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation

from ragitup.knowledge import asking, parsing, pictures
from ragitup.knowledge.parsing import Place
from ragitup.knowledge.pictures import find_pictures
from tests.conftest import (
    DEFAULTS,
    Outside,
    ask,
    chat_events,
    openrouter,
    passages,
    upload,
    wait_for_files,
)
from tests.test_knowledge import SETTINGS
from tests.test_parsing import pdf_with_text, scanned_pdf

PLAN = "Diagram of the network: the router in the cellar feeds two switches."
FAILED = httpx.Response(402, json={"error": {"message": "Pay"}})


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asking, "RETRY_DELAYS", (0, 0))


@pytest.fixture(autouse=True)
def no_text_in_scans(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing, "read_scans", lambda path, pages: [])


@pytest.fixture
def seeing(builder: TestClient, outside: Outside) -> TestClient:
    """Knowledge base 1 describes 3 pictures of each file."""
    chosen = DEFAULTS | {"picture": "1:acme/chat"}
    assert builder.post("/models/defaults", data=chosen).status_code == 303
    save(builder)
    outside.reply = sees(PLAN)
    return builder


def save(client: TestClient, **settings: str) -> None:
    form = SETTINGS | {"picture_limit": "3"} | settings
    assert client.post("/knowledge/1/settings", data=form).status_code == 303


def sees(reply: str | httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    """An OpenRouter whose picture model gives this reply."""

    def answer(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/chat/completions"):
            return openrouter(request)
        return httpx.Response(200, text=chat_events(reply)) if isinstance(reply, str) else reply

    return answer


def requests(outside: Outside) -> list[Any]:
    """Return the messages of each request to the picture model."""
    sent = [item for item in outside.requests if item.url.path.endswith("/chat/completions")]
    return [json.loads(item.content)["messages"] for item in sent]


def picture(color: str = "teal", size: tuple[int, int] = (300, 200), format: str = "PNG") -> bytes:
    target = io.BytesIO()
    Image.new("RGB", size, color).save(target, format)
    return target.getvalue()


def word(*colors: str) -> bytes:
    document = docx.Document()
    document.add_paragraph("The office opens at nine.")
    document.add_heading("Cabling", 1)
    for color in colors:
        document.add_picture(io.BytesIO(picture(color)))
    target = io.BytesIO()
    document.save(target)
    return target.getvalue()


def slides() -> bytes:
    deck = Presentation()
    for title in ("Cellar", "Secret", "Attic"):
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        assert slide.shapes.title is not None
        slide.shapes.title.text = title
        slide.shapes.add_picture(io.BytesIO(picture(size=(40, 40))), 0, 0)
        color = {"Cellar": "teal", "Secret": "red", "Attic": "navy"}[title]
        slide.shapes.add_picture(io.BytesIO(picture(color)), 0, 0)
    deck.slides[1]._element.set("show", "0")
    target = io.BytesIO()
    deck.save(target)
    return target.getvalue()


def again(client: TestClient, document: int = 1) -> str:
    client.post(f"/documents/{document}/process")
    return wait_for_files(client)


def test_diagram_without_text_is_found(seeing: TestClient) -> None:
    assert "Ready" in upload(seeing, "plan.png", picture())
    [found] = passages(ask(seeing, "What does the router feed?"))
    assert found == f"Picture, described by a model:\n{PLAN}"


def test_nothing_is_sent_unless_it_is_turned_on(seeing: TestClient, outside: Outside) -> None:
    save(seeing, picture_limit="0")
    upload(seeing, "office.docx", word("teal"))
    assert "No text was found" in upload(seeing, "plan.png", picture())
    assert requests(outside) == []


def test_pictures_of_word_files_have_the_heading_above_them(
    seeing: TestClient, outside: Outside
) -> None:
    save(seeing, picture_prompt="Name each cable.", language="German")
    upload(seeing, "office.docx", word("teal"))
    texts = passages(seeing.get("/documents/1").text)
    assert texts == [
        "The office opens at nine.\nCabling",
        f"Picture (“Cabling”), described by a model:\n{PLAN}",
    ]
    [[instructions, question]] = requests(outside)
    assert "Name each cable." in instructions["content"]
    assert "in German" in instructions["content"]
    image, text = question["content"]
    assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "“office.docx”" in text["text"]
    assert "Cabling" in text["text"]


def test_pictures_on_slides_have_their_number_and_title(seeing: TestClient) -> None:
    upload(seeing, "tour.pptx", slides())
    texts = passages(seeing.get("/documents/1").text)
    # The hidden slide and the small icons are left out.
    assert [text.splitlines()[0] for text in texts if text.startswith("Picture")] == [
        "Picture on page 1 (“Cellar”), described by a model:",
        "Picture on page 3 (“Attic”), described by a model:",
    ]


def test_picture_beside_text_in_a_pdf(
    seeing: TestClient, monkeypatch: pytest.MonkeyPatch, outside: Outside
) -> None:
    items = [
        {"text": "Rules", "heading": False, "page": 2},
        {"picture": [0.1, 0.5, 0.9, 0.8], "about": "Figure 1: Cables", "page": 2},
        {"picture": [0.1, 0.1, 0.12, 0.12], "about": "", "page": 2},
        {"picture": [0.1, 0.5, 0.9, 0.8], "about": "Not chosen", "page": 3},
    ]
    monkeypatch.setattr(parsing, "read_layout", lambda path, first, last: items)
    save(seeing, pdf_reader="thorough")
    seeing.post("/knowledge/1/files", files={"files": ("a.pdf", pdf_with_text("1", "2", "3"))})
    wait_for_files(seeing)
    outside.requests.clear()
    seeing.post("/documents/1/pages", data={"pages": "2"})
    wait_for_files(seeing)
    assert passages(seeing.get("/documents/1").text) == [
        "Rules",
        f"Picture on page 2 (“Figure 1: Cables”), described by a model:\n{PLAN}",
    ]


@pytest.mark.parametrize("read_scans", ["", "on"])
def test_scanned_page_without_text_is_described_as_a_whole(
    seeing: TestClient, read_scans: str
) -> None:
    save(seeing, read_scans=read_scans)
    assert "Ready" in upload(seeing, "scan.pdf", scanned_pdf())
    [found] = passages(seeing.get("/documents/1").text)
    assert found == f"Picture on page 1, described by a model:\n{PLAN}"


def test_the_same_picture_is_never_paid_twice(seeing: TestClient, outside: Outside) -> None:
    upload(seeing, "office.docx", word("teal", "teal", "navy"))
    assert len(requests(outside)) == 2
    again(seeing)
    assert len(requests(outside)) == 2
    save(seeing, picture_prompt="Be brief.")
    again(seeing)
    assert len(requests(outside)) == 4


def test_limit_for_each_file(seeing: TestClient, outside: Outside) -> None:
    save(seeing, picture_limit="1")
    page = upload(seeing, "office.docx", word("teal", "navy"))
    assert "Ready" in page
    assert "up to the limit of 1 in the settings" in page
    assert len(requests(outside)) == 1


def test_text_is_processed_also_if_the_model_fails(seeing: TestClient, outside: Outside) -> None:
    outside.reply = sees(FAILED)
    page = upload(seeing, "office.docx", word("teal", "navy"))
    assert "Ready" in page
    assert "2 of 2 pictures were not described." in page
    assert "no credits left" in page
    assert passages(seeing.get("/documents/1").text) == ["The office opens at nine.\nCabling"]
    outside.reply = sees(PLAN)
    assert "not described" not in again(seeing)
    assert len(passages(seeing.get("/documents/1").text)) == 3


def test_file_without_text_says_why_nothing_was_described(
    seeing: TestClient, outside: Outside
) -> None:
    outside.reply = sees(FAILED)
    page = upload(seeing, "plan.png", picture())
    assert "Failed" in page
    assert "1 of 1 pictures were not described." in page


def test_missing_picture_model_is_explained(builder: TestClient, outside: Outside) -> None:
    save(builder)
    assert "choose a picture model on the Models page" in builder.get("/knowledge/1/settings").text
    page = upload(builder, "office.docx", word("teal"))
    assert "Ready" in page
    assert "Choose a default picture model" in page
    assert requests(outside) == []


def test_decoration_gets_no_passage(seeing: TestClient, outside: Outside) -> None:
    outside.reply = sees("NOTHING.")
    page = upload(seeing, "office.docx", word("teal"))
    assert "not described" not in page
    assert len(passages(seeing.get("/documents/1").text)) == 1
    again(seeing)
    assert len(requests(outside)) == 1


def test_labels_of_a_picture_come_from_its_description(
    seeing: TestClient, outside: Outside
) -> None:
    form = {"name": "Topic", "kind": "text", "written": "on"}
    assert seeing.post("/knowledge/1/labels", data=form).status_code == 303
    upload(seeing, "plan.png", picture())
    assert PLAN in requests(outside)[-1][-1]["content"]


@pytest.mark.parametrize("limit", ["-1", "201", "x"])
def test_impossible_limits_are_refused(seeing: TestClient, limit: str) -> None:
    form = SETTINGS | {"picture_limit": limit}
    assert seeing.post("/knowledge/1/settings", data=form).status_code == 400


def save_file(folder: Path, content: bytes) -> Path:
    path = folder / "file"
    path.write_bytes(content)
    return path


def test_large_and_transparent_pictures_become_small_and_white(tmp_path: Path) -> None:
    target = io.BytesIO()
    Image.new("RGBA", (3200, 1600), (0, 0, 0, 0)).save(target, "PNG")
    found = find_pictures(save_file(tmp_path, target.getvalue()), "picture", [], 5)
    [one] = found.pictures
    with Image.open(io.BytesIO(one.data)) as opened:
        assert (opened.format, opened.size) == ("JPEG", (1600, 800))
        assert opened.getpixel((5, 5)) == (255, 255, 255)


def test_part_of_a_pdf_page_is_cut_out(tmp_path: Path) -> None:
    path = save_file(tmp_path, pdf_with_text("Router"))
    # The text is at 72 points from the left and the top of a page of 612 by 792.
    places = [Place(1, (0.1, 0.05, 0.3, 0.15)), Place(1, (0.5, 0.5, 0.9, 0.9)), Place(1)]
    with_text, empty, whole = find_pictures(path, "pdf", places, 5).pictures
    darkest: list[Any] = []
    for one in (with_text, empty, whole):
        with Image.open(io.BytesIO(one.data)) as opened:
            darkest.append(opened.convert("L").getextrema()[0])
    assert darkest[0] < 50 < 200 < darkest[1]
    assert darkest[2] < 50


def test_damaged_pictures_are_counted(tmp_path: Path) -> None:
    content = word("teal")
    broken = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as old, zipfile.ZipFile(broken, "w") as new:
        for name in old.namelist():
            new.writestr(name, b"broken" if name.endswith(".png") else old.read(name))
    found = find_pictures(save_file(tmp_path, broken.getvalue()), "docx", [], 5)
    assert (found.pictures, found.unreadable) == ([], 1)


def test_slow_file_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pictures, "SECONDS", 0.01)
    with pytest.raises(pictures.PicturesError):
        find_pictures(save_file(tmp_path, picture()), "picture", [], 5)
