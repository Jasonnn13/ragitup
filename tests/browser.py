"""Opens a page in a real browser without a window, to test the scripts of the app."""

import os
import shutil
import subprocess
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from ragitup.web import PACKAGE

# The status with the text, or with the address that a redirect leads to.
Reply = tuple[int, str | bytes]
LOST: Reply = (0, "")  # The connection ends without an answer.
# Receives the method and the address.
Answer = Callable[[str, str], Reply]

_NAMES = ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome")
_WINDOWS = Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe"


def _browser() -> str:
    found = next(filter(None, map(shutil.which, _NAMES)), None)
    if found is None and _WINDOWS.is_file():
        found = str(_WINDOWS)
    if found is None:
        if "CI" in os.environ:
            pytest.fail("The tests of the scripts need Chrome, Chromium or Edge.")
        pytest.skip("Chrome, Chromium or Edge is not installed.")
    return found


def page_after(answer: Answer, path: str, folder: Path, seconds: int = 30) -> str:
    """Open a page and return its content after this time, which passes much faster than real time.

    Scripts and styles of the app are served as they are. Answer gets all other requests.
    """

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            file = PACKAGE / self.path.partition("?")[0].lstrip("/")
            if self.path.startswith("/static/") and file.is_file():
                kind = "text/javascript" if file.suffix in {".js", ".mjs"} else "text/css"
                self._send(200, file.read_bytes(), kind)
            else:
                self._answer()

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("content-length", 0)))
            self._answer()

        def _answer(self) -> None:
            status, text = answer(self.command, self.path)
            if status == 0:
                self.close_connection = True
            elif status == 303:
                self.send_response(303)
                self.send_header("location", str(text))
                self.end_headers()
            else:
                content = text if isinstance(text, bytes) else text.encode()
                self._send(status, content, "text/html; charset=utf-8")

        def _send(self, status: int, content: bytes, kind: str) -> None:
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        done = subprocess.run(  # noqa: S603
            [
                _browser(),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--disable-extensions",
                f"--user-data-dir={folder / 'browser'}",
                f"--virtual-time-budget={seconds * 1000}",
                "--dump-dom",
                f"http://127.0.0.1:{server.server_port}{path}",
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
    finally:
        server.shutdown()
        server.server_close()
    return done.stdout.decode()
