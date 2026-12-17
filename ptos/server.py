"""Loopback-only HTTP server: routing, CSRF, static frontend, JSON APIs."""
from __future__ import annotations

import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__
from .core import ApiError, Context, Request
from .modules import MODULES

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_BODY = 10 * 1024 * 1024
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Router:
    def __init__(self):
        self.routes = []  # (method, regex, param_names, handler)

    def add(self, method: str, pattern: str, handler):
        names = re.findall(r"\{(\w+)\}", pattern)
        regex = re.sub(r"\{\w+\}", r"([^/]+)", pattern)
        self.routes.append((method, re.compile(f"^{regex}$"), names, handler))

    def match(self, method: str, path: str):
        for m, regex, names, handler in self.routes:
            if m != method:
                continue
            hit = regex.match(path)
            if hit:
                return handler, dict(zip(names, hit.groups()))
        return None, {}


def build_router(ctx: Context) -> Router:
    router = Router()
    for module in MODULES:
        module.init(ctx)
        for method, pattern, handler in module.routes():
            router.add(method, pattern, handler)
    return router


def make_handler(ctx: Context, router: Router, csrf_token: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # never log request contents
            pass

        # -- helpers ------------------------------------------------------
        def _send(self, status, body: bytes, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "script-src 'self'; img-src 'self' data:; connect-src 'self'",
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode())

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ApiError(413, "Request body too large (10 MB limit).")
            return self.rfile.read(length) if length else b""

        # -- dispatch -----------------------------------------------------
        def _dispatch(self, method: str):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                if method == "GET" and path == "/api/session":
                    return self._json(200, {"csrf_token": csrf_token})
                if method == "GET" and path == "/api/health":
                    return self._json(
                        200, {"ok": True, "version": __version__, "app": "Personal Tools OS"}
                    )
                if method == "GET" and path == "/api/modules":
                    return self._json(
                        200, {"modules": [m.NAME for m in MODULES]}
                    )
                if path.startswith("/api/"):
                    if method in ("POST", "PUT", "DELETE", "PATCH"):
                        if self.headers.get("X-PTOS-CSRF") != csrf_token:
                            raise ApiError(403, "Missing or invalid CSRF token.")
                    handler, params = router.match(method, path)
                    if handler is None:
                        raise ApiError(404, f"No such route: {method} {path}")
                    raw = self._read_body() if method != "GET" else b""
                    body = {}
                    if raw:
                        try:
                            body = json.loads(raw.decode("utf-8"))
                        except (ValueError, UnicodeDecodeError):
                            raise ApiError(400, "Request body must be valid JSON.")
                        if not isinstance(body, dict):
                            raise ApiError(400, "Request body must be a JSON object.")
                    query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                    req = Request(ctx, params, query, body, raw, self.headers)
                    result = handler(req)
                    if isinstance(result, tuple):
                        status, obj = result
                    else:
                        status, obj = 200, result
                    return self._json(status, obj)
                if method == "GET":
                    return self._static(path)
                raise ApiError(405, "Method not allowed.")
            except ApiError as exc:
                return self._json(exc.status, {"error": exc.message})
            except Exception as exc:  # honest failure, no fake success
                return self._json(500, {"error": f"Internal error: {exc}"})

        def _static(self, path: str):
            rel = "index.html" if path == "/" else path.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
                raise ApiError(404, "Not found.")
            if not target.is_file():
                # SPA fallback for screen routes
                target = WEB_DIR / "index.html"
                if not target.is_file():
                    raise ApiError(404, "Frontend not installed.")
            ctype = STATIC_TYPES.get(target.suffix, "application/octet-stream")
            self._send(200, target.read_bytes(), ctype)

        do_GET = lambda self: self._dispatch("GET")
        do_POST = lambda self: self._dispatch("POST")
        do_PUT = lambda self: self._dispatch("PUT")
        do_DELETE = lambda self: self._dispatch("DELETE")
        do_PATCH = lambda self: self._dispatch("PATCH")

    return Handler


def serve(data_dir, port: int = 8765) -> None:
    ctx = Context(data_dir)
    router = build_router(ctx)
    token = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ctx, router, token))
    print(f"Personal Tools OS {__version__} at http://127.0.0.1:{port}  (data: {ctx.data_dir})")
    print("Loopback only. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        ctx.close()
