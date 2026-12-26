import os
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from ragitup.retrieval.index import Entry, Index
from ragitup.retrieval.keywords import important_words, keyword_score
from tests.conftest import (
    ADMIN,
    CONNECTION,
    DEFAULTS,
    Outside,
    ask,
    passages,
    upload,
)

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


def test_keyword_score_ignores_common_words_and_endings() -> None:
    words = important_words("What are the policies for a refund?")
    assert keyword_score(words, "Our refunds policy") == 1
    assert keyword_score(words, "Refunded!") == 0.5
    assert keyword_score(words, "What are the rules for a card?") == 0


def test_right_passage_is_in_the_top_five(config: Config, outside: Outside, index: Index) -> None:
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
        client.post(
            "/knowledge/1/settings",
            data={
                "name": "Handbook",
                "parser": "general",
                "chunk_size": "50",
                "overlap": "0",
                "delimiters": r"\n",
            },
        )
        # Each line fills one passage of 50 tokens (200 characters).
        text = "\n".join(answer.ljust(199) for answer in HANDBOOK.values())
        assert "Ready" in upload(client, "handbook.txt", text.encode())
        found = {
            question: answer in "".join(passages(ask(client, question, top_n="5")))
            for question, answer in HANDBOOK.items()
        }
    missed = [question for question, hit in found.items() if not hit]
    assert len(missed) <= len(HANDBOOK) * 0.2, missed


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
