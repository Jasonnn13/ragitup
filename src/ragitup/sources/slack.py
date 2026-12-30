"""Reads the channels that a Slack app was invited to. Only this module talks to Slack."""

import hashlib
import json
import re
import time
from datetime import UTC, datetime
from typing import Any

from ragitup.sources.download import Downloader
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, SourceError

API = "https://slack.com/api"
MAX_BYTES = 20 * 1024 * 1024
MAX_MESSAGES = 200_000
# Very long threads are cut off after this many parts of the list below.
MAX_THREAD_PARTS = 10
MESSAGES_IN_A_PART = 500
# The others say that someone joined, changed the topic and so on. A reply that was also sent to
# the channel is already in its thread.
KINDS_OF_MESSAGES = {None, "bot_message", "file_share", "me_message"}
UNREADABLE = "Slack sent an answer that could not be read."
BAD_TOKEN = {"invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired"}


class Slack:
    """One page has the messages of one channel and day, each with its replies."""

    def __init__(self, downloader: Downloader, token: str, days: int) -> None:
        self._downloader = downloader
        self._token = token
        self._days = days
        self._people: dict[str, str] = {}
        # The channel, its name and the messages of each page.
        self._pages: dict[str, tuple[str, str, list[dict[str, Any]]]] = {}

    def test(self) -> str:
        names = [f"#{name}" for _, name in self._channels()]
        shown = ", ".join(names[:10]) + (" and others" if len(names) > 10 else "")
        return f"It works. The app is in {shown}."

    def list_pages(self) -> Listing:
        workspace = str(self._ask("auth.test").get("url", ""))
        for person in self._all("users.list", "members", {"limit": "200"}):
            profile = person.get("profile") or {}
            name = profile.get("display_name") or person.get("real_name") or person.get("name")
            self._people[str(person.get("id"))] = str(name or "Someone")
        oldest = str(int(time.time()) - self._days * 24 * 3600)
        pages: list[Page] = []
        count = 0
        for channel, name in self._channels():
            self._downloader.pause(0)
            by_day: dict[str, list[dict[str, Any]]] = {}
            options = {"channel": channel, "oldest": oldest, "limit": str(MESSAGES_IN_A_PART)}
            for message in self._all("conversations.history", "messages", options):
                if message.get("subtype") not in KINDS_OF_MESSAGES or not message.get("text"):
                    continue
                by_day.setdefault(_time(message).date().isoformat(), []).append(message)
                count += 1
                if count % MESSAGES_IN_A_PART == 0:
                    self._downloader.pause(0)
                if count > MAX_MESSAGES:
                    raise SourceError(
                        f"There are more than {MAX_MESSAGES:,} messages. Read fewer days, or"
                        " remove the app from some channels."
                    )
            for day, messages in by_day.items():
                messages.reverse()  # Slack begins with the newest.
                page_id = f"{channel}-{day}"
                self._pages[page_id] = channel, f"#{name} {day}", messages
                link = f"{workspace}archives/{channel}/p{messages[0]['ts'].replace('.', '')}"
                pages.append(Page(page_id, link, _version(messages)))
        if not pages:
            raise SourceError(f"There are no messages from the last {self._days:,} days.")
        return Listing(pages[:MAX_PAGES], len(pages) <= MAX_PAGES, others_gone=True)

    def find(self, page_id: str) -> Page | None:
        return None

    def read(self, page: Page) -> Content:
        channel, title, messages = self._pages[page.id]
        lines = []
        for message in messages:
            lines.append(self._line(message))
            if message.get("reply_count"):
                lines += [f"    {self._line(reply)}" for reply in self._replies(channel, message)]
        return Content(title, "\n".join(lines))

    def _replies(self, channel: str, message: dict[str, Any]) -> list[dict[str, Any]]:
        options = {"channel": channel, "ts": message["ts"], "limit": str(MESSAGES_IN_A_PART)}
        thread = self._all("conversations.replies", "messages", options, MAX_THREAD_PARTS)
        # The thread begins with the message itself.
        return [reply for reply in thread if reply.get("ts") != message["ts"] and reply.get("text")]

    def _line(self, message: dict[str, Any]) -> str:
        author = self._people.get(str(message.get("user"))) or message.get("username") or "Someone"
        return f"{author}: {plain_text(str(message['text']), self._people)}"

    def _channels(self) -> list[tuple[str, str]]:
        """Return the ID and name of each channel that the app is in."""
        options = {
            "types": "public_channel,private_channel",
            "exclude_archived": "true",
            "limit": "200",
        }
        found = [
            (str(channel["id"]), str(channel["name"]))
            for channel in self._all("conversations.list", "channels", options)
            if channel.get("is_member") and "id" in channel and "name" in channel
        ]
        if not found:
            raise SourceError(
                "The app is in no channel yet. In Slack, open a channel, type /invite and choose"
                " the app."
            )
        return found

    def _all(
        self, method: str, name: str, options: dict[str, str], max_parts: int = 1000
    ) -> list[dict[str, Any]]:
        """Return a list that Slack sends in parts."""
        found: list[dict[str, Any]] = []
        for _ in range(max_parts):
            answer = self._ask(method, options)
            part = answer.get(name)
            if not isinstance(part, list) or not all(isinstance(item, dict) for item in part):
                raise SourceError(UNREADABLE)
            found += part
            cursor = (answer.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
            options = options | {"cursor": str(cursor)}
        return found

    def _ask(self, method: str, options: dict[str, str] | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}"}
        reply = self._downloader.fetch(
            "POST", f"{API}/{method}", MAX_BYTES, headers=headers, data=options
        )
        if reply.status != 200:
            raise SourceError(f"Slack answered with an error (HTTP {reply.status}).")
        try:
            answer = json.loads(reply.body)
        except ValueError as error:
            raise SourceError(UNREADABLE) from error
        if not isinstance(answer, dict):
            raise SourceError(UNREADABLE)
        if answer.get("ok"):
            return answer
        problem = str(answer.get("error"))
        if problem in BAD_TOKEN:
            raise SourceError("Slack did not accept the token. Copy it again from your app.")
        if problem == "missing_scope":
            raise SourceError(
                f"The Slack app may not do this yet. Add the scope {answer.get('needed')} and"
                " install the app again."
            )
        raise SourceError(f"Slack answered with an error ({problem}).")


def plain_text(text: str, people: dict[str, str]) -> str:
    """Replace what Slack writes in angle brackets with what people see."""

    def shown(found: re.Match[str]) -> str:
        target, _, label = found[1].partition("|")
        if target.startswith("@"):
            return f"@{label or people.get(target[1:], 'someone')}"
        if target.startswith("#"):
            return f"#{label or 'channel'}"
        if target.startswith("!"):
            return label or f"@{target[1:].partition('^')[0]}"
        return label or target

    text = re.sub(r"<([^<>]+)>", shown, text)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _time(message: dict[str, Any]) -> datetime:
    try:
        return datetime.fromtimestamp(float(message["ts"]), UTC)
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
        raise SourceError(UNREADABLE) from error


def _version(messages: list[dict[str, Any]]) -> str:
    """Return something that changes if a message is new, edited or deleted, or has a new reply."""
    parts = [[m["ts"], m["text"], m.get("reply_count"), m.get("latest_reply")] for m in messages]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()
