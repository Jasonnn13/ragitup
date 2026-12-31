"""Records in the app's log who signed in, who changed something and what was refused."""

import json
import logging

from fastapi import Request

logger = logging.getLogger(__name__)


def show_log() -> None:
    """Print what the app logs, with the time. Without this, only warnings appear, without it."""
    app = logging.getLogger("ragitup")
    if not app.handlers:
        printer = logging.StreamHandler()
        printer.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        app.addHandler(printer)
        app.setLevel(logging.INFO)


def record(event: str, suspicious: bool = False, **details: object) -> None:
    """Write one line. JSON keeps a line break in a detail from looking like another entry."""
    level = logging.WARNING if suspicious else logging.INFO
    logger.log(level, "%s %s", event, json.dumps(details))


def record_request(request: Request, status: int) -> None:
    """Record a request that was refused, or in which someone changed something."""
    account = getattr(request.state, "account", None)
    key = getattr(request.state, "key", None)
    refused = status in {401, 403}
    if refused or (request.method not in {"GET", "HEAD", "OPTIONS"} and (account or key)):
        record(
            "refused" if refused else "change",
            suspicious=refused,
            method=request.method,
            path=request.url.path,
            status=status,
            account=account and account["id"],
            key=key and key["id"],
        )
