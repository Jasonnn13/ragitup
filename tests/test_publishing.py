import json
import re
import time
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from ragitup.publishing import service
from tests.conftest import LEAVE, Outside
from tests.test_assistants import rate

LOOK = {
    "color": "#ffcc00",
    "theme": "dark",
    "position": "left",
    "subtitle": "Ask about leave",
    "footer": "Check the source",
    "allowed_sites": "https://Intranet.example.com/\nhttp://localhost:3000",
    "hourly_limit": "100",
}
QUESTION = "How many vacation days?"


@pytest.fixture
def published(assistant: TestClient) -> TestClient:
    """The assistant with ID 1 is published, and the client is a visitor without sign-in."""
    assert assistant.post("/assistants/1/publish", data=LOOK).status_code == 303
    set_state(assistant, "publish")
    return assistant


def set_state(client: TestClient, action: str) -> None:
    response = client.post("/assistants/1/publish/state", data={"action": action})
    assert response.status_code == 303


def public_id(client: TestClient) -> str:
    match = re.search(r"/embed/([\w-]+)\.js", client.get("/assistants/1/publish").text)
    assert match
    return match[1]


def ask(
    client: TestClient, address: str, question: str = QUESTION, token: str = "", user: str = ""
) -> Any:
    form = {"question": question, "conversation": token, "user": user}
    response = client.post(f"/chat/{address}", data=form)
    if response.status_code != 200:
        return response.status_code
    return json.loads(response.text.splitlines()[-1])


def framed_by(response: httpx2.Response) -> str:
    return response.headers["content-security-policy"].split("frame-ancestors ")[1]


def test_assistant_is_not_published_by_default(assistant: TestClient) -> None:
    page = assistant.get("/assistants/1/publish").text
    assert "Not published" in page
    assert "/embed/" not in page


def test_page_on_this_computer_links_to_the_steps_for_a_network(published: TestClient) -> None:
    page = published.get("/assistants/1/publish", headers={"host": "localhost"}).text
    assert "only on this computer" in page
    link = re.search(r"/ragitup/blob/main/docs/guide\.md#([\w-]+)", page)
    assert link
    guide = Path("docs/guide.md").read_text(encoding="utf-8")
    assert f"\n## {link[1].replace('-', ' ')}\n" in guide.lower()


def test_visitor_without_sign_in_can_ask(published: TestClient) -> None:
    address = public_id(published)
    published.cookies.clear()
    page = published.get(f"/chat/{address}").text
    assert "HR helper" in page
    assert "Ask about leave" in page
    html = ask(published, address)["html"]
    assert LEAVE.decode() in html
    assert "/passages/" not in html  # Leads to the dashboard.


def test_unpublishing_stops_every_public_address(published: TestClient) -> None:
    address = public_id(published)
    set_state(published, "unpublish")
    for path in (f"/embed/{address}.js", f"/embed/{address}", f"/chat/{address}"):
        assert published.get(path).status_code == 404
    assert ask(published, address) == 404


def test_only_allowed_websites_may_show_the_widget(published: TestClient) -> None:
    address = public_id(published)
    allowed = "'self' https://intranet.example.com http://localhost:3000"
    assert framed_by(published.get(f"/embed/{address}")) == allowed
    assert framed_by(published.get(f"/chat/{address}")) == "'none'"
    assert framed_by(published.get("/")) == "'none'"
    published.post("/assistants/1/publish", data=LOOK | {"allowed_sites": ""})
    assert framed_by(published.get(f"/embed/{address}")) == "'self'"


def test_public_pages_contain_nothing_private(published: TestClient) -> None:
    address = public_id(published)
    published.cookies.clear()
    pages = [published.get(f"/{path}").text for path in (f"embed/{address}.js", f"chat/{address}")]
    for page in [*pages, str(ask(published, address))]:
        for secret in ("sk-or", "acme/", "Helps staff", "intranet.example.com", "NO_ANSWER"):
            assert secret not in page


def test_widget_script_knows_its_look(published: TestClient) -> None:
    address = public_id(published)
    script = published.get(f"/embed/{address}.js")
    assert script.headers["content-type"].startswith("text/javascript")
    match = re.search(r"const config = (.*);", script.text)
    assert match
    assert json.loads(match[1]) == {
        "url": f"http://testserver/embed/{address}",
        "name": "HR helper",
        "color": "#ffcc00",
        "textColor": "#000000",
        "position": "left",
    }


def test_conversation_continues_only_with_its_token(
    published: TestClient, outside: Outside
) -> None:
    address = public_id(published)
    token = ask(published, address)["conversation"]
    assert ask(published, address, token=token)["conversation"] == token
    assert ask(published, address, token="1") == 404
    # The dashboard shows it, but does not add to it.
    assert "cannot be continued" in published.get(f"/assistants/1?conversation={token}").text
    form = {"question": QUESTION, "conversation": token}
    assert published.post("/assistants/1/chat", data=form).status_code == 404
    assert "Web page" in published.get("/assistants/1/questions").text


def test_user_id_of_the_website_is_shown_with_the_questions(published: TestClient) -> None:
    address = public_id(published)
    first = ask(published, address, user=" <b>user-001</b> ")
    ask(published, address, "And managers?", token=first["conversation"], user="someone else")
    ask(published, address, "Long?", user="x" * 300)
    page = published.get("/assistants/1/questions").text
    assert page.count("user “&lt;b&gt;user-001&lt;/b&gt;”") == 2
    assert "someone else" not in page
    assert f"user “{'x' * 255}”" in page


def test_visitor_can_rate_only_in_their_conversation(published: TestClient) -> None:
    address = public_id(published)
    cookies = dict(published.cookies)
    published.cookies.clear()
    last = ask(published, address)
    assert rate(published, f"/chat/{address}", last, "-1") == 204
    assert rate(published, f"/chat/{address}", last, "1", conversation="guess") == 404
    assert rate(published, "/assistants/1/chat", last, "1") == 303  # To the sign-in page.
    published.cookies.update(cookies)
    page = published.get(f"/assistants/1?conversation={last['conversation']}").text
    assert "Rated as a bad answer" in page
    set_state(published, "unpublish")
    assert rate(published, f"/chat/{address}", last, "1") == 404


def test_question_limit(published: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    published.post("/assistants/1/publish", data=LOOK | {"hourly_limit": "2"})
    address = public_id(published)
    assert "html" in ask(published, address)
    assert "html" in ask(published, address)
    assert "Too many questions" in ask(published, address)["error"]
    # The dashboard is not limited.
    assert published.post("/assistants/1/chat", data={"question": QUESTION}).status_code == 200
    later = time.monotonic() + 3601
    monkeypatch.setattr(time, "monotonic", lambda: later)
    assert "html" in ask(published, address)


def test_visitors_do_not_see_technical_reasons(published: TestClient, outside: Outside) -> None:
    outside.reply = lambda request: httpx.Response(402)
    error = ask(published, public_id(published))["error"]
    assert error == "The assistant is not available right now. Try again later."


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"allowed_sites": "intranet.example.com"}, "must look like this"),
        ({"allowed_sites": "https://a.example; script-src *"}, "must look like this"),
        ({"allowed_sites": "https://a.example/page"}, "must look like this"),
        ({"hourly_limit": "0"}, "Questions per hour"),
        ({"color": "red;}"}, "Choose a color"),
        ({"theme": "blue"}, "Choose a theme"),
        ({"footer": "x" * 201}, "Footer can have"),
        ({"title": "x" * 101}, "Title can have"),
        ({"footer_link": "javascript:alert(1)"}, "link of the footer must"),
        ({"footer_link": "https://a.example/ onclick"}, "link of the footer must"),
        ({"own_colors": "on", "background": "url(x)"}, "Choose a color"),
    ],
)
def test_bad_look_is_explained(assistant: TestClient, change: dict[str, str], message: str) -> None:
    response = assistant.post("/assistants/1/publish", data=LOOK | change)
    assert response.status_code == 400
    assert message in response.text


def test_page_returns_to_the_place_that_was_changed(assistant: TestClient) -> None:
    def opened(page: str) -> list[str]:
        return re.findall(r'<details class="place" id="(\w+)" name="place" open>', page)

    url = "/assistants/1/publish"
    assert opened(assistant.get(url).text) == []
    saved = assistant.post(url, data=LOOK)
    assert opened(assistant.get(saved.headers["location"]).text) == ["web"]
    assert opened(assistant.post(url, data=LOOK | {"color": "red"}).text) == ["web"]
    bad_token = {"action": "connect", "token": "no"}
    assert opened(assistant.post(f"{url}/bots/discord", data=bad_token).text) == ["discord"]


def test_preview_works_before_publishing(assistant: TestClient) -> None:
    query = "color=%23112233&theme=light&position=left&subtitle=Hi&footer="
    for path in ("preview", "preview.js", "preview-chat"):
        assert assistant.get(f"/assistants/1/{path}?{query}").status_code == 200
    page = assistant.get(f"/assistants/1/preview-chat?{query}")
    assert 'data-color="#112233"' in page.text
    assert framed_by(page) == "'self'"
    assert assistant.get("/assistants/1/preview?color=red").status_code == 400


def test_chat_window_looks_as_before_until_it_is_changed(published: TestClient) -> None:
    page = published.get(f"/chat/{public_id(published)}").text
    assert "<h1>HR helper</h1>" in page
    assert 'class="face"' in page
    assert "Check the source</p>" in page
    assert "data-background" not in page
    assert "data-whole" not in page


def test_chat_window_can_be_changed(published: TestClient) -> None:
    look = LOOK | {
        "title": "Leave <HR>",
        "footer_link": "https://example.com/help?a=1&b=2",
        "hide_picture": "on",
        "whole_answers": "on",
        "own_colors": "on",
        "background": "#102030",
        "text_color": "#eeeeee",
        "header_color": "#ffff00",
        "footer_color": "#000000",
    }
    assert published.post("/assistants/1/publish", data=look).status_code == 303
    page = published.get(f"/chat/{public_id(published)}").text
    assert "<h1>Leave &lt;HR&gt;</h1>" in page
    assert 'placeholder="Ask Leave &lt;HR&gt;"' in page
    assert '"name": "Leave <HR>"' in published.get(f"/embed/{public_id(published)}.js").text
    assert 'class="face"' not in page
    assert 'href="https://example.com/help?a=1&amp;b=2" target="_blank" rel="noreferrer"' in page
    assert "data-whole" in page
    for part in (
        'data-theme="dark"',  # Fits the background, whatever theme is chosen.
        'data-background="#102030" data-ink="#eeeeee"',
        'data-header="#ffff00" data-on-header="#000000"',
        'data-footer="#000000" data-on-footer="#ffffff"',
    ):
        assert part in page
    # The dashboard itself does not change.
    assert "data-background" not in published.get("/assistants/1").text


@pytest.mark.parametrize(
    ("own", "text", "warned"),
    [("on", "#888888", True), ("on", "#333333", False), ("", "#888888", False)],
)
def test_hard_to_read_colors_are_pointed_out(
    published: TestClient, own: str, text: str, warned: bool
) -> None:
    colors = {"own_colors": own, "background": "#aaaaaa", "text_color": text}
    published.post("/assistants/1/publish", data=LOOK | colors)
    page = published.get("/assistants/1/publish").text
    assert ("hard to read" in page) == warned


def test_address_of_a_deleted_assistant_stops_working(published: TestClient) -> None:
    address = public_id(published)
    published.post("/assistants/1/delete")
    assert published.get(f"/chat/{address}").status_code == 404


@pytest.mark.parametrize(
    ("background", "text"), [("#000000", "#ffffff"), ("#ffff00", "#000000"), ("#ad4f2d", "#ffffff")]
)
def test_button_text_is_readable(background: str, text: str) -> None:
    assert service.text_color(background) == text


def test_contrast_is_measured_like_wcag() -> None:
    assert service.contrast("#000000", "#ffffff") == pytest.approx(21)
    assert service.contrast("#ffffff", "#ffffff") == 1
    assert service.contrast("#767676", "#ffffff") == pytest.approx(4.54, abs=0.01)
