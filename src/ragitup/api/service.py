"""Creates and checks keys, and translates between answers and the format of OpenAI."""

import hashlib
import json
import secrets
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel, Field

from ragitup.api import store
from ragitup.assistants import store as conversations
from ragitup.assistants.prompts import Turn
from ragitup.assistants.service import MAX_QUESTION
from ragitup.db import Connection, Row
from ragitup.forms import FormError, valid_name

# Makes a key easy to recognize, also for tools that look for leaked ones.
PREFIX = "ragitup_"
# Longer earlier answers are cut, because they are sent to the model again.
MAX_ANSWER = 20_000


class Part(BaseModel):
    type: str = ""
    text: str = ""


class Message(BaseModel):
    role: str
    content: str | list[Part] | None = None


class ChatRequest(BaseModel):
    """What programs send to OpenAI, and two choices of our own. Everything else is ignored."""

    messages: list[Message] = Field(min_length=1)
    stream: bool | None = False
    thorough: bool | None = False
    web: bool | None = False


def create_key(
    db: Connection, account: Row, column: str, item_id: int, name: str, last_day: str
) -> str:
    """Save a new key and return it. Only its hash is kept."""
    expires_at = _end_of(last_day)
    token = PREFIX + secrets.token_urlsafe(32)
    store.add_key(
        db, account["id"], column, item_id, valid_name(name), _hash(token), token[-4:], expires_at
    )
    return token


def check_key(db: Connection, token: str) -> Row | None:
    now = int(time.time())
    key = store.find_key(db, _hash(token), now)
    if key is not None:
        store.save_use(db, key["id"], now)
    return key


def _end_of(day: str) -> int | None:
    """Return the moment after the last day, in UTC."""
    if not day.strip():
        return None
    try:
        midnight = datetime.combine(date.fromisoformat(day.strip()), datetime.min.time(), UTC)
        end = int((midnight + timedelta(days=1)).timestamp())
    except (ValueError, OverflowError) as error:
        raise FormError("Enter the last day like this: 2030-12-31.") from error
    if end <= time.time():
        raise FormError("The last day has already passed.")
    return end


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_choices(assistant: Row, body: ChatRequest) -> None:
    if body.thorough and not assistant["allow_thorough"]:
        raise FormError("This assistant gives only quick answers. Its settings can change that.")
    if body.web and not assistant["searches_web"]:
        raise FormError("This assistant does not search the web. Its settings can change that.")


def read_messages(messages: list[Message]) -> tuple[str, list[Turn]]:
    """Return the question, and the earlier questions with their answers."""
    if messages[-1].role != "user":
        raise FormError("The last message must have the role 'user'.")
    history: list[Turn] = []
    asked = ""
    for message in messages[:-1]:
        # Instructions are part of the assistant's settings, so “system” messages are left out.
        if message.role == "user":
            asked = _text(message)[:MAX_QUESTION]
        elif message.role == "assistant" and asked:
            history.append((asked, _text(message)[:MAX_ANSWER]))
            asked = ""
    return _text(messages[-1]), history


def _text(message: Message) -> str:
    if message.content is None or isinstance(message.content, str):
        return message.content or ""
    if any(part.type != "text" for part in message.content):
        raise FormError("Only text can be sent.")
    return "\n".join(part.text for part in message.content)


def completion(db: Connection, model: str, message: Row) -> dict[str, object]:
    """Return a finished answer as OpenAI would send it, with the sources added."""
    choice = {
        "index": 0,
        "message": {"role": "assistant", "content": message["answer"]},
        "logprobs": None,
        "finish_reason": "stop",
    }
    return _head(f"chatcmpl-{message['id']}", "chat.completion", model) | {
        "choices": [choice],
        "sources": _sources(db, message),
    }


def completion_events(db: Connection, model: str, answer: Iterator[str | Row]) -> Iterator[str]:
    """Yield the answer in pieces as OpenAI would send them. The last one has the sources."""
    head = _head(f"chatcmpl-{secrets.token_hex(12)}", "chat.completion.chunk", model)
    written = False
    for item in answer:
        # The reply for when nothing was found comes in one piece, without any text before.
        text = item if isinstance(item, str) else "" if written else item["answer"]
        if text or not written:
            role = {} if written else {"role": "assistant"}
            yield data(head | {"choices": [_choice(role | {"content": text})]})
            written = True
        if not isinstance(item, str):
            last = {"choices": [_choice({}, "stop")], "sources": _sources(db, item)}
            yield data(head | last)
    yield "data: [DONE]\n\n"


def _choice(delta: dict[str, str], finish_reason: str | None = None) -> dict[str, object]:
    return {"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish_reason}


def data(value: object) -> str:
    return f"data: {json.dumps(value)}\n\n"


def _head(number: str, kind: str, model: str) -> dict[str, object]:
    return {"id": number, "object": kind, "created": int(time.time()), "model": model}


def _sources(db: Connection, message: Row) -> list[dict[str, object]]:
    return [
        {
            "number": source["number"],
            "document": source["document_name"],
            "text": source["text"],
            "url": source["url"],
        }
        for source in conversations.list_citations(db, message["id"])
    ]
