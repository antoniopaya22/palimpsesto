"""A small HTTP service, for callers that cannot run Python themselves.

    POST /scan?filename=paper.pdf      body: the document      -> JSON report
    GET  /health                                               -> {"status": "ok"}

That is all there is. It is built on the standard library so the service adds
no dependencies; put a reverse proxy in front of it for TLS. If the environment
variable PALIMPSESTO_TOKEN is set, requests must carry it as a bearer token.

PDFium is not thread-safe, so scans run one at a time.
"""

from __future__ import annotations

import hmac
import json
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from palimpsesto import __version__
from palimpsesto.config import Config
from palimpsesto.extract import ExtractionError
from palimpsesto.pipeline import Scanner

TOKEN_ENV = "PALIMPSESTO_TOKEN"


def make_server(config: Config, host: str, port: int) -> ThreadingHTTPServer:
    scanner = Scanner(config)
    lock = threading.Lock()
    token = os.environ.get(TOKEN_ENV, "")
    max_bytes = config.limits.max_file_mb * 1024 * 1024

    class Handler(BaseHTTPRequestHandler):
        server_version = f"palimpsesto/{__version__}"

        def do_GET(self) -> None:
            if urlparse(self.path).path == "/health":
                self._send(HTTPStatus.OK, {"status": "ok", "version": __version__})
            else:
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:
            url = urlparse(self.path)
            if url.path != "/scan":
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            if token and not hmac.compare_digest(
                self.headers.get("Authorization", ""), f"Bearer {token}"
            ):
                self._send(HTTPStatus.UNAUTHORIZED, {"error": "missing or wrong bearer token"})
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length is required"})
                return
            if length <= 0 or length > max_bytes:
                self._send(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": f"body must be between 1 byte and {config.limits.max_file_mb} MB"},
                )
                return
            data = self.rfile.read(length)
            name = parse_qs(url.query).get("filename", ["document"])[0]
            try:
                with lock:
                    report = scanner.scan_bytes(data, name=os.path.basename(name))
            except ExtractionError as exc:
                self._send(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
                return
            self._send(HTTPStatus.OK, report.to_dict())

        def _send(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            # Request lines include the file name; keep them out of the logs.
            pass

    return ThreadingHTTPServer((host, port), Handler)


def serve(config: Config, host: str, port: int) -> None:
    server = make_server(config, host, port)
    print(f"palimpsesto {__version__} listening on http://{host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
