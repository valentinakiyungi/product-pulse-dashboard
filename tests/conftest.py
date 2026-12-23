import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class Handler(BaseHTTPRequestHandler):
    received: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/ok":
            return self._send(200, "<h1>Welcome to Polemix</h1>")
        if path == "/slow":
            time.sleep(0.4)
            return self._send(200, "slow but fine")
        if path == "/error":
            return self._send(503, "Service Unavailable")
        if path == "/missing":
            return self._send(404, "nope")
        if path == "/redirect":
            self.send_response(301)
            self.send_header("Location", "/ok")
            self.end_headers()
            return
        if path == "/flip":
            Handler.flips = getattr(Handler, "flips", 0) + 1
            return self._send(200 if Handler.flips % 2 else 500, "flip")
        # Fake provider APIs
        if path == "/v6/deployments":
            return self._send(200, json.dumps({"deployments": [{"state": "ERROR", "url": "x.vercel.app", "created": 1766400000000}]}), "application/json")
        if path.startswith("/api/v1/sites/"):
            return self._send(200, json.dumps([{"state": "ready", "deploy_ssl_url": "https://n.netlify.app", "created_at": "2026-12-22T10:00:00Z"}]), "application/json")
        if path.endswith("/actions/runs"):
            return self._send(200, json.dumps({"workflow_runs": [{"name": "Pages", "status": "completed", "conclusion": "failure", "html_url": "https://github.com/x/y/actions/runs/1", "created_at": "2026-12-22T10:00:00Z"}]}), "application/json")
        return self._send(404, "unknown")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        Handler.received.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
        self._send(200, "ok", "text/plain")


@pytest.fixture(scope="session")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def received():
    Handler.received.clear()
    return Handler.received
