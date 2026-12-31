import html
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from tests.conftest import join, wait_for_files
from tests.test_file_list import names

DEPARTMENT = {"name": "Department", "kind": "choice", "options": "HR\nFinance\n\nhr"}


def add(client: TestClient, base: int = 1, **form: str) -> None:
    response = client.post(f"/knowledge/{base}/labels", data=form)
    assert response.status_code == 303, response.text


@pytest.fixture
def labelled(builder: TestClient) -> TestClient:
    """Three files, and the labels Department (1), Valid until (2), Budget (3) and Author (4)."""
    for name in ("a.txt", "b.txt", "c.txt"):
        builder.post("/knowledge/1/files", files={"files": (name, b"Some text.")})
    wait_for_files(builder)
    add(builder, 1, **DEPARTMENT)
    add(builder, name="Valid until", kind="date")
    add(builder, name="Budget", kind="number")
    add(builder, name="Author", kind="text")
    return builder


def give(client: TestClient, document: int, **values: str) -> Any:
    data = {f"label-{name[1:]}": value for name, value in values.items()}
    return client.post(f"/documents/{document}/labels", data=data)


def tags(client: TestClient, url: str = "/knowledge/1") -> list[str]:
    return re.findall(r"<span>(.*?: .*?)</span>", html.unescape(client.get(url).text))


def test_choices_are_listed_once(labelled: TestClient) -> None:
    assert "One of a list: HR, Finance<" in labelled.get("/knowledge/1/labels").text


@pytest.mark.parametrize(
    ("form", "problem"),
    [
        ({"name": " "}, "Enter a name"),
        ({"name": "DEPARTMENT"}, "already a label"),
        ({"name": "A=B"}, "cannot contain"),
        ({"kind": "file"}, "Choose what"),
        ({"options": " \n"}, "Enter 1 to 100 choices"),
        ({"options": "\n".join(map(str, range(101)))}, "Enter 1 to 100 choices"),
        ({"options": "x" * 201}, "A choice can have"),
        ({"description": "x" * 501}, "Description can have"),
    ],
)
def test_bad_labels_are_refused(labelled: TestClient, form: dict[str, str], problem: str) -> None:
    data = {**DEPARTMENT, "name": "Other", **form}
    response = labelled.post("/knowledge/1/labels", data=data)
    assert response.status_code == 400
    assert problem in response.text


def test_label_that_someone_else_adds_at_the_same_time_is_refused(
    labelled: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # It was not there yet when the names were compared.
    monkeypatch.setattr("ragitup.knowledge.labels.is_taken", lambda *_: False)
    response = labelled.post("/knowledge/1/labels", data=DEPARTMENT)
    assert response.status_code == 400
    assert "There is already a label with this name." in response.text


def test_number_of_labels_is_limited(labelled: TestClient) -> None:
    for number in range(16):
        add(labelled, name=f"Label {number}", kind="text")
    response = labelled.post("/knowledge/1/labels", data={"name": "One more", "kind": "text"})
    assert response.status_code == 400
    assert "at most 20 labels" in response.text


def test_file_gets_labels(labelled: TestClient) -> None:
    give(labelled, 1, _1="hr", _2="2027-01-31", _3="-007.50", _4="  Ada   L. ")
    values = ["Author: Ada L.", "Budget: -7.5", "Department: HR", "Valid until: 2027-01-31"]
    assert tags(labelled) == values
    give(labelled, 1, _1="", _3="0.0")
    assert tags(labelled) == ["Author: Ada L.", "Budget: 0", "Valid until: 2027-01-31"]


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        ({"_1": "IT"}, "choose one of the list"),
        ({"_2": "2027-02-30"}, "enter a date"),
        ({"_2": "20270131"}, "enter a date"),
        ({"_3": "1,5"}, "enter a number"),
        ({"_3": "nan"}, "enter a number"),
        ({"_4": "x" * 201}, "at most 200"),
    ],
)
def test_bad_values_are_refused(labelled: TestClient, values: dict[str, str], problem: str) -> None:
    response = give(labelled, 1, **{"_4": "Ada", **values})
    assert response.status_code == 400
    assert problem in response.text
    assert tags(labelled) == []


def test_several_files_get_labels_and_keep_the_others(labelled: TestClient) -> None:
    give(labelled, 1, _4="Ada")
    data = {"action": "label", "file": ["1", "2"], "label-1": "Finance", "label-4": ""}
    assert labelled.post("/knowledge/1/chosen", data=data).status_code == 303
    assert tags(labelled) == ["Department: Finance", "Author: Ada", "Department: Finance"]
    data["label-1"] = ""
    response = labelled.post("/knowledge/1/chosen", data=data)
    assert response.status_code == 400
    assert "Fill in at least one label" in response.text


def test_files_are_found_by_label(labelled: TestClient) -> None:
    give(labelled, 1, _1="HR", _4="x=y")
    give(labelled, 2, _1="Finance")
    labelled.post("/knowledge", data={"name": "Travel"})
    add(labelled, 2, name="department", kind="text")
    labelled.post("/knowledge/2/files", files={"files": ("d.txt", b"Text")})
    wait_for_files(labelled, 2)
    give(labelled, 4, _5="HR")
    assert names(labelled, "/knowledge/1?label=Department%3DHR") == ["a.txt"]
    assert names(labelled, "/files?label=Department%3DHR") == ["d.txt", "a.txt"]
    assert names(labelled, "/files?label=Department%3D") == ["c.txt"]
    assert names(labelled, "/knowledge/1?label=Author%3Dx%3Dy") == ["a.txt"]
    assert names(labelled, "/knowledge/1?label=Unknown%3D") == []
    assert names(labelled, "/knowledge/1?label=broken&q=a") == ["a.txt"]
    page = labelled.get("/knowledge/1?label=Department%3DHR").text
    assert '<option value="Department=HR" selected>' in page
    assert '<option value="Department=Finance" >' in page
    assert "Without Author" in page


def test_label_is_changed(labelled: TestClient) -> None:
    give(labelled, 1, _1="HR")
    change = {"name": "Team", "options": "HR\nIT", "kind": "text"}
    assert labelled.post("/labels/1", data=change).status_code == 303
    assert tags(labelled) == ["Team: HR"]
    assert "One of a list: HR, IT<" in labelled.get("/knowledge/1/labels").text
    response = labelled.post("/labels/1", data={**change, "options": "IT"})
    assert response.status_code == 400
    assert "1 file still has the value “HR”" in response.text


def test_deleted_label_leaves_its_files(labelled: TestClient) -> None:
    give(labelled, 1, _1="HR", _4="Ada")
    assert labelled.post("/labels/1/delete").status_code == 303
    assert tags(labelled) == ["Author: Ada"]
    assert len(names(labelled, "/knowledge/1")) == 3


def test_labels_of_private_knowledge_stay_private(labelled: TestClient) -> None:
    labelled.post("/knowledge", data={"name": "Secret", "sharing": "private"})
    add(labelled, 2, name="Codename", kind="text")
    other = join(labelled, "ben")
    assert "Codename" not in other.get("/files").text
    assert other.get("/knowledge/2/labels").status_code == 404
    assert other.post("/knowledge/2/labels", data=DEPARTMENT).status_code == 404
    assert other.post("/labels/5", data={"name": "Mine"}).status_code == 404
    assert other.post("/labels/5/delete").status_code == 404


def test_labels_of_another_knowledge_base_are_ignored(labelled: TestClient, db: Connection) -> None:
    labelled.post("/knowledge", data={"name": "Travel"})
    add(labelled, 2, name="Country", kind="text")
    give(labelled, 1, _5="Spain")
    assert db.execute("SELECT * FROM document_label").fetchall() == []
