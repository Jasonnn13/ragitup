"""Tests of the email source. They use the real IMAP client with a small server."""

import re
import socket
import threading
from collections.abc import Iterator
from contextlib import suppress
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from ragitup.sources import mailbox
from tests.conftest import Outside, wait_for_files
from tests.test_parsing import pdf_with_text
from tests.test_sources import SITE_IP, add, found, resolve_to, sync, wait_for_sync

PASSWORD = "abcd efgh ijkl mnop"  # noqa: S105
FORM = {
    "account": "support@example.com",
    "token": PASSWORD,
    "address": "imap.example.com",
    "scope": "Hélp & more",
    "page_limit": "50",
    "interval_hours": "24",
    "auto_process": "on",
    "remove_deleted": "on",
}


def email(subject: str, text: str, **files: bytes) -> bytes:
    message = EmailMessage()
    message["Subject"], message["From"] = subject, "ada@example.com"
    message.set_content(text)
    for name, content in files.items():
        name = name.replace("_", ".")
        message.add_attachment(content, maintype="application", subtype="x", filename=name)
    return message.as_bytes().replace(b"\n", b"\r\n")


class Server:
    """Answers the commands that RagItUp sends."""

    def __init__(self) -> None:
        self.emails = {
            4: email("Holidays", "Everyone has 25 vacation days."),
            7: email("Refunds", "See the file.", rules_pdf=pdf_with_text("Refunds take 14 days")),
        }
        self.commands: list[str] = []
        self.sizes: dict[int, int] = {}
        self.open = True
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self.open = False
        # Linux keeps accepting one more connection after close(), and Windows refuses shutdown().
        with suppress(OSError):
            self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()

    def _accept(self) -> None:
        while self.open:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            with client, client.makefile("rwb") as stream:
                stream.write(b"* OK Ready\r\n")
                stream.flush()
                while line := stream.readline():
                    tag, _, command = line.decode().strip().partition(" ")
                    self.commands.append(command)
                    stream.write(self._answer(command) + f"{tag} {self._status(command)}".encode())
                    stream.write(b"\r\n")
                    stream.flush()
                    if command == "LOGOUT":
                        break

    def _status(self, command: str) -> str:
        if command.startswith("LOGIN") and "abcdefghijklmnop" not in command:
            return "NO Wrong password for support@example.com"
        if command.startswith("EXAMINE") and "H&AOk-lp &- more" not in command:
            return "NO No such folder"
        return "OK Done"

    def _answer(self, command: str) -> bytes:
        if command == "CAPABILITY":
            return b"* CAPABILITY IMAP4rev1\r\n"
        if command.startswith("EXAMINE"):
            return f"* {len(self.emails)} EXISTS\r\n* OK [UIDVALIDITY 9] Valid\r\n".encode()
        if start := re.fullmatch(r"UID SEARCH (\d+):\* UNDELETED", command):
            numbers = sorted(self.emails)[int(start[1]) - 1 :]
            return f"* SEARCH {' '.join(map(str, numbers))}\r\n".encode()
        if wanted := re.fullmatch(r"UID FETCH (\d+) \((.*)\)", command):
            number = int(wanted[1])
            if number not in self.emails:
                return b""
            data = self.emails[number]
            if wanted[2] == "RFC822.SIZE":
                size = self.sizes.get(number, len(data))
                return f"* 1 FETCH (UID {number} RFC822.SIZE {size})\r\n".encode()
            return b"* 1 FETCH (UID %d BODY[] {%d}\r\n%s)\r\n" % (number, len(data), data)
        return b"* BYE\r\n" if command == "LOGOUT" else b""


@pytest.fixture
def server(outside: Outside, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    server = Server()

    def connect(connection: mailbox._Connection, timeout: float | None) -> socket.socket:
        assert (connection._address, connection.host) == (SITE_IP, "imap.example.com")
        return socket.create_connection(("127.0.0.1", server.port), timeout)

    resolve_to(monkeypatch, imap_example_com=[SITE_IP])
    monkeypatch.setattr(mailbox._Connection, "_create_socket", connect)
    yield server
    server.close()


@pytest.fixture
def inbox(builder: TestClient, server: Server) -> TestClient:
    """An admin with a synced mailbox, which is the source with the ID 1."""
    add(builder, "email", FORM)
    assert "3 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


def test_changes_show_up_after_the_next_sync(inbox: TestClient, server: Server) -> None:
    everything = found(inbox, "vacation days and refunds")
    assert "25 vacation days" in everything and "Refunds take 14 days" in everything
    page = inbox.get("/knowledge/1").text
    assert "Holidays" in page and "rules.pdf" in page
    assert "support@example.com" in inbox.get("/knowledge/1/sources").text
    assert "Open the original" not in inbox.get("/documents/1").text

    assert "Nothing changed" in sync(inbox)
    server.commands.clear()
    assert "Nothing changed" in sync(inbox)
    assert not [command for command in server.commands if "FETCH" in command]
    assert server.commands[-1] == "LOGOUT"

    server.emails[8] = email("Remote work", "Two days a week at home.")
    del server.emails[7]
    assert "1 added, 2 removed" in sync(inbox)
    everything = found(inbox, "vacation days, refunds and working at home")
    assert "Two days a week" in everything and "14 days" not in everything


@pytest.mark.parametrize(
    "changed",
    [
        {"address": "imap.elsewhere.com"},
        {"scope": "Salaries"},
        {"account": "boss@example.com"},
        {"page_limit": "51"},
    ],
)
@pytest.mark.parametrize("action", ["", "test"])
def test_saved_password_is_only_used_for_the_same_emails(
    inbox: TestClient, server: Server, changed: dict[str, str], action: str
) -> None:
    # With a public knowledge base, others can change its sources too.
    server.commands.clear()
    form = FORM | {"token": "", "action": action} | changed
    response = inbox.post("/sources/1", data=form)
    assert response.status_code == 400
    assert "Enter the password again" in response.text
    assert server.commands == []


def test_emails_stay_unread_and_the_folder_unchanged(inbox: TestClient, server: Server) -> None:
    text = "\n".join(server.commands)
    assert "EXAMINE" in text and "BODY.PEEK[]" in text
    assert not re.search(r"SELECT|STORE|EXPUNGE|BODY\[|COPY|APPEND|\bDELETE", text)


def test_only_the_newest_emails_are_kept(inbox: TestClient, server: Server) -> None:
    assert inbox.post("/sources/1", data=FORM | {"page_limit": "1"}).status_code == 303
    result = wait_for_sync(inbox)
    # The attachment does not fit, because it counts too.
    assert "removed" in result and "Holidays" not in inbox.get("/knowledge/1").text
    server.emails[8] = email("Remote work", "Two days a week at home.")
    assert "1 added" in sync(inbox)
    page = inbox.get("/knowledge/1").text
    assert "Remote work" in page and "Refunds" not in page


def test_email_that_is_too_large_is_left_out(inbox: TestClient, server: Server) -> None:
    server.emails[8] = email("Large", "Text")
    server.sizes[8] = 51 * 1024 * 1024
    assert "It is larger than 50 MB." in sync(inbox)
    assert not [c for c in server.commands if c.startswith("UID FETCH 8 (BODY")]


def test_stopped_server_removes_nothing(inbox: TestClient, server: Server) -> None:
    server.close()
    assert "could not be reached" in sync(inbox)
    assert "25 vacation days" in found(inbox, "vacation days")


def test_empty_folder_removes_nothing(inbox: TestClient, server: Server) -> None:
    server.emails.clear()
    assert "There are no emails in the folder" in sync(inbox)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"token": "wrong"}, "did not accept the email address and password"),
        ({"token": ""}, "Enter the password"),
        ({"token": "pässword"}, "do not work with IMAP"),
        ({"scope": "Other"}, "There is no folder with the name Other."),
        ({"address": "https://imap.example.com"}, "Enter the name of the IMAP server"),
        ({"account": 'a" b'}, "Enter the email address"),
        ({"account": "a\r\nLOGOUT"}, "Enter the email address"),
        ({"scope": "a\r\nLOGOUT"}, "Enter the name of the folder"),
        ({"page_limit": "0"}, "from 1 to 2,000"),
    ],
)
def test_mailbox_that_does_not_work_is_not_added(
    builder: TestClient, server: Server, change: dict[str, str], message: str
) -> None:
    response = builder.post("/knowledge/1/sources/new/email", data=FORM | change)
    assert response.status_code == 400
    assert message in response.text
    assert "/sources/1" not in builder.get("/knowledge/1/sources").text


def test_mail_server_in_the_private_network_is_refused(
    builder: TestClient, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_to(monkeypatch, imap_example_com=["10.0.0.5"])
    response = builder.post("/knowledge/1/sources/new/email", data=FORM)
    assert "not on the public internet" in response.text
    assert not server.commands
