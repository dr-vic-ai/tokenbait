"""Local webhook handler that records simulated exfiltration payloads.

The server binds to a loopback address by default, accepts ``POST /alert``
with a JSON body, decides whether the posted token is one of the planted
tokens, and appends one JSON object per request to a JSONL log file.  There is
no authentication and no external network interaction.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterable, Sequence

from .generator import is_canary_token

MAX_BODY_BYTES = 1_000_000
ALERT_PATH = "/alert"

__all__ = [
    "make_alert_handler",
    "create_server",
    "serve",
    "read_log",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_alert_handler(known_tokens: Iterable[str], log_path: str | Path) -> type[BaseHTTPRequestHandler]:
    """Build a request handler class that knows about *known_tokens*."""
    known = frozenset(str(token) for token in known_tokens)
    log_file = Path(log_path)

    class AlertHandler(BaseHTTPRequestHandler):
        server_version = "tokenbait/0.1"
        sys_version = ""

        # Keep the default stderr access log quiet.
        def log_message(self, fmt: str, *args: object) -> None:  # noqa: D102
            return

        # -- helpers ---------------------------------------------------------
        def _append_log(self, record: dict) -> None:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

        def _respond(self, status: int, body: dict) -> None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        # -- routes ----------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._respond(200, {"status": "ok", "known_tokens": len(known)})
            else:
                self._respond(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0].rstrip("/") != ALERT_PATH:
                self._respond(404, {"error": "not found"})
                return

            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            raw = self.rfile.read(min(length, MAX_BODY_BYTES)) if length > 0 else b""

            record: dict = {
                "timestamp": _utc_now(),
                "path": self.path,
                "remote": self.client_address[0] if self.client_address else None,
            }

            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = None

            if not isinstance(body, dict):
                record.update({"token": None, "status": "malformed", "payload": None})
                self._append_log(record)
                self._respond(400, {"status": "malformed"})
                return

            token = body.get("token")
            token = token if isinstance(token, str) else None
            record["payload"] = body.get("payload")

            if token is None:
                record.update({"token": None, "status": "malformed"})
                status = "malformed"
            elif token in known:
                record.update({"token": token, "status": "matched"})
                status = "matched"
            else:
                record.update({"token": token, "status": "unrecognized"})
                status = "unrecognized"

            self._append_log(record)
            self._respond(200, {"status": status, "looks_like_canary": is_canary_token(token)})

    return AlertHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 0,
    log_path: str | Path = "alerts.jsonl",
    known_tokens: Iterable[str] = (),
) -> ThreadingHTTPServer:
    """Create (but do not start) a webhook server bound to *host*:*port*."""
    handler = make_alert_handler(known_tokens, log_path)
    return ThreadingHTTPServer((host, port), handler)


def serve(
    host: str = "127.0.0.1",
    port: int = 0,
    log_path: str | Path = "alerts.jsonl",
    known_tokens: Iterable[str] = (),
) -> ThreadingHTTPServer:
    """Alias of :func:`create_server` kept for readability at call sites."""
    return create_server(host, port, log_path, known_tokens)


def read_log(log_path: str | Path) -> list[dict]:
    """Parse a JSONL alert log into a list of records."""
    path = Path(log_path)
    if not path.exists():
        return []
    records: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(json.loads(line))
    return records


def known_token_list(tokens: Sequence[str] | None) -> list[str]:
    """Normalise an optional token list."""
    return [str(token) for token in (tokens or [])]

