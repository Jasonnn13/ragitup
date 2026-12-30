"""Compares quick and thorough answers to questions that need two or more files.

The answer model is a stand-in with one simple rule, so this measures the searches and not how
clever a real model is.
"""

import re

import pytest
from fastapi.testclient import TestClient

from tests.conftest import Outside, upload
from tests.test_assistants import chat
from tests.test_thorough import Model, allow, ask, requests_of, searched

MOST = 5
FILES = {
    "travel": "Business travel is approved by Mira Holm.",
    "holm": "Mira Holm works in Lisbon and reports to Jonas Beck.",
    "beck": "Jonas Beck joined in 2011 and leads Finance North.",
    "finance": "Finance North closes its books on the fifth day of each month.",
    "laptop": "New laptops come from the supplier Delta Systems.",
    "delta": "Delta Systems answers support calls until 18:00.",
    "phones": "Company phones are ordered from Orion Mobile.",
    "orion": "Orion Mobile gives a guarantee of three years.",
    "canteen": "The canteen is run by Green Fork.",
    "fork": "Green Fork accepts allergy requests one day before.",
    "building": "The Harbour House has 14 meeting rooms.",
    "tower": "The Garden Tower has 9 meeting rooms and a gym.",
    "parking": "Parking spaces are given out by Ines Prado.",
    "prado": "Ines Prado can be reached at extension 4410.",
    "payroll": "Salaries are paid through Banco Azul.",
    "azul": "Banco Azul needs two working days for a transfer.",
    "training": "Courses are booked with Lena Vogt.",
    "vogt": "Lena Vogt is away every Friday.",
    "visitors": "Visitors sign in at the front desk.",
    "fire": "In case of fire, use the stairs and meet at the car park.",
}
# Each with the files that contain the facts for a complete answer.
QUESTIONS = {
    "In which city does the person who approves business travel work?": "travel holm",
    "Who is the boss of whoever approves business travel?": "travel holm",
    "When did the boss of the person who approves business travel join?": "travel holm beck",
    "How late can I call support for new laptops?": "laptop delta",
    "How long is the guarantee for company phones?": "phones orion",
    "Until when must I tell the canteen about an allergy?": "canteen fork",
    "Which has more meeting rooms, Harbour House or Garden Tower?": "building tower",
    "What is the extension of whoever gives out parking spaces?": "parking prado",
    "How many days before payday must salaries be sent to the bank?": "payroll azul",
    "On which day can I not reach the person for courses?": "training vogt",
    "Who answers longer, the laptop supplier or the canteen?": "laptop delta canteen fork",
    "When does the team of the boss of Mira Holm close its books?": "holm beck finance",
}
NAME = re.compile(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b")


def names_not_searched(sent: str) -> str:
    """Search for each name in the question and the passages, once."""
    _, _, text = sent.partition("Question: ")
    searches, _, passages = text.partition("Passages:")
    done = searches.partition("Already searched for:")[2]
    names = dict.fromkeys(NAME.findall(searches.partition("Already")[0] + passages))
    return "\n".join(f"Search: {name}" for name in names if name not in done) or "DONE"


@pytest.fixture
def office(assistant: TestClient, outside: Outside) -> TestClient:
    outside.reply = model = Model()
    model.plan = names_not_searched
    for name, text in FILES.items():
        upload(assistant, f"{name}.txt", text.encode())
    allow(assistant, top_n="4", threshold="20", max_searches=str(MOST))
    return assistant


def test_thorough_answers_get_all_passages_more_often(office: TestClient, outside: Outside) -> None:
    def complete(needed: str) -> bool:
        """Whether the answer model got everything it needs."""
        requests = requests_of(outside, "answer")
        given = requests[-1]["messages"][0]["content"] if requests else ""
        return all(FILES[name] in given for name in needed.split())

    quick, thorough = [], []
    for question, needed in QUESTIONS.items():
        outside.requests.clear()
        chat(office, question)
        if complete(needed):
            quick.append(question)
        outside.requests.clear()
        count = len(searched(ask(office, question)))
        assert 1 <= count <= MOST
        embedded = [item for item in outside.requests if item.url.path.endswith("/embeddings")]
        assert len(embedded) == count
        if complete(needed):
            thorough.append(question)
    print(f"All passages: quick {len(quick)}, thorough {len(thorough)} of {len(QUESTIONS)}")
    print("Missed by thorough:", set(QUESTIONS) - set(thorough))
    assert set(quick) <= set(thorough)
    assert len(thorough) >= 10
    assert len(quick) <= len(thorough) - 5
