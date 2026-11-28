"""NPSClient must sign POST requests in the URL query and the body."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from nps_ctl.base import NPSClient


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def _reply(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        self._reply({"time": 1_700_000_000})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = parse_qs(self.rfile.read(length).decode())
        _Handler.seen.append(
            {
                "path": urlsplit(self.path).path,
                "query": parse_qs(urlsplit(self.path).query),
                "body": body,
            }
        )
        self._reply({"status": 1, "rows": []})

    def log_message(self, *_args):
        pass


def test_post_carries_auth_in_query_and_body():
    _Handler.seen.clear()
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        nps = NPSClient(f"http://127.0.0.1:{server.server_port}", "secret")
        nps.request("/client/list", "POST", {"start": 0, "limit": 1})
    finally:
        server.shutdown()
        server.server_close()

    seen = _Handler.seen[0]
    expected = nps._generate_auth_key(1_700_000_000)
    assert seen["path"] == "/client/list"
    assert seen["query"]["auth_key"] == [expected]
    assert seen["query"]["timestamp"] == ["1700000000"]
    assert seen["body"]["auth_key"] == [expected]
    assert seen["body"]["limit"] == ["1"]
