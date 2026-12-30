"""Sign in to a fake WooCommerce in the real app, close it as an update does,
start it again. Usage: python e2e.py <repo> <workdir>   (diagnostic, not a test)"""

import os
import ssl
import subprocess
import sys
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def app_run(mode: str, repo: str, work: Path, port: str, wait: str) -> None:
    sys.path.insert(0, repo)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    from gui import site_browser
    from gui.main_window_pyside import MainWindow

    site_browser.storage_root = lambda: work / "local"
    window = MainWindow()
    pm = window.profile_manager
    if pm.load_client_config("M") is None:
        pm.create_client_profile("M", "M Cosmetics")

        def add(config):
            config["shops"] = [
                {"type": "woocommerce", "name": "Woo", "address": f"https://127.0.0.1:{port}", "counts": []}
            ]

        pm.modify_client_config("M", add)
    window.show()

    def open_sites():
        sites = window.ui_manager._show_client_sites("M")
        print(mode, "opened:", sites is not None, flush=True)
        view = sites.current_view()
        view.loadFinished.connect(
            lambda ok: QTimer.singleShot(int(wait), window.close)
            if "wp-login" not in view.url().toString() or mode == "second"
            else None
        )

    QTimer.singleShot(200, open_sites)
    QTimer.singleShot(30000, window.close)
    sys.exit(app.exec())


class Site(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, headers=(), body=b""):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        cookies = self.headers.get("Cookie") or ""
        if self.path.startswith("/wp-login.php"):
            self.reply(200, [("Content-Type", "text/html")],
                       b"<form method=post action=/wp-login.php><input name=log value=a></form>"
                       b"<script>document.forms[0].submit()</script>")
        elif self.path.startswith("/wp-admin"):
            names = sorted(c.split("=")[0] for c in cookies.split("; ") if c)
            self.server.seen.append(names)
            if "wordpress_sec_x" in names:
                self.reply(200, [("Content-Type", "text/html")], b"<title>Orders</title>orders")
            else:
                self.reply(302, [("Location", "/wp-login.php")])
        else:
            self.reply(404)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        until = formatdate(time.time() + 14 * 86400, usegmt=True)
        kept = f"Expires={until}; Max-Age={14 * 86400}; Secure; HttpOnly"
        self.reply(302, [
            ("Set-Cookie", "wordpress_test_cookie=1; Path=/; Secure; HttpOnly"),
            ("Set-Cookie", f"wordpress_sec_x=a; Path=/wp-admin; {kept}"),
            ("Set-Cookie", f"wordpress_logged_in_x=a; Path=/; {kept}"),
            ("Location", "/wp-admin/admin.php?page=wc-orders"),
        ])


def main(repo: str, work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    key, cert = work / "key.pem", work / "cert.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
         "-subj", "/CN=127.0.0.1", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    lost = []
    for wait in ("0", "2000"):
        here = work / f"wait{wait}"
        (here / "server").mkdir(parents=True)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.seen = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = dict(os.environ, FULFILLMENT_SERVER_PATH=str(here / "server"))
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + " --ignore-certificate-errors"
        for mode in ("first", "second"):
            server.seen.clear()
            done = subprocess.run(
                [sys.executable, __file__, mode, repo, str(here), str(server.server_address[1]), wait],
                env=env, timeout=120, capture_output=True, text=True, errors="replace",
            )
            print(f"wait={wait} {mode}: exit {done.returncode}, cookies per request {server.seen}")
            for line in (done.stdout + done.stderr).splitlines():
                if any(w in line for w in ("opened:", "Traceback", "Error", "Release of profile", "rror:")):
                    print("    ", line[:200])
            if mode == "second" and "wordpress_sec_x" not in (server.seen[:1] or [[]])[0]:
                lost.append(wait)
        server.shutdown()
    print("RESULT:", "LOST after wait=" + ",".join(lost) if lost else "sign-in kept")


if __name__ == "__main__":
    if sys.argv[1] in ("first", "second"):
        app_run(sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4], sys.argv[5])
    else:
        main(sys.argv[1], Path(sys.argv[2]).resolve())
