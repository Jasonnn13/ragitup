"""The viewer that shows a file beside its passages."""

import io
import re
import time
from pathlib import Path

import docx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from ragitup.config import Config
from ragitup.db import Connection
from ragitup.knowledge import viewing
from tests.browser import Reply, page_after
from tests.conftest import join, saved_files, storage, upload
from tests.test_parsing import excel_file, pdf_with_text, slides_file
from tests.test_pictures import picture

VIEW = "/documents/1/view"


def view(client: TestClient, name: str, content: bytes) -> str:
    client.post("/knowledge/1/files", files={"files": (name, content)})
    response = client.get(VIEW)
    assert response.status_code == 200
    return re.sub(r">\s+", ">", response.text)


def test_word_file_has_headings_and_merged_cells(builder: TestClient) -> None:
    document = docx.Document()
    document.add_heading("Leave", 1)
    document.add_paragraph("You have 25 days.")
    table = document.add_table(2, 2)
    table.cell(0, 0).text = "Team"
    table.cell(1, 0).merge(table.cell(1, 1)).text = "Everyone"
    content = io.BytesIO()
    document.save(content)
    page = view(builder, "leave.docx", content.getvalue())
    assert "<h3>Leave</h3><p>You have 25 days.\n</p>" in page
    assert "<tr><td>Team</td><td></td></tr>" in page
    assert '<tr><td colspan="2">Everyone</td></tr>' in page


def test_sheets_and_slides_are_told_apart(builder: TestClient) -> None:
    sheets = excel_file({"Prices": [["Item", "Price"], ["Chair", 9]], "Stores": [["City", "Zip"]]})
    page = view(builder, "prices.xlsx", sheets)
    assert "<h3>Prices</h3>" in page
    assert "<tr><td>Chair</td><td>9</td></tr>" in page
    assert "<h3>Stores</h3>" in page
    builder.post("/documents/1/delete")
    builder.post("/knowledge/1/files", files={"files": ("trip.pptx", slides_file())})
    page = builder.get("/documents/2/view").text
    assert page.index("Slide 1") < page.index("Book early") < page.index("Slide 2")


def test_markdown_keeps_its_paragraphs(builder: TestClient) -> None:
    page = view(builder, "notes.md", b"## Lunch\nSoup\nPasta\n\nClosed on Sunday\n")
    assert "<h4>Lunch</h4><p>Soup\nPasta\n</p><p>Closed on Sunday\n</p>" in page


@pytest.mark.parametrize("name", ["page.html", "notes.txt"])
def test_scripts_in_a_file_never_run(builder: TestClient, name: str) -> None:
    page = view(builder, name, b"<script>alert(1)</script><p>Refunds &lt;img src=x onerror=a()&gt;")
    assert "Refunds" in page
    assert "<script" not in page
    assert "<img" not in page


def test_long_file_shows_its_beginning(
    builder: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(viewing, "MAX_BLOCKS", 2)
    page = view(builder, "list.csv", b"Name\nAda\nBen\n")
    assert "Ada" in page
    assert "Ben" not in page
    assert "only the beginning" in page


def test_problems_are_explained(builder: TestClient, config: Config) -> None:
    assert "damaged" in view(builder, "broken.docx", b"PK no")
    [key] = saved_files(config)
    storage().delete_object(Bucket="ragitup", Key=key)
    assert "The saved file is missing" in builder.get(VIEW).text


@pytest.mark.parametrize(
    ("format", "media_type"), [("PNG", "image/png"), ("WEBP", "image/webp"), ("BMP", "image/bmp")]
)
def test_picture_is_shown_as_it_is(builder: TestClient, format: str, media_type: str) -> None:
    content = picture(format=format)
    # The name does not have to fit the content.
    builder.post("/knowledge/1/files", files={"files": ("photo.png", content)})
    response = builder.get("/documents/1/picture")
    assert response.content == content
    assert response.headers["content-type"] == media_type
    assert 'src="/documents/1/picture"' in builder.get("/documents/1").text


def test_pages_of_a_tiff_file_are_put_below_each_other(tmp_path: Path) -> None:
    first, second = Image.new("RGB", (300, 200), "red"), Image.new("RGB", (200, 150), "blue")
    first.save(tmp_path / "scan", "TIFF", save_all=True, append_images=[second])
    content, media_type = viewing.read_picture(tmp_path / "scan")
    assert media_type == "image/jpeg"
    with Image.open(io.BytesIO(content)) as whole:
        assert whole.size == (300, 350)


def test_each_address_serves_only_its_own_kinds(builder: TestClient) -> None:
    builder.post("/knowledge/1/files", files={"files": ("a.pdf", pdf_with_text("Refunds"))})
    builder.post("/knowledge/1/files", files={"files": ("b.html", b"<p>Refunds")})
    builder.post("/knowledge/1/files", files={"files": ("c.png", b"<script>alert(1)</script>")})
    for path in ("1/view", "1/picture", "2/picture", "3/view", "3/picture"):
        assert builder.get(f"/documents/{path}").status_code == 404


def test_private_files_of_others_cannot_be_seen(builder: TestClient) -> None:
    builder.post("/knowledge/1/settings", data={"sharing": "private"})
    base = builder.post("/knowledge", data={"name": "Secret", "sharing": "private"})
    builder.post(f"{base.headers['location']}/files", files={"files": ("a.txt", b"Secret")})
    other = join(builder, "ben")
    assert other.get(VIEW).status_code == 404
    assert other.get("/documents/1/picture").status_code == 404
    other.cookies.clear()
    assert other.get(VIEW).headers["location"].startswith("/login")


def test_browsers_accept_the_scripts_of_the_pdf_viewer(visitor: TestClient) -> None:
    for name in ("pdf.min.mjs", "pdf.worker.min.mjs"):
        response = visitor.get(f"/static/pdfjs/{name}")
        assert response.headers["content-type"].startswith("text/javascript")


REPORTS = """<script>
  setInterval(() => {
    const marked = [...CSS.highlights.get("passage") ?? []].map(String);
    document.body.dataset.marked = marked.join("|").replace(/\\s+/g, " ");
  }, 100);
  // PDF.js works in the background, where time does not pass faster. A request makes the page wait.
  addEventListener("load", async () => {
    for (let n = 0; n < 15; n += 1) await fetch("/wait");
  });
</script>"""
CLICKS = '<script>addEventListener("load", () => document.querySelector(%r).click());</script>'


def clicked(client: TestClient, folder: Path, selector: str, file: Reply) -> str:
    page = client.get("/documents/1").text + CLICKS % selector + REPORTS

    def answer(method: str, path: str) -> Reply:
        if path == "/wait":
            time.sleep(0.3)
            return 200, ""
        return (200, page) if path == "/documents/1" else file

    return page_after(answer, "/documents/1", folder)


@pytest.mark.parametrize("selector", ["[data-show]", ".passage"])
def test_clicked_passage_is_marked_in_the_text(
    builder: TestClient, tmp_path: Path, selector: str
) -> None:
    upload(builder, "rules.html", b"<h1>Rules</h1><p>Refunds take <b>14</b> days.</p>")
    shown = clicked(builder, tmp_path, selector, (200, builder.get(VIEW).text))
    assert 'data-marked="Rules Refunds take 14 days."' in shown


def test_clicked_passage_is_marked_in_a_pdf(
    builder: TestClient, db: Connection, tmp_path: Path
) -> None:
    content = pdf_with_text("Cover page", "Refunds take 14 days after the order.")
    upload(builder, "rules.pdf", content)
    db.execute("UPDATE chunk SET text = 'Refunds take 14\ndays after the order.'")
    shown = clicked(builder, tmp_path, "[data-show]", (200, content))
    assert 'data-page="Page 2 of 2"' in shown
    assert "Refunds take 14 days after the order." in shown.partition("data-marked=")[2]


def test_passage_that_is_not_in_the_file_is_explained(
    builder: TestClient, db: Connection, tmp_path: Path
) -> None:
    upload(builder, "rules.txt", b"Refunds take 14 days.")
    db.execute("UPDATE chunk SET text = 'Someone wrote something completely different here.'")
    shown = clicked(builder, tmp_path, "[data-show]", (200, builder.get(VIEW).text))
    assert "This passage is not in the file word for word." in shown


def test_file_that_cannot_be_opened_is_explained(builder: TestClient, tmp_path: Path) -> None:
    upload(builder, "rules.pdf", pdf_with_text("Refunds take 14 days."))
    shown = clicked(builder, tmp_path, "[data-show]", (200, b"Not a PDF"))
    assert "This file cannot be shown here. Download it to see it." in shown
