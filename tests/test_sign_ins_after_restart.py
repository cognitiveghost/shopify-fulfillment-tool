"""A sign-in in Client sites is still there after the app is closed and started.

Each run of the app is a real new process: a cookie kept only in memory looks
saved for as long as the process lives. The site is a fake one on this machine.
"""

import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# One start of the app: open the client's profile the way the window does, load
# a page or sign out, and quit the way closing the app does.
APP = """
import sys
from pathlib import Path
import shiboken6
from PySide6.QtCore import QEventLoop, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from gui import site_browser
root, key, action = sys.argv[1:]
site_browser.storage_root = lambda: Path(root)
if action == "sign-out":
    site_browser.profile_for(key)
    site_browser.forget_sign_ins(key)
else:
    page = QWebEnginePage(site_browser.profile_for(key))
    loop = QEventLoop()
    page.loadFinished.connect(lambda ok: loop.exit(0 if ok else 1))
    page.load(QUrl(action))
    if loop.exec():
        sys.exit("the page didn't load")
    shiboken6.delete(page)
site_browser.close_profiles()
"""


class _Site(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/who":
            self.server.sent.append(self.headers.get("Cookie") or "")
        self.send_response(200)
        if self.path == "/sign-in":
            # What "Remember me" off and on give, in turn.
            self.send_header("Set-Cookie", "session=1; Path=/; HttpOnly")
            self.send_header("Set-Cookie", "dated=1; Path=/; Max-Age=86400; HttpOnly")
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    server.sent = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def start(site, tmp_path):
    def _start(action: str, key: str = "CLIENT_M_0") -> None:
        if action.startswith("/"):
            action = f"http://127.0.0.1:{site.server_address[1]}{action}"
        subprocess.run(
            [sys.executable, "-c", APP, str(tmp_path), key, action],
            cwd=ROOT,
            check=True,
            timeout=60,
        )

    return _start


def _cookies(header: str) -> set[str]:
    return {part for part in header.split("; ") if part}


def test_a_sign_in_is_still_there_after_a_restart(site, start):
    start("/sign-in")
    start("/who")
    start("/who")  # and after the next restart too
    assert [_cookies(sent) for sent in site.sent] == [{"session=1", "dated=1"}] * 2


def test_another_client_is_not_signed_in(site, start):
    start("/sign-in")
    start("/who", key="CLIENT_A_0")
    assert site.sent == [""]


def test_sign_out_removes_it_for_good(site, start):
    start("/sign-in")
    start("sign-out")
    start("/who")
    assert site.sent == [""]


def test_the_log_says_what_was_stored_without_any_value(site, start, tmp_path):
    from gui import site_browser

    start("/sign-in")
    said = site_browser._stored_sign_ins(tmp_path / "CLIENT_M_0" / "1")
    assert said == "2 cookies on disk (1 session, 0 expired, 0 WordPress sign-in)"
    assert site_browser._stored_sign_ins(tmp_path / "nowhere") == "no cookie file"
