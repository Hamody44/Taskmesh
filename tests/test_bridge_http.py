"""Keep-alive HTTP layer of the bridge: connection reuse, reconnect, and
retry safety (idempotent methods retried once; POST never resent after the
request may have reached the server)."""
from __future__ import annotations

import http.server
import json
import threading

import pytest
import urllib.error

from sandbox_bridge import HttpClient


class CountingServer(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.server.connections += 1

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests += 1
        if self.server.mode == "drop":
            self.server.mode = "ok"
            self.close_connection = True
            self.wfile.close()
            return
        if self.server.mode == "error500":
            self._json({"error": "boom"}, 500)
            return
        self._json({"ok": True})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        self.server.posts += 1
        if self.server.mode == "drop-post":
            self.close_connection = True
            self.wfile.close()
            return
        self._json({"ok": True})

    def log_message(self, *args):
        pass


@pytest.fixture()
def server():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CountingServer)
    httpd.connections = 0
    httpd.requests = 0
    httpd.posts = 0
    httpd.mode = "ok"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture()
def client(server):
    http_client = HttpClient(f"http://127.0.0.1:{server.server_port}", "test")
    yield http_client
    http_client._drop()


def test_connections_are_reused(server, client):
    for _ in range(3):
        status, data = client.request("GET", "/x")
        assert status == 200
    assert server.connections == 1
    assert server.requests == 3


def test_get_retries_once_on_transfer_failure(server, client):
    server.mode = "drop"
    status, data = client.request("GET", "/x")
    assert status == 200 and json.loads(data)["ok"] is True
    assert server.connections >= 2
    assert server.requests == 2


def test_post_is_not_retried_after_transfer_failure(server, client):
    server.mode = "drop-post"
    with pytest.raises((ConnectionResetError, OSError, http.client.HTTPException)):
        client.request("POST", "/x", body=b"{}")
    assert server.posts == 1


def test_http_error_status_raises_httperror(server, client):
    server.mode = "error500"
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        client.request("GET", "/x")
    assert excinfo.value.code == 500
