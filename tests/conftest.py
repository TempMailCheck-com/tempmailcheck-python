"""A local mock of the TempMailCheck API, built on http.server.

The default routes answer like the real API for a few fixed addresses.
Tests that need a specific status (401, 429, 500, a slow answer...) queue it
with ``api.enqueue(...)``; queued answers are served first, in order.
"""

import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import parse_qs, urlsplit

import pytest

from tempmailcheck import API_KEY_ENV, TempMailCheck

VALID_KEY = "test-key"
COMPLETED_JOB = "bulk_" + "a" * 32
PROCESSING_JOB = "bulk_" + "b" * 32

Body = Union[Dict[str, Any], str, bytes]


def verdict_body(email: str) -> Tuple[int, Dict[str, Any]]:
    domain = email.rsplit("@", 1)[1]
    base = {"email": email, "domain": domain, "valid_syntax": True, "free_provider": False,
            "privacy_relay": False, "relay_service": None, "has_mx": True, "credits_remaining": 950, "ms": 14}
    if domain == "mailinator.com":
        base.update(is_legit=False, verdict="disposable", disposable=True, flags=["disposable_domain"], score=0.2,
                    reason="mailinator.com is a disposable (temporary) email provider.")
    elif domain == "privaterelay.appleid.com":
        base.update(is_legit=True, verdict="risky", disposable=False, privacy_relay=True,
                    relay_service="Apple Hide My Email", flags=["privacy_relay"], score=0.7,
                    reason="Forwarding alias from Apple Hide My Email.")
    elif domain == "nomx.example":
        base.update(is_legit=False, verdict="undeliverable", disposable=False, has_mx=False,
                    flags=["no_mx_records"], score=0.1, reason="nomx.example has no mail server.")
    else:
        base.update(is_legit=True, verdict="legit", disposable=False, free_provider=domain == "gmail.com",
                    flags=["free_provider"] if domain == "gmail.com" else [], score=0.9,
                    reason=domain + " accepts email and is not a disposable provider.",
                    brand_new_field={"added": "later"})
    # The real API puts these four first; order doesn't matter to the client.
    return 200, base


def route(method: str, path: str, query: Dict[str, str], body: bytes) -> Tuple[int, Body]:
    if path == "/v1/check" and method == "GET":
        email = query.get("email", "").strip()
        if not email:
            return 400, {"status": 400, "error": "Missing required parameter: email"}
        if len(email) > 254:
            return 422, {"status": 422, "error": "Email address too long."}
        if email.count("@") != 1 or not email.split("@")[0] or "." not in email.split("@")[1]:
            return 422, {"status": 422, "error": "Invalid email format.", "email": email.lower(),
                         "valid_syntax": False, "is_legit": False, "verdict": "invalid",
                         "reason": "Not a valid email address format.", "flags": ["invalid_syntax"]}
        return verdict_body(email.lower())

    if path == "/v1/domain" and method == "GET":
        domain = query.get("domain", "").strip().lower()
        if not domain:
            return 400, {"status": 400, "error": "Missing required parameter: domain"}
        if not re.match(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}$", domain):
            return 422, {"status": 422, "error": "Invalid domain format."}
        _, data = verdict_body("x@" + domain)
        for key in ("email", "valid_syntax", "score", "brand_new_field"):
            data.pop(key, None)
        data["reason"] = data["reason"].replace("Forwarding alias", "Forwarding domain")
        return 200, data

    if path == "/v1/bulk" and method == "POST":
        try:
            payload = json.loads(body.decode("utf-8"))
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("emails"), list) or not payload["emails"]:
            return 400, {"status": 400, "error": 'Invalid request body. Provide {"emails": ["email1@example.com", ...]}'}
        total = len(payload["emails"])
        return 200, {"job_id": COMPLETED_JOB, "total": total, "job_status": "pending",
                     "estimated_seconds": 1, "poll_url": "/api/v1/bulk/" + COMPLETED_JOB}

    if path.startswith("/v1/bulk/") and method == "GET":
        job_id = path[len("/v1/bulk/"):]
        if job_id == COMPLETED_JOB:
            results = [verdict_body(e)[1] for e in ("jane@gmail.com", "test@mailinator.com")]
            results.append({"email": "bad@@x", "valid_syntax": False, "is_legit": False, "verdict": "invalid",
                            "reason": "Not a valid email address format.", "flags": ["invalid_syntax"],
                            "disposable": None, "score": 0.0})
            return 200, {"job_id": job_id, "job_status": "completed", "total": 3, "processed": 3, "results": results}
        if job_id == PROCESSING_JOB:
            return 200, {"job_id": job_id, "job_status": "processing", "total": 500, "processed": 150}
        return 404, {"status": 404, "error": "Job not found."}

    if path == "/v1/account" and method == "GET":
        return 200, {"plan": "free", "requests_today": 50, "requests_month": 350, "daily_limit": 100,
                     "monthly_limit": 1000, "rate_limit_per_second": 1, "credits_remaining": 50}

    return 404, {"status": 404, "error": "Not found."}


class Recorded:
    def __init__(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str], body: bytes):
        self.method = method
        self.path = path
        self.query = query
        self.headers = headers
        self.body = body


class Canned:
    def __init__(self, status: int, body: Body, headers: Optional[Dict[str, str]], delay: float):
        self.status = status
        self.body = body
        self.headers = headers or {}
        self.delay = delay


class MockAPI:
    def __init__(self) -> None:
        self.requests: List[Recorded] = []
        self._queue: List[Canned] = []
        self._lock = threading.Lock()
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                api._handle(self)

            def do_POST(self) -> None:
                api._handle(self)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda request, client_address: None  # type: ignore[method-assign]
        self.url = "http://127.0.0.1:{}/v1".format(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def reset(self) -> None:
        with self._lock:
            self.requests.clear()
            self._queue.clear()

    def enqueue(self, status: int, body: Body, headers: Optional[Dict[str, str]] = None, delay: float = 0.0) -> None:
        with self._lock:
            self._queue.append(Canned(status, body, headers, delay))

    @property
    def last(self) -> Recorded:
        return self.requests[-1]

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        parts = urlsplit(handler.path)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if length else b""
        headers = {k.lower(): v for k, v in handler.headers.items()}
        with self._lock:
            self.requests.append(Recorded(handler.command, parts.path, query, headers, body))
            canned = self._queue.pop(0) if self._queue else None

        if canned is not None:
            status, payload, extra, delay = canned.status, canned.body, canned.headers, canned.delay
        elif headers.get("x-api-key") != VALID_KEY:
            status, payload, extra, delay = 401, {"status": 401, "error": "Invalid API key."}, {}, 0.0
        else:
            status, payload = route(handler.command, parts.path, query, body)
            extra, delay = {}, 0.0
            if isinstance(payload, dict):
                payload = dict(payload, status=status)

        if delay:
            time.sleep(delay)
        if isinstance(payload, dict):
            raw = json.dumps(payload).encode("utf-8")
            content_type = "application/json; charset=utf-8"
        else:
            raw = payload.encode("utf-8") if isinstance(payload, str) else payload
            content_type = "text/html; charset=utf-8"
        try:
            handler.send_response(status)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Content-Length", str(len(raw)))
            for name, value in extra.items():
                handler.send_header(name, value)
            handler.end_headers()
            handler.wfile.write(raw)
        except OSError:
            pass  # the client gave up (timeout tests)


@pytest.fixture(scope="session")
def api() -> Any:
    server = MockAPI()
    server.start()
    yield server
    server.stop()


@pytest.fixture(autouse=True)
def _clean(api: MockAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    api.reset()
    monkeypatch.delenv(API_KEY_ENV, raising=False)


@pytest.fixture
def client(api: MockAPI) -> TempMailCheck:
    return TempMailCheck(api_key=VALID_KEY, base_url=api.url, timeout=2.0)


@pytest.fixture
def dead_url() -> str:
    """A local URL where nothing listens: connections are refused."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return "http://127.0.0.1:{}/v1".format(port)
