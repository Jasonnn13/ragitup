"""The kinds of data sources: what each one needs, and what reads it."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from pydantic import BaseModel

from ragitup.forms import FormError
from ragitup.sources.download import Downloader
from ragitup.sources.drive import Drive, folder_id, read_key
from ragitup.sources.github import GitHub, parse_address
from ragitup.sources.links import Links
from ragitup.sources.mailbox import Mailbox
from ragitup.sources.notion import Notion
from ragitup.sources.origin import MAX_PAGES, Origin
from ragitup.sources.sitemap import Sitemap
from ragitup.sources.slack import Slack
from ragitup.sources.website import website


class SourceForm(BaseModel):
    name: str = ""
    address: str = ""
    scope: str = ""
    account: str = ""
    token: str = ""
    page_limit: str = ""
    interval_hours: str = ""
    auto_process: str = ""
    remove_deleted: str = ""


@dataclass(frozen=True)
class Access:
    """What it takes to read a source."""

    address: str = ""
    scope: str = ""
    token: str = ""
    page_limit: int = MAX_PAGES
    account: str = ""


@dataclass(frozen=True)
class Kind:
    label: str
    # What it copies, for the list of kinds.
    copies: str
    # Which pages count as deleted, besides those that are: "pages …".
    gone: str
    # Checks the form and returns the parts that this kind needs, without its token.
    check: Callable[[SourceForm], Access]
    # The last argument has the host names that may be in the private network.
    open: Callable[[Access, Downloader, tuple[str, ...]], Origin]
    # Checks a new token, if this kind has one.
    check_token: Callable[[str], str] | None = None
    token_required: bool = True
    # What people call the token.
    asks_for: str = "API token"


def default_name(kind: str, access: Access) -> str:
    parts = urlsplit(access.address)
    if kind == "github":
        return parts.path.strip("/")
    if kind in {"email", "drive"}:
        return access.account or KINDS[kind].label
    return parts.hostname or KINDS[kind].label


def _sitemap(form: SourceForm) -> Access:
    address, scope = form.address.strip(), form.scope.strip()
    if website(address) is None or len(address) > 2000:
        raise FormError("Enter the full address, starting with https://.")
    if scope and website(scope) != website(address):
        raise FormError("“Only addresses that begin with” must be on the same website.")
    return Access(address, scope)


def _links(form: SourceForm) -> Access:
    found = _sitemap(form)
    return Access(found.address, found.scope, page_limit=_page_limit(form))


def _github(form: SourceForm) -> Access:
    address = form.address.strip()
    if len(address) > 2000 or parse_address(address) is None:
        raise FormError(
            "Enter the address of a repository or one of its folders, like"
            " https://github.com/name/repository."
        )
    return Access(address)


def _email(form: SourceForm) -> Access:
    host, account = form.address.strip().lower(), form.account.strip()
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
        raise FormError("Enter the name of the IMAP server, like imap.example.com.")
    if not re.fullmatch(r"[\w.@+=/~-]{1,250}", account, re.ASCII):
        raise FormError("Enter the email address or user name of the mailbox.")
    folder = form.scope.strip() or "INBOX"
    if not folder.isprintable() or len(folder) > 250:
        raise FormError("Enter the name of the folder as your email program shows it.")
    return Access(host, folder, page_limit=_page_limit(form), account=account)


def _drive(form: SourceForm) -> Access:
    address = form.address.strip()
    if folder_id(address) is None:
        raise FormError(
            "Enter the address of a folder, like https://drive.google.com/drive/folders/…"
        )
    return Access(address)


def _key_file(text: str) -> str:
    """Return the two parts of the key file that are needed."""
    try:
        read_key(text)
        details = json.loads(text)
    except ValueError as error:
        raise FormError("Enter the whole content of the JSON key file from Google.") from error
    return json.dumps({name: details[name] for name in ("client_email", "private_key")})


def _slack(form: SourceForm) -> Access:
    return Access(page_limit=_page_limit(form, "Enter how many days to read"))


def _bot_token(token: str) -> str:
    message = "Enter the “Bot User OAuth Token” of your Slack app. It begins with xoxb-."
    if not token.startswith("xoxb-"):
        raise FormError(message)
    return _token(token, message)


def _token(token: str, message: str) -> str:
    if not token.isascii() or not token.isprintable() or " " in token:
        raise FormError(message)
    return token


def _password(password: str) -> str:
    if not password.isascii() or not password.isprintable():
        raise FormError("Passwords with letters other than English ones do not work with IMAP.")
    # Google shows an app password in four groups that belong together.
    grouped = re.fullmatch(r"[a-z]{4}( [a-z]{4}){3}", password)
    return password.replace(" ", "") if grouped else password


def _page_limit(form: SourceForm, message: str = "Enter how many pages to read") -> int:
    limit = form.page_limit.strip()
    if not re.fullmatch(r"[0-9]{1,4}", limit) or not 1 <= int(limit) <= MAX_PAGES:
        raise FormError(f"{message}, from 1 to {MAX_PAGES:,}.")
    return int(limit)


KINDS = {
    "sitemap": Kind(
        "Website",
        "The public pages of a website",
        "that are no longer in the sitemap",
        _sitemap,
        lambda access, load, sites: Sitemap(load, access.address, access.scope, sites),
    ),
    "links": Kind(
        "Website",
        "The public pages of a website",
        "beyond the limit",
        _links,
        lambda access, load, sites: Links(
            load, access.address, access.scope, access.page_limit, sites
        ),
    ),
    "notion": Kind(
        "Notion",
        "The pages you share with it",
        "that the connection can no longer see",
        lambda form: Access(),
        lambda access, load, sites: Notion(load, access.token),
        check_token=lambda token: _token(token, "Enter the API token exactly as Notion shows it."),
    ),
    "github": Kind(
        "GitHub",
        "The documents of a repository or folder",
        "that are no longer in the repository or folder",
        _github,
        lambda access, load, sites: GitHub(load, access.address, access.token),
        check_token=lambda token: _token(token, "Enter the token exactly as GitHub shows it."),
        token_required=False,
    ),
    "email": Kind(
        "Email",
        "The newest emails of one folder",
        "that are not among the newest emails of this folder",
        _email,
        lambda access, load, sites: Mailbox(
            access.address, access.account, access.token, access.scope, access.page_limit, sites
        ),
        check_token=_password,
        asks_for="password",
    ),
    "drive": Kind(
        "Google Drive",
        "The files of one folder",
        "that are no longer in the folder",
        _drive,
        lambda access, load, sites: Drive(load, access.address, access.token),
        check_token=_key_file,
        asks_for="key",
    ),
    "slack": Kind(
        "Slack",
        "The messages of channels you choose",
        "of channels that the app was removed from, and of days that are too long ago",
        _slack,
        lambda access, load, sites: Slack(load, access.token, access.page_limit),
        check_token=_bot_token,
    ),
}
