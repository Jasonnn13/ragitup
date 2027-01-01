"""Settings that someone changes while someone else has the same page open."""

import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from tests.conftest import FORM
from tests.test_knowledge import SETTINGS

PAGES = {"/assistants/1/settings": FORM, "/knowledge/1/settings": SETTINGS}


def version(page: str) -> str:
    found = re.search(r'name="version" value="(\d+)"', page)
    assert found
    return found[1]


@pytest.mark.parametrize(("path", "form"), PAGES.items())
def test_settings_of_others_are_not_replaced_unseen(
    assistant: TestClient, path: str, form: dict[str, str]
) -> None:
    opened = version(assistant.get(path).text)
    first = form | {"description": "From the first", "version": opened}
    second = form | {"description": "From the second", "version": opened}
    assert assistant.post(path, data=first).status_code == 303

    refused = assistant.post(path, data=second)
    assert refused.status_code == 400
    assert "changed after you opened this page" in refused.text
    # What the second person typed is still there, but not saved.
    assert "From the second" in refused.text
    assert "From the first" in assistant.get(path).text

    again = second | {"version": version(refused.text)}
    assert assistant.post(path, data=again).status_code == 303
    assert "From the second" in assistant.get(path).text


@pytest.mark.parametrize(("path", "form"), PAGES.items())
def test_another_mistake_does_not_hide_the_change(
    assistant: TestClient, path: str, form: dict[str, str]
) -> None:
    opened = version(assistant.get(path).text)
    assert assistant.post(path, data=form | {"version": opened}).status_code == 303
    wrong = assistant.post(path, data=form | {"name": "", "version": opened})
    assert version(wrong.text) == opened


def test_questions_do_not_count_as_a_change(assistant: TestClient) -> None:
    opened = version(assistant.get("/assistants/1/settings").text)
    assistant.post("/assistants/1/chat", data={"question": "How many vacation days?"})
    saved = assistant.post("/assistants/1/settings", data=FORM | {"version": opened})
    assert saved.status_code == 303


@pytest.mark.parametrize(("path", "form"), PAGES.items())
def test_only_one_of_several_at_the_same_moment_is_saved(
    assistant: TestClient, path: str, form: dict[str, str]
) -> None:
    opened = form | {"version": version(assistant.get(path).text)}
    with ThreadPoolExecutor(5) as pool:
        sent = [pool.submit(assistant.post, path, data=opened) for _ in range(5)]
    assert sorted(answer.result().status_code for answer in sent) == [303, 400, 400, 400, 400]
