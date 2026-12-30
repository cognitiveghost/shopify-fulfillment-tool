"""Driver: build nothing here; run the frozen probe from two install places."""
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from e2e import Site

built, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
work.mkdir(parents=True)
key, cert = work / "key.pem", work / "cert.pem"
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                "-subj", "/CN=127.0.0.1", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, key)
local = Path(os.environ["LOCALAPPDATA"])
data = local / "ShopifyFulfillmentTool"
for name, app_dir in (("own folder", work / "install" / "FulfilmentTool"), ("inside the data folder", data)):
    shutil.rmtree(data, ignore_errors=True)
    here = work / name.replace(" ", "_")
    (here / "server").mkdir(parents=True)
    shutil.copytree(built, app_dir, dirs_exist_ok=True)
    (app_dir / "gtk-dlls").mkdir(exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(os.environ, PROBE_DIR=str(here), PROBE_PORT=str(server.server_address[1]),
               FULFILLMENT_SERVER_PATH=str(here / "server"),
               QTWEBENGINE_CHROMIUM_FLAGS="--ignore-certificate-errors")
    try:
        with open(here / "out.txt", "w") as out:
            code = subprocess.run([str(app_dir / "FulfilmentTool.exe")], env=env, timeout=120, stdout=out, stderr=out).returncode
        print("first start exit", code)
        print((here / "out.txt").read_text(errors="replace")[-3000:])
    except subprocess.TimeoutExpired:
        print("first start hung")
        print((here / "out.txt").read_text(errors="replace")[-3000:])
        log = here / "log.txt"
        print(log.read_text(encoding="utf-8") if log.exists() else "no log")
        subprocess.run(["taskkill", "/F", "/T", "/IM", "FulfilmentTool.exe"])
        continue
    first = list(server.seen)
    server.seen.clear()
    end = time.time() + 150
    while not (here / "done").exists() and time.time() < end:
        time.sleep(2)
    time.sleep(5)
    print(f"--- app in {name}: first {first}")
    print(f"--- after the update restart: {server.seen}")
    print((here / "log.txt").read_text(encoding="utf-8"))
    print("data folder:", sorted(p.name for p in data.iterdir()) if data.exists() else None)
    print("beside app:", sorted(p.name for p in app_dir.parent.iterdir() if app_dir.name in p.name))
    server.shutdown()
