import html
import json
import os
import re
import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from ragitup.config import Config
from ragitup.db import Connection
from ragitup.main import create_app
from ragitup.retrieval.index import Entry, Index
from ragitup.retrieval.keywords import important_words, keyword_score
from tests.conftest import (
    ADMIN,
    CONNECTION,
    DEFAULTS,
    Outside,
    ask,
    openrouter,
    passages,
    upload,
    wait_for_files,
)
from tests.test_assistants import chat
from tests.test_knowledge import SETTINGS

HANDBOOK = {
    "How many vacation days do I get?": "Every employee has 25 paid vacation days a year.",
    "Who approves my leave?": "Leave is approved by your team lead in the HR portal.",
    "What should I do when I am sick?": "Report sick before 9:30 by calling your team lead.",
    "When do I need a doctor's note?": "A doctor's note is needed from the third day of illness.",
    "When is salary paid?": "Salary is paid on the 25th of each month.",
    "How do I claim travel expenses?": "Claim travel expenses within 30 days, with receipts.",
    "Can I fly business class?": "Flights are booked in economy; business class needs approval.",
    "What is the hotel limit?": "Hotels may cost up to 140 euros per night.",
    "Can I work from home?": "You may work from home up to three days a week.",
    "What are the core hours?": "Core hours are from 10:00 to 15:00.",
    "How do I reset my password?": "Reset your password at id.example.com or call the IT desk.",
    "What happens if I lose my laptop?": "Report a lost laptop to security within one hour.",
    "How do I get a new monitor?": "Order monitors and other equipment through the IT shop.",
    "Is there a pension plan?": "The company adds 5% of your salary to the pension plan.",
    "How long is parental leave?": "Parental leave is 16 weeks with full pay.",
    "What is the training budget?": "Each person has a training budget of 1,500 euros a year.",
    "Where can I park?": "Parking is in the garage on Mill Street; ask reception for a card.",
    "What do I do in a fire?": "In a fire, leave by the stairs and meet at the north gate.",
    "How do I invite a visitor?": "Register visitors at reception one day before they arrive.",
    "How long is the notice period?": "The notice period is two months for both sides.",
    "What is error E-417?": "Error E-417 means the badge has expired; reception can renew it.",
    "Can I bring my dog?": "Dogs are welcome on Fridays if your team agrees.",
}


OFFICES = ("Bonn", "Oslo", "Paris", "Madrid")
TOPICS = {
    "Hotel": "Book at least a week ahead and pay with the company card. Breakfast is included."
    " The limit is {} euros per night. Ask the travel desk if every room costs more than that.",
    "Parking": "Get a card at the reception on your first day and return it on your last."
    " There are {} places behind the building. Visitors use the street in front of it.",
    "Lunch": "The canteen opens at noon and closes at two. Vegetarian meals are always there."
    " A meal costs {} cents. Guests pay the full price at the till near the door.",
    "Heating": "The rooms warm up before the first people arrive. Close the windows at night."
    " The system is set to {} units. Call the caretaker if a radiator stays cold.",
    "Alarm": "Leave the building by the stairs and wait at the meeting point outside."
    " The internal emergency number is {}. Never go back in before you are told to.",
}
# The text of a section does not say which office it is about. Only the headings do.
GUIDE = {
    (office, topic): text.format(100 + 7 * n)
    for n, (office, topic, text) in enumerate(
        (office, topic, text) for office in OFFICES for topic, text in TOPICS.items()
    )
}


def test_keyword_score_ignores_common_words_and_endings() -> None:
    words = important_words("What are the policies for a refund?")
    assert keyword_score(words, "Our refunds policy") == 1
    assert keyword_score(words, "Refunded!") == 0.5
    assert keyword_score(words, "What are the rules for a card?") == 0


@pytest.fixture
def search_client(config: Config, outside: Outside, index: Index) -> Iterator[TestClient]:
    """Uses the real OpenRouter when RAGITUP_TEST_OPENROUTER_KEY is set."""
    key = os.environ.get("RAGITUP_TEST_OPENROUTER_KEY")
    embedding = os.environ.get("RAGITUP_TEST_EMBEDDING", "nvidia/nemotron-3.5-embed-8b:free")
    connection, defaults = CONNECTION, {**DEFAULTS, "rerank": ""}
    if key:
        connection = {**CONNECTION, "api_key": key}
        defaults = {"llm": "1:openrouter/auto", "embedding": f"1:{embedding}", "rerank": ""}
    transport = None if key else httpx.MockTransport(outside)
    with TestClient(create_app(config, transport, index), follow_redirects=False) as client:
        client.post("/setup", data=ADMIN)
        assert client.post("/models/new/openrouter", data=connection).status_code == 303
        saved = client.post("/models/defaults", data=defaults)
        assert saved.status_code == 303, saved.text
        client.post("/knowledge", data={"name": "Handbook"})
        yield client


def test_right_passage_is_in_the_top_five(search_client: TestClient) -> None:
    form = {**SETTINGS, "chunk_size": "50", "delimiters": r"\n"}
    search_client.post("/knowledge/1/settings", data=form)
    # Each line fills one passage of 50 tokens (200 characters).
    text = "\n".join(answer.ljust(199) for answer in HANDBOOK.values())
    assert "Ready" in upload(search_client, "handbook.txt", text.encode())
    found = {
        question: answer in "".join(passages(ask(search_client, question, top_n="5")))
        for question, answer in HANDBOOK.items()
    }
    missed = [question for question, hit in found.items() if not hit]
    assert len(missed) <= len(HANDBOOK) * 0.2, missed


def test_splitting_by_section_finds_more_than_general(search_client: TestClient) -> None:
    text = "".join(
        f"# {office} office\n" + "".join(f"## {t}\n{GUIDE[office, t]}\n" for t in TOPICS)
        for office in OFFICES
    )
    upload(search_client, "guide.md", text.encode())
    hits = {}
    for parser in ("general", "manual"):
        form = {**SETTINGS, "parser": parser, "chunk_size": "75"}
        search_client.post("/knowledge/1/settings", data=form)
        search_client.post("/knowledge/1/process")
        wait_for_files(search_client)
        hits[parser] = 0
        for (office, topic), answer in GUIDE.items():
            question = f"What are the rules for {topic.lower()} in the {office} office?"
            [fact] = re.findall(r"[^.]*\d+[^.]*\.", answer)
            found = passages(ask(search_client, question, top_n="5"))
            hits[parser] += any(fact.strip() in passage for passage in found)
    assert hits["manual"] >= len(GUIDE) * 0.8, hits
    assert hits["manual"] >= hits["general"], hits


@pytest.fixture
def two_passages(builder: TestClient) -> TestClient:
    upload(builder, "a.txt", b"Refunds are paid within 14 days after we receive the product.")
    upload(builder, "b.txt", b"Refunds: ask Ada.")
    return builder


def test_ranking_model_changes_the_order(two_passages: TestClient) -> None:
    question = "refunds paid after we receive the product"
    assert passages(ask(two_passages, question))[0].startswith("Refunds are paid")
    form = {"rerank": "on", "keyword_weight": "0", "threshold": "0"}
    assert passages(ask(two_passages, question, **form))[0] == "Refunds: ask Ada."


def test_top_n_and_threshold_limit_the_results(two_passages: TestClient) -> None:
    assert len(passages(ask(two_passages, "refunds"))) == 2
    assert len(passages(ask(two_passages, "refunds", top_n="1"))) == 1
    assert "Nothing found" in ask(two_passages, "refunds", threshold="100")
    assert "Nothing found" in ask(two_passages, "zebra")


def test_name_of_a_file_helps_to_find_its_passages(builder: TestClient) -> None:
    builder.post("/knowledge/1/settings", data=SETTINGS)
    upload(builder, "Parking_rules.txt", b"Get a card at reception.")
    upload(builder, "Lunch.txt", b"Get a card at our canteen.")
    question = "Parking rules?"
    assert "Nothing found" in ask(builder, question, keyword_weight="0")
    builder.post("/knowledge/1/settings", data={**SETTINGS, "name_weight": "40"})
    builder.post("/knowledge/1/process")
    wait_for_files(builder)
    page = ask(builder, question, keyword_weight="0")
    assert passages(page) == ["Get a card at reception."]
    # An edited passage still belongs to its file.
    edited = {"action": "save", "text": "Ask our guard."}
    assert builder.post("/passages/3", data=edited).status_code == 303
    assert passages(ask(builder, question, keyword_weight="0")) == ["Ask our guard."]


# One detail between a lot of other text, so the passage as a whole is about something else.
DETAIL = "Badges expire after three years."
LONG = " ".join([*HANDBOOK.values()][:10] + [DETAIL] + [*HANDBOOK.values()][10:20])


@pytest.fixture
def small_passages(builder: TestClient) -> TestClient:
    upload(builder, "long.txt", LONG.encode())
    assert "Nothing found" in ask(builder, "badges expire", keyword_weight="0")
    form = {**SETTINGS, "chunk_size": "512", "part_size": "20"}
    builder.post("/knowledge/1/settings", data=form)
    builder.post("/knowledge/1/process")
    wait_for_files(builder)
    return builder


def test_small_passage_finds_the_whole_one_around_it(small_passages: TestClient) -> None:
    page = ask(small_passages, "badges expire", keyword_weight="0")
    [found] = passages(page)
    assert html.unescape(found) == LONG


def test_small_passages_follow_changes_of_the_whole_one(
    small_passages: TestClient, db: Connection, index: Index
) -> None:
    def points() -> list[str]:
        return [row["point_id"] for row in db.execute("SELECT point_id FROM chunk_part")]

    def finds(question: str) -> bool:
        return "Nothing found" not in ask(small_passages, question, keyword_weight="0")

    small_passages.post("/passages/2", data={"action": "disable"})
    assert not finds("badges expire")
    small_passages.post("/passages/2", data={"action": "enable"})
    assert finds("badges expire")
    before = points()
    changed = LONG.replace(DETAIL, "Lockers are opened by Zelda.")
    small_passages.post("/passages/2", data={"action": "save", "text": changed})
    assert finds("lockers opened zelda")
    assert not finds("badges expire")
    assert index.vectors("1:acme/embed", before) == {}
    after = points()
    assert len(index.vectors("1:acme/embed", after)) == len(after) > 5
    small_passages.post("/passages/2", data={"action": "delete"})
    assert index.vectors("1:acme/embed", after) == {}


def test_small_passages_find_at_least_as_much(search_client: TestClient) -> None:
    text = "\n".join(answer.ljust(199) for answer in HANDBOOK.values())
    upload(search_client, "handbook.txt", text.encode())
    hits = {}
    for size in ("0", "50"):
        form = {**SETTINGS, "chunk_size": "200", "part_size": size}
        search_client.post("/knowledge/1/settings", data=form)
        search_client.post("/knowledge/1/process")
        wait_for_files(search_client)
        hits[size] = sum(
            answer in "".join(passages(ask(search_client, question, top_n="1", threshold="0")))
            for question, answer in HANDBOOK.items()
        )
    assert hits["50"] >= hits["0"], hits


def test_question_made_of_common_words_still_works(two_passages: TestClient) -> None:
    assert len(passages(ask(two_passages, "what is it?", threshold="0"))) == 2


@pytest.mark.parametrize(
    "form", [{"question": " "}, {"top_n": "0"}, {"top_n": "9", "candidates": "3"}]
)
def test_bad_input_is_explained(builder: TestClient, form: dict[str, str]) -> None:
    settings = {"threshold": "20", "keyword_weight": "30", "candidates": "64", "top_n": "8"}
    response = builder.post("/knowledge/1/test", data={"question": "refunds", **settings, **form})
    assert response.status_code == 400
    assert 'role="alert"' in response.text


def test_search_stays_inside_the_chosen_knowledge_base(two_passages: TestClient) -> None:
    two_passages.post("/knowledge", data={"name": "Other"})
    form = {"threshold": "0", "keyword_weight": "30", "candidates": "64", "top_n": "8"}
    response = two_passages.post("/knowledge/2/test", data={"question": "refunds", **form})
    assert "Nothing found" in response.text


def test_questions_are_not_logged(
    two_passages: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    ask(two_passages, "refunds for a very private matter")
    assert "private" not in caplog.text


def test_index_from_before_several_connections_is_still_found(index: Index) -> None:
    index.add("acme/embed", 1, [Entry(str(uuid.uuid4()), 1, "Refunds", [1.0, 0.0])])
    assert index.find("1:acme/embed", [1], "refunds", [1.0, 0.0], 5)
    assert index.find("2:acme/embed", [1], "refunds", [1.0, 0.0], 5) == {}


def test_half_made_collection_is_finished(index: Index, qdrant: QdrantClient) -> None:
    """The app can be stopped between creating a collection and its keyword search."""
    entry = Entry("5c56c793-69f3-4fbf-87e6-c4bf54c28c26", 1, "vacation days", [1.0, 0.0])
    index.add("acme/embed", 1, [entry])
    name = index._collection("acme/embed")
    for field in ("text", "document_id"):
        qdrant.delete_payload_index(name, field, wait=True)
    index.add("acme/embed", 1, [entry])
    assert {"text", "document_id"} <= qdrant.get_collection(name).payload_schema.keys()
    assert index.find("acme/embed", [1], "vacation", [1.0, 0.0], 5)


def test_embedding_model_that_changed_is_explained(assistant: TestClient, outside: Outside) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/embeddings"):
            return openrouter(request)
        texts = json.loads(request.content)["input"]
        items = [{"index": n, "embedding": [0.1, 0.2, 0.3]} for n in range(len(texts))]
        return httpx.Response(200, json={"data": items})

    outside.reply = reply
    assert "vectors of another length" in chat(assistant, "How many vacation days?")[-1]["error"]
    # Trying again would not help, so the file fails at once.
    assert "vectors of another length" in upload(assistant, "new.txt", b"Some text here.")
