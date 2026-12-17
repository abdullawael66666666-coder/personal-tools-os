"""Local AI: optional llama.cpp over loopback only.

Invariants (from audit lessons):
- Only loopback URLs are ever contacted; non-loopback configuration is
  rejected outright, and a pre-existing bad setting is reported, not probed.
- The model is never bundled or downloaded by this app. Qwen 2B (default) /
  Qwen 4B (optional) are configuration labels only; the user runs llama.cpp
  themselves.
- Honest memory admission: estimated need (settings ``model_ram_gb``,
  default 2.1) plus 0.7 GB headroom must fit in free RAM, otherwise chat is
  refused with the numbers shown. The warning is never silently removed and
  the check never silently proceeds when free RAM is unknown.
- One heavy job at a time via ``ctx.heavy_job`` (non-blocking; busy -> 409).
- Deterministic features never require the model: if llama.cpp is
  unreachable, chat returns an honest 503 and the rest of the app is
  unaffected.
"""
from __future__ import annotations

import ipaddress
import json
import sys
import urllib.error
import urllib.request
from urllib.parse import urlparse

from ptos.core import ApiError, new_id, now_iso

NAME = "local-ai"

DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_MODEL_RAM_GB = 2.1
HEADROOM_GB = 0.7
MODEL_LABELS = [
    {"id": "qwen-2b", "label": "Qwen 2B (default)", "default_ram_gb": 2.1},
    {"id": "qwen-4b", "label": "Qwen 4B (optional)", "default_ram_gb": 3.6},
]
_PROBE_TIMEOUT = 1.5
_CHAT_TIMEOUT = 120


def init(ctx):
    with ctx.write(NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_history (
                id TEXT PRIMARY KEY,
                messages TEXT NOT NULL,
                reply TEXT NOT NULL,
                model_label TEXT,
                created_at TEXT NOT NULL
            )
            """
        )


# --------------------------------------------------------------------------
# Loopback URL validation (pure)
# --------------------------------------------------------------------------

def validate_loopback_url(url) -> str:
    """Return the normalised base URL or raise ApiError(400).

    Only literal loopback hosts are accepted: localhost, 127.0.0.0/8, ::1.
    Hostnames are never resolved (no DNS, no rebinding surface).
    """
    if not isinstance(url, str) or not url.strip():
        raise ApiError(400, "llamacpp_url must be a non-empty string.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ApiError(400, "llamacpp_url must start with http:// or https://.")
    if parsed.username or parsed.password:
        raise ApiError(400, "llamacpp_url must not contain credentials.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ApiError(400, "llamacpp_url has no host.")
    if host != "localhost":
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            raise ApiError(
                400,
                f"Refusing non-loopback llama.cpp URL (host '{host}'). "
                "Only localhost, 127.x.x.x or ::1 are allowed; the local "
                "model must never be contacted over the network.",
            )
        if not addr.is_loopback:
            raise ApiError(
                400,
                f"Refusing non-loopback llama.cpp URL (host '{host}'). "
                "Only localhost, 127.x.x.x or ::1 are allowed; the local "
                "model must never be contacted over the network.",
            )
    try:
        port = parsed.port
    except ValueError:
        raise ApiError(400, "llamacpp_url has an invalid port.")
    if port is not None and not (1 <= port <= 65535):
        raise ApiError(400, "llamacpp_url has an invalid port.")
    path = parsed.path.rstrip("/")
    if path and not all(ch.isalnum() or ch in "/-._" for ch in path):
        raise ApiError(400, "llamacpp_url path contains unsupported characters.")
    host_part = f"[{host}]" if ":" in host else host
    base = f"{parsed.scheme}://{host_part}"
    if port is not None:
        base += f":{port}"
    return base + path


# --------------------------------------------------------------------------
# Memory admission (pure logic + platform free-RAM probe)
# --------------------------------------------------------------------------

def parse_meminfo(text: str):
    """MemAvailable from /proc/meminfo text -> GB (float) or None."""
    for line in (text or "").splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            try:
                return int(parts[1]) * 1024 / 1e9  # kB -> GB
            except (IndexError, ValueError):
                return None
    return None


def free_ram_gb():
    """Free/available RAM in GB, or None when it cannot be determined."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                return parse_meminfo(fh.read())
        except OSError:
            return None
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullAvailPhys / 1e9
        except Exception:
            return None
        return None
    return None


def check_memory_admission(free_gb, needed_gb, headroom_gb=HEADROOM_GB) -> dict:
    """Pure admission decision. Unknown free RAM never silently proceeds."""
    needed = float(needed_gb)
    required = round(needed + headroom_gb, 2)
    if free_gb is None:
        return {
            "ok": None,
            "free_ram_gb": None,
            "needed_ram_gb": needed,
            "headroom_gb": headroom_gb,
            "required_ram_gb": required,
            "message": (
                "Free RAM could not be determined on this system, so memory "
                f"admission cannot be verified (model needs ~{needed:.1f} GB "
                f"+ {headroom_gb:.1f} GB headroom). Chat is refused rather "
                "than risking an out-of-memory freeze."
            ),
        }
    free = round(float(free_gb), 2)
    ok = free >= required
    if ok:
        message = (
            f"Memory OK: ~{free:.1f} GB free, model needs ~{needed:.1f} GB "
            f"+ {headroom_gb:.1f} GB headroom."
        )
    else:
        message = (
            f"Not enough free RAM for the local model: ~{free:.1f} GB free, "
            f"but ~{needed:.1f} GB is needed for the model plus "
            f"{headroom_gb:.1f} GB headroom ({required:.1f} GB total). "
            "Close other programs or choose a smaller model. This warning "
            "is never removed automatically."
        )
    return {
        "ok": ok,
        "free_ram_gb": free,
        "needed_ram_gb": needed,
        "headroom_gb": headroom_gb,
        "required_ram_gb": required,
        "message": message,
    }


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def _config(ctx) -> dict:
    url = ctx.get_setting("llamacpp_url", DEFAULT_URL)
    if not isinstance(url, str) or not url.strip():
        url = DEFAULT_URL  # settings screen stores "" for "unset"
    ram = ctx.get_setting("model_ram_gb", DEFAULT_MODEL_RAM_GB)
    label = ctx.get_setting("model_label", MODEL_LABELS[0]["label"])
    if not isinstance(label, str) or not label.strip():
        label = MODEL_LABELS[0]["label"]
    try:
        ram = float(ram)
        if not (0.1 <= ram <= 64):
            ram = DEFAULT_MODEL_RAM_GB
    except (TypeError, ValueError):
        ram = DEFAULT_MODEL_RAM_GB
    return {"llamacpp_url": url, "model_ram_gb": ram, "model_label": label}


def update_config(req):
    cfg = _config(req.ctx)
    if "llamacpp_url" in req.body:
        cfg["llamacpp_url"] = validate_loopback_url(req.body["llamacpp_url"])
    if "model_ram_gb" in req.body:
        try:
            ram = float(req.body["model_ram_gb"])
        except (TypeError, ValueError):
            raise ApiError(400, "model_ram_gb must be a number.")
        if not (0.1 <= ram <= 64):
            raise ApiError(400, "model_ram_gb must be between 0.1 and 64.")
        cfg["model_ram_gb"] = ram
    if "model_label" in req.body:
        label = req.body["model_label"]
        allowed = {m["label"] for m in MODEL_LABELS} | {m["id"] for m in MODEL_LABELS}
        if label not in allowed:
            raise ApiError(
                400,
                "model_label must be one of: "
                + ", ".join(m["label"] for m in MODEL_LABELS)
                + " (labels only; no model is bundled or downloaded).",
            )
        cfg["model_label"] = next(
            m["label"] for m in MODEL_LABELS if label in (m["label"], m["id"])
        )
    req.ctx.set_setting("llamacpp_url", cfg["llamacpp_url"])
    req.ctx.set_setting("model_ram_gb", cfg["model_ram_gb"])
    req.ctx.set_setting("model_label", cfg["model_label"])
    return {"config": cfg, "saved": True}


# --------------------------------------------------------------------------
# Health probe + status
# --------------------------------------------------------------------------

def _probe(base_url: str) -> dict:
    """Short-timeout health probe. Never raises; reports honestly."""
    for path in ("/health", "/v1/models"):
        request = urllib.request.Request(base_url + path, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=_PROBE_TIMEOUT) as resp:
                body = resp.read(65536)
                detail = None
                try:
                    detail = json.loads(body.decode("utf-8", "replace"))
                except ValueError:
                    detail = None
                return {"reachable": True, "reason": f"llama.cpp answered {path} "
                        f"with HTTP {resp.status}.", "detail": detail}
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 405) and path == "/health":
                continue  # older server without /health; try /v1/models
            return {"reachable": False,
                    "reason": f"llama.cpp answered {path} with HTTP {exc.code}."}
        except Exception as exc:  # URLError, timeout, refused, reset...
            return {"reachable": False,
                    "reason": f"Cannot reach llama.cpp at {base_url}: {exc}. "
                              "Start llama-server yourself; this app never "
                              "downloads or bundles a model."}
    return {"reachable": False,
            "reason": f"No llama.cpp health endpoint answered at {base_url}."}


def status(req):
    cfg = _config(req.ctx)
    admission = check_memory_admission(free_ram_gb(), cfg["model_ram_gb"])
    base = {
        "config": cfg,
        "model_labels": MODEL_LABELS,
        "model_note": (
            "Qwen 2B is the default label and Qwen 4B the optional one. "
            "These are configuration labels only: no model is bundled with "
            "or downloaded by this app. Run llama.cpp (llama-server) "
            "yourself on loopback."
        ),
        "memory": admission,
        "heavy_job_running": req.ctx.heavy_job.locked(),
        "deterministic_features_available": True,
    }
    try:
        url = validate_loopback_url(cfg["llamacpp_url"])
    except ApiError as exc:
        # A bad pre-existing setting is reported, never probed.
        base.update({"configured": False, "reachable": False,
                     "reason": exc.message})
        return base
    probe = _probe(url)
    base.update({"configured": True, "url": url,
                 "reachable": probe["reachable"], "reason": probe["reason"]})
    if probe.get("detail") is not None:
        base["server_detail"] = probe["detail"]
    return base


# --------------------------------------------------------------------------
# Chat
# --------------------------------------------------------------------------

def _validate_messages(raw):
    if not isinstance(raw, list) or not raw:
        raise ApiError(400, "Field messages must be a non-empty list.")
    if len(raw) > 100:
        raise ApiError(400, "Too many messages (limit 100).")
    messages = []
    for item in raw:
        if not isinstance(item, dict):
            raise ApiError(400, "Each message must be an object {role, content}.")
        role = item.get("role")
        content = item.get("content")
        if role not in ("system", "user", "assistant"):
            raise ApiError(400, "Message role must be system, user or assistant.")
        if not isinstance(content, str) or not content.strip():
            raise ApiError(400, "Message content must be a non-empty string.")
        if len(content) > 50_000:
            raise ApiError(413, "Message content is too large (limit 50000 characters).")
        messages.append({"role": role, "content": content})
    return messages


def chat(req):
    messages = _validate_messages(req.body.get("messages"))
    cfg = _config(req.ctx)
    url = validate_loopback_url(cfg["llamacpp_url"])  # 400 if non-loopback

    if not req.ctx.heavy_job.acquire(blocking=False):
        raise ApiError(
            409,
            "Another heavy job (model call or large import) is already "
            "running. Only one heavy job runs at a time to protect memory; "
            "try again when it finishes.",
        )
    try:
        probe = _probe(url)
        if not probe["reachable"]:
            raise ApiError(
                503,
                "Local AI unavailable: " + probe["reason"]
                + " Deterministic features of the app are unaffected.",
            )
        admission = check_memory_admission(free_ram_gb(), cfg["model_ram_gb"])
        if admission["ok"] is not True:
            raise ApiError(409, admission["message"])

        payload = {
            "model": "local",
            "messages": messages,
            "stream": False,
        }
        temperature = req.body.get("temperature")
        if temperature is not None:
            try:
                temperature = float(temperature)
            except (TypeError, ValueError):
                raise ApiError(400, "temperature must be a number.")
            if not (0 <= temperature <= 2):
                raise ApiError(400, "temperature must be between 0 and 2.")
            payload["temperature"] = temperature
        max_tokens = req.body.get("max_tokens")
        if max_tokens is not None:
            try:
                max_tokens = int(max_tokens)
            except (TypeError, ValueError):
                raise ApiError(400, "max_tokens must be an integer.")
            if not (1 <= max_tokens <= 8192):
                raise ApiError(400, "max_tokens must be between 1 and 8192.")
            payload["max_tokens"] = max_tokens

        request = urllib.request.Request(
            url + "/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=_CHAT_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(2048).decode("utf-8", "replace") if exc.fp else ""
            raise ApiError(
                502,
                f"llama.cpp returned HTTP {exc.code}. {detail.strip()[:300]}",
            )
        except Exception as exc:
            raise ApiError(
                503,
                f"Local AI unavailable: chat request to {url} failed ({exc}). "
                "Deterministic features of the app are unaffected.",
            )
        try:
            reply = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ApiError(502, "llama.cpp returned an unexpected response shape.")
        if not isinstance(reply, str):
            raise ApiError(502, "llama.cpp returned a non-text reply.")

        entry_id = new_id()
        with req.ctx.write(NAME) as conn:
            conn.execute(
                "INSERT INTO chat_history(id,messages,reply,model_label,created_at)"
                " VALUES(?,?,?,?,?)",
                (entry_id, json.dumps(messages), reply,
                 cfg["model_label"], now_iso()),
            )
        return {
            "reply": reply,
            "model_label": cfg["model_label"],
            "memory": admission,
            "history_id": entry_id,
        }
    finally:
        req.ctx.heavy_job.release()


def history(req):
    try:
        limit = int(req.query.get("limit") or 20)
    except ValueError:
        limit = 20
    limit = max(1, min(limit, 100))
    rows = req.ctx.db(NAME).execute(
        "SELECT * FROM chat_history ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    items = [{
        "id": r["id"],
        "messages": json.loads(r["messages"]),
        "reply": r["reply"],
        "model_label": r["model_label"],
        "created_at": r["created_at"],
    } for r in rows]
    return {"history": items, "count": len(items)}


def clear_history(req):
    with req.ctx.write(NAME) as conn:
        cur = conn.execute("DELETE FROM chat_history")
        deleted = cur.rowcount
    return {"deleted": deleted}


def routes():
    return [
        ("GET", "/api/local-ai/status", status),
        ("POST", "/api/local-ai/config", update_config),
        ("PUT", "/api/local-ai/config", update_config),
        ("POST", "/api/local-ai/chat", chat),
        ("GET", "/api/local-ai/history", history),
        ("DELETE", "/api/local-ai/history", clear_history),
        ("POST", "/api/local-ai/history/clear", clear_history),
    ]
