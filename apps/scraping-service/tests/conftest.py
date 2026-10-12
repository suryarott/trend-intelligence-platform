"""Shared fixtures: settings for tests, and a small local web server that behaves like the sites the service will meet."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import settings

PAGE = """<html><body><h1>Results for {q}</h1>
<div class="item"><a class="name" href="/p/1">Orthopedic dog bed</a><span class="price">$19.99</span></div>
<div class="item"><a class="name" href="/p/2">Cooling   dog   bed</a><span class="price">$24.50</span></div>
<div class="item"><a class="name" href="/p/3">   </a><span class="price"></span></div>
</body></html>"""
BOT_CHECK = "<html><body><h1>Robot Check</h1><p>Type the characters you see in this image (captcha)</p></body></html>"


class Site:
    """The local server and what it saw."""

    def __init__(self, server: ThreadingHTTPServer) -> None:
        self.server = server
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        self.hits: list[str] = []
        self.fail_first: dict[str, int] = {}  # path -> how many requests get the failure first
        self.lock = threading.Lock()

    def count(self, path: str) -> int:
        return sum(1 for h in self.hits if urlsplit(h).path == path)


@pytest.fixture
def site():
    holder: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status: int, body: str, headers: dict | None = None) -> None:
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            s: Site = holder["site"]
            parts = urlsplit(self.path)
            with s.lock:
                s.hits.append(self.path)
                n = s.count(parts.path)
            if parts.path == "/search":
                self._send(200, PAGE.format(q=parse_qs(parts.query).get("q", [""])[0]))
            elif parts.path == "/redir":
                self.send_response(302)
                self.send_header("Location", "/search?q=redirected")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif parts.path == "/missing":
                self._send(404, "<html>not found</html>")
            elif parts.path == "/bot":
                self._send(200, BOT_CHECK)
            elif parts.path == "/limited":
                self._send(429, "slow down", {"Retry-After": "0"})
            elif parts.path == "/flaky":
                self._send(503 if n <= s.fail_first.get("/flaky", 1) else 200, PAGE.format(q="flaky"))
            elif parts.path == "/empty":
                self._send(200, "<html><body><p>nothing here</p></body></html>")
            else:
                self._send(200, "<html><body>ok</body></html>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    holder["site"] = Site(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield holder["site"]
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    """Test defaults: localhost may be fetched, no pauses, a known token, a database in a temporary folder."""
    for name, value in {
        "allow_private_hosts": True, "api_token": "test-token", "domain_delay_seconds": 0.0, "max_wait_seconds": 5,
        "blocked_cooldown_seconds": 300, "proxy_fail_cooldown_seconds": 60, "proxies": "", "proxy_file": "", "require_proxy": False,
        "allowed_domains": "", "db_path": str(tmp_path / "scraping.db"), "workers": 2, "max_attempts": 3, "timeout_seconds": 10,
        "max_items_per_job": 10_000, "max_upload_bytes": 5_000_000, "max_value_chars": 300, "max_rows_per_page": 200,
    }.items():
        monkeypatch.setattr(settings, name, value)
