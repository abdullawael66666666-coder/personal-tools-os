"""Core primitives: context, per-module SQLite, errors, helpers."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class StreamResult:
    """A handler result streamed to the client as Server-Sent Events.

    ``iterator`` yields items incrementally. A ``str`` item is a text token;
    a ``dict`` item is a structured frame (e.g. ``{"done": True}`` or
    ``{"error": "..."}``). The server writes each item as one SSE frame
    ``data: {json}\\n\\n`` (strings become ``{"token": <str>}``), with no
    Content-Length and ``Connection: close``, flushing after every frame.

    If the client disconnects, the server closes the iterator (when it has
    a ``close`` method, as generators do) so ``finally`` blocks in the
    producing generator run — that is where locks/upstream connections
    must be released. ``on_close``, when given, is also called exactly
    once when streaming ends for any reason.
    """

    def __init__(self, iterator, status: int = 200,
                 content_type: str = "text/event-stream; charset=utf-8",
                 on_close=None):
        if iterator is None or not hasattr(iterator, "__next__"):
            # Accept any iterable, but store an iterator so close() works
            # for generators and the server can pull items one by one.
            iterator = iter(iterator)
        self.iterator = iterator
        self.status = status
        self.content_type = content_type
        self.on_close = on_close


def new_id() -> str:
    return uuid.uuid4().hex


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def require(body: dict, field: str):
    value = body.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ApiError(400, f"Missing required field: {field}")
    return value


class Context:
    """Owns the data directory and one SQLite connection per module."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._conns: dict[str, sqlite3.Connection] = {}
        self._lock = threading.RLock()
        # One heavy job at a time (memory budget): model calls / big imports
        # acquire this; deterministic light work never waits on it.
        self.heavy_job = threading.Lock()

    def db(self, name: str) -> sqlite3.Connection:
        with self._lock:
            conn = self._conns.get(name)
            if conn is None:
                conn = sqlite3.connect(
                    self.data_dir / f"{name}.db", check_same_thread=False
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
                self._conns[name] = conn
            return conn

    @contextmanager
    def write(self, name: str):
        conn = self.db(name)
        with self._lock:
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    # -- persisted settings (core.db) -------------------------------------
    def _settings_table(self):
        conn = self.db("core")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        return conn

    def get_setting(self, key: str, default=None):
        conn = self._settings_table()
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return default

    def set_setting(self, key: str, value) -> None:
        with self.write("core") as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    def close(self):
        with self._lock:
            for conn in self._conns.values():
                conn.close()
            self._conns.clear()


class Request:
    def __init__(self, ctx, params, query, body, raw, headers):
        self.ctx = ctx
        self.params = params
        self.query = query
        self.body = body or {}
        self.raw = raw
        self.headers = headers
