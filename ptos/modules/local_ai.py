"""Local AI: optional llama.cpp over loopback only, with auto-start.

Invariants (from audit lessons):
- Only loopback URLs are ever contacted; non-loopback configuration is
  rejected outright, and a pre-existing bad setting is reported, not probed.
- The model is never bundled or downloaded by this app. Qwen 2B (default) /
  Qwen 4B (optional) are configuration labels only. Auto-start only ever
  spawns the llama-server executable the user configured or explicitly
  selected from discovery results (argument list, never a shell), bound to
  127.0.0.1; nothing is ever downloaded. Stop only ever terminates the
  child process this app itself spawned — an externally started server is
  detected and reported, never killed.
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

import atexit
import ipaddress
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from ptos.core import ApiError, StreamResult, new_id, now_iso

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

# Auto-start settings (persisted via ctx settings; see _config/update_config).
DEFAULT_CONTEXT_SIZE = 4096
CONTEXT_SIZE_BOUNDS = (512, 32768)
DEFAULT_THREADS = 2  # owner's machine: 2 cores
THREADS_BOUNDS = (1, 16)
DEFAULT_PORT = 8080
PORT_BOUNDS = (1, 65535)
# Only these basenames may ever be spawned. ``llama-server.py`` exists so
# tests (and user wrappers) can stand in for the binary: a ``.py``
# executable is spawned as ``[sys.executable, <path>, ...]``.
ALLOWED_EXECUTABLE_NAMES = {"llama-server", "llama-server.exe", "llama-server.py"}

# Discovery bounds: never an unbounded filesystem walk.
DISCOVERY_MAX_DEPTH = 4
DISCOVERY_MAX_ENTRIES = 30000
DISCOVERY_MAX_RESULTS = 100
_DISCOVERY_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "site-packages",
    "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "appdata",
}

# Start health-polling (module-level so tests can shrink them).
_START_TIMEOUT = 60.0
_POLL_INTERVAL = 0.5
_STOP_WAIT = 5.0
_LOG_MAX_BYTES = 512 * 1024
_STDERR_TAIL_BYTES = 4096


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

def _bounded_int(value, default, bounds):
    """Sanitise a persisted numeric setting; bad values fall back."""
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if bounds[0] <= number <= bounds[1] else default


def _path_setting(ctx, key) -> str:
    value = ctx.get_setting(key, "")
    return value.strip() if isinstance(value, str) else ""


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
    return {
        "llamacpp_url": url,
        "model_ram_gb": ram,
        "model_label": label,
        "llama_server_path": _path_setting(ctx, "llama_server_path"),
        "llama_model_path": _path_setting(ctx, "llama_model_path"),
        "llama_context_size": _bounded_int(
            ctx.get_setting("llama_context_size", DEFAULT_CONTEXT_SIZE),
            DEFAULT_CONTEXT_SIZE, CONTEXT_SIZE_BOUNDS),
        "llama_threads": _bounded_int(
            ctx.get_setting("llama_threads", DEFAULT_THREADS),
            DEFAULT_THREADS, THREADS_BOUNDS),
        "llama_port": _bounded_int(
            ctx.get_setting("llama_port", DEFAULT_PORT),
            DEFAULT_PORT, PORT_BOUNDS),
    }


def _validate_executable_path(value) -> str:
    """Validate a llama-server path being configured ('' clears it)."""
    if not isinstance(value, str):
        raise ApiError(400, "llama_server_path must be a string path.")
    path = value.strip()
    if not path:
        return ""
    candidate = Path(path)
    if candidate.name.lower() not in ALLOWED_EXECUTABLE_NAMES:
        raise ApiError(
            400,
            "llama_server_path must point to a llama-server executable "
            "(llama-server or llama-server.exe; llama-server.py is accepted "
            f"for wrappers/tests), not '{candidate.name}'.",
        )
    if not candidate.is_file():
        raise ApiError(
            400,
            f"llama-server executable not found (or not a file): {path}. "
            "Check the path, or use Discover to find it. Nothing is "
            "downloaded automatically.",
        )
    return path


def _validate_model_path(value) -> str:
    """Validate a .gguf model path being configured ('' clears it)."""
    if not isinstance(value, str):
        raise ApiError(400, "llama_model_path must be a string path.")
    path = value.strip()
    if not path:
        return ""
    candidate = Path(path)
    if candidate.suffix.lower() != ".gguf":
        raise ApiError(
            400,
            f"llama_model_path must be a .gguf model file, not '{path}'.",
        )
    if not candidate.is_file():
        raise ApiError(
            400,
            f"Model file not found (or not a file): {path}. Check the "
            "path, or use Discover to find it. Nothing is downloaded "
            "automatically.",
        )
    return path


def _validate_bounded_int(body, field, bounds) -> int:
    value = body[field]
    if isinstance(value, bool):
        raise ApiError(400, f"{field} must be an integer.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"{field} must be an integer.")
    if isinstance(value, float) and value != number:
        raise ApiError(400, f"{field} must be an integer.")
    if not (bounds[0] <= number <= bounds[1]):
        raise ApiError(
            400, f"{field} must be between {bounds[0]} and {bounds[1]}.")
    return number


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
    if "llama_server_path" in req.body:
        cfg["llama_server_path"] = _validate_executable_path(
            req.body["llama_server_path"])
    if "llama_model_path" in req.body:
        cfg["llama_model_path"] = _validate_model_path(
            req.body["llama_model_path"])
    if "llama_context_size" in req.body:
        cfg["llama_context_size"] = _validate_bounded_int(
            req.body, "llama_context_size", CONTEXT_SIZE_BOUNDS)
    if "llama_threads" in req.body:
        cfg["llama_threads"] = _validate_bounded_int(
            req.body, "llama_threads", THREADS_BOUNDS)
    if "llama_port" in req.body:
        cfg["llama_port"] = _validate_bounded_int(
            req.body, "llama_port", PORT_BOUNDS)
        if "llamacpp_url" not in req.body:
            # The spawned server binds 127.0.0.1:<port>; keep the chat URL
            # pointing at it unless the caller set a URL explicitly.
            cfg["llamacpp_url"] = f"http://127.0.0.1:{cfg['llama_port']}"
    for key in ("llamacpp_url", "model_ram_gb", "model_label",
                "llama_server_path", "llama_model_path",
                "llama_context_size", "llama_threads", "llama_port"):
        req.ctx.set_setting(key, cfg[key])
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
                              "Start it with the Start button below (after "
                              "configuring the executable and model paths) "
                              "or run llama-server yourself; this app never "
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
            "or downloaded by this app. Configure your own llama-server "
            "executable and .gguf model below (or use Discover) and this "
            "app can start it for you on loopback."
        ),
        "server_process": _process_status(),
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
# Auto-discovery (bounded scan; manual path entry always remains available)
# --------------------------------------------------------------------------

def _discovery_roots(ctx) -> list:
    """Candidate roots, most specific first. Missing roots are skipped.

    Includes ./models and ../models relative to the app root, the owner's
    existing D:\\Tools\\DPersonal-Tools-OS tree on Windows (guarded so
    Linux tests never touch it), ~/models, and sibling folders of the app
    root. This list is a convenience, never the only option: paths can
    always be typed manually.
    """
    app_root = Path(__file__).resolve().parents[2]
    roots = [app_root / "models", app_root.parent / "models"]
    if os.name == "nt":
        roots.append(Path(r"D:\Tools\DPersonal-Tools-OS"))
    roots.append(Path.home() / "models")
    try:
        siblings = sorted(
            (p for p in app_root.parent.iterdir() if p.is_dir()),
            key=lambda p: p.name.lower(),
        )
    except OSError:
        siblings = []
    roots.extend(siblings)
    # De-duplicate, keep order.
    seen, unique = set(), []
    for root in roots:
        key = str(root).lower() if os.name == "nt" else str(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def discover_in_roots(roots, max_depth=DISCOVERY_MAX_DEPTH,
                      max_entries=DISCOVERY_MAX_ENTRIES) -> dict:
    """Bounded recursive scan for llama-server executables and .gguf models.

    Depth is capped (``max_depth`` levels below each root), the total
    number of directory entries examined is capped (``max_entries``),
    huge/system directories are skipped, and symlinked directories are
    never followed. ``truncated`` reports honestly when a cap stopped
    the scan early.
    """
    executables, models = [], []
    seen_files = set()
    entries_scanned = 0
    truncated = False
    roots_scanned = []

    def record(bucket, path, size):
        key = str(path).lower() if os.name == "nt" else str(path)
        if key in seen_files or len(bucket) >= DISCOVERY_MAX_RESULTS:
            return
        seen_files.add(key)
        bucket.append({"path": str(path), "size_bytes": size})

    for root in roots:
        root = Path(root)
        if truncated:
            break
        if not root.is_dir():
            continue
        roots_scanned.append(str(root))
        stack = [(root, 0)]
        while stack and not truncated:
            directory, depth = stack.pop()
            try:
                with os.scandir(directory) as it:
                    entries = list(it)
            except OSError:
                continue
            for entry in entries:
                entries_scanned += 1
                if entries_scanned > max_entries:
                    truncated = True
                    break
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if depth < max_depth and \
                                entry.name.lower() not in _DISCOVERY_SKIP_DIRS:
                            stack.append((Path(entry.path), depth + 1))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                name = entry.name.lower()
                if name in ALLOWED_EXECUTABLE_NAMES or name.endswith(".gguf"):
                    try:
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        size = None
                    if name in ALLOWED_EXECUTABLE_NAMES:
                        record(executables, entry.path, size)
                    else:
                        record(models, entry.path, size)
    executables.sort(key=lambda item: item["path"].lower())
    models.sort(key=lambda item: -(item["size_bytes"] or 0))
    return {
        "executables": executables,
        "models": models,
        "roots_scanned": roots_scanned,
        "entries_scanned": entries_scanned,
        "truncated": truncated,
        "limits": {"max_depth": max_depth, "max_entries": max_entries},
        "note": (
            "Discovery is a bounded convenience scan. Manual path entry "
            "is always available, and nothing is downloaded."
        ),
    }


def discover(req):
    return discover_in_roots(_discovery_roots(req.ctx))


# --------------------------------------------------------------------------
# llama-server process management (only our own child is ever stopped)
# --------------------------------------------------------------------------

_state_lock = threading.RLock()  # re-entrant: stop/status nest under it
_process = {
    "proc": None,          # subprocess.Popen for OUR child, or None
    "state": "stopped",    # stopped | starting | ready | failed | external
    "reason": "llama-server has not been started by this app.",
    "pid": None,
    "port": None,
    "started_at": None,
    "log_path": None,
    "log_handle": None,
    "stderr_tail": None,
    "external": False,
}


def _stderr_tail(log_path) -> str | None:
    if not log_path:
        return None
    try:
        with open(log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - _STDERR_TAIL_BYTES))
            text = fh.read().decode("utf-8", "replace").strip()
    except OSError:
        return None
    if not text:
        return None
    return "\n".join(text.splitlines()[-20:])


def _refresh_process_locked() -> None:
    """Notice an unexpected exit of our child. Caller holds _state_lock."""
    proc = _process["proc"]
    if proc is not None and proc.poll() is not None and \
            _process["state"] in ("starting", "ready"):
        _process["state"] = "failed"
        _process["reason"] = (
            f"llama-server (PID {proc.pid}) exited unexpectedly with "
            f"code {proc.returncode}."
        )
        _process["stderr_tail"] = _stderr_tail(_process["log_path"])
        _process["pid"] = None
        _close_log_locked()


def _close_log_locked() -> None:
    handle = _process.get("log_handle")
    if handle is not None:
        try:
            handle.close()
        except Exception:
            pass
        _process["log_handle"] = None


def _process_status() -> dict:
    with _state_lock:
        _refresh_process_locked()
        return {
            "state": _process["state"],
            "reason": _process["reason"],
            "pid": _process["pid"],
            "port": _process["port"],
            "started_at": _process["started_at"],
            "log_path": _process["log_path"],
            "stderr_tail": _process["stderr_tail"],
            "external": _process["external"],
            "ours": _process["proc"] is not None
                    and _process["proc"].poll() is None,
        }


def server_status(req):
    return {"server_process": _process_status(), "config": _config(req.ctx)}


def _health_ready(port: int) -> bool:
    """True when llama.cpp answers /health (or /v1/models) with HTTP 200."""
    for path in ("/health", "/v1/models"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method="GET")
        try:
            with urllib.request.urlopen(request, timeout=1.0) as resp:
                resp.read(4096)
                if resp.status == 200:
                    return True
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 405) and path == "/health":
                continue
            return False  # e.g. 503 while the model is still loading
        except Exception:
            return False
    return False


def _port_occupied(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _spawn_argv(cfg) -> list:
    """Argument list only — never a shell. .py runs via sys.executable."""
    executable = cfg["llama_server_path"]
    argv = []
    if executable.lower().endswith(".py"):
        argv.append(sys.executable)
    argv += [
        executable,
        "-m", cfg["llama_model_path"],
        "--host", "127.0.0.1",
        "--port", str(cfg["llama_port"]),
        "-c", str(cfg["llama_context_size"]),
        "-t", str(cfg["llama_threads"]),
    ]
    return argv


def _monitor_start(proc, port) -> None:
    """Background health-poll until ready, exit, or timeout."""
    deadline = time.monotonic() + _START_TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            with _state_lock:
                if _process["proc"] is proc and \
                        _process["state"] == "starting":
                    _process["state"] = "failed"
                    _process["reason"] = (
                        f"llama-server (PID {proc.pid}) exited during "
                        f"startup with code {proc.returncode}. See the "
                        "log tail below."
                    )
                    _process["stderr_tail"] = _stderr_tail(
                        _process["log_path"])
                    _process["pid"] = None
                    _close_log_locked()
            return
        if _health_ready(port):
            with _state_lock:
                if _process["proc"] is proc and \
                        _process["state"] == "starting":
                    _process["state"] = "ready"
                    _process["reason"] = (
                        f"llama-server is ready on http://127.0.0.1:{port} "
                        f"(PID {proc.pid}, started by this app)."
                    )
            return
        time.sleep(_POLL_INTERVAL)
    # Timed out: do not leave a half-started model eating RAM.
    with _state_lock:
        still_ours = _process["proc"] is proc and \
            _process["state"] == "starting"
        if still_ours:
            _process["state"] = "failed"
            _process["reason"] = (
                f"llama-server did not become healthy within "
                f"{_START_TIMEOUT:.0f} seconds on port {port}; it was "
                "stopped. See the log tail below."
            )
            _process["stderr_tail"] = _stderr_tail(_process["log_path"])
    if still_ours:
        _terminate(proc)
        with _state_lock:
            if _process["proc"] is proc:
                _process["pid"] = None
                _process["stderr_tail"] = _stderr_tail(_process["log_path"])
                _close_log_locked()


_start_lock = threading.Lock()


def start_server(req):
    if not _start_lock.acquire(blocking=False):
        raise ApiError(409, "A llama-server start is already in progress.")
    try:
        return _start_server_locked(req)
    finally:
        _start_lock.release()


def _start_server_locked(req):
    cfg = _config(req.ctx)
    with _state_lock:
        _refresh_process_locked()
        proc = _process["proc"]
        if proc is not None and proc.poll() is None:
            raise ApiError(
                409,
                f"llama-server is already {_process['state']} "
                f"(PID {proc.pid}, port {_process['port']}); refusing to "
                "start a second copy. Stop it first if you want to "
                "restart it.",
            )
    # Paths: configured only (never taken from this request body), and
    # re-validated at start time in case files moved since saving.
    if not cfg["llama_server_path"]:
        raise ApiError(
            400,
            "No llama-server executable is configured. Use Discover to "
            "find one or type its path manually, then save. Nothing is "
            "downloaded automatically.",
        )
    if not cfg["llama_model_path"]:
        raise ApiError(
            400,
            "No .gguf model file is configured. Use Discover to find "
            "one or type its path manually, then save. Nothing is "
            "downloaded automatically.",
        )
    _validate_executable_path(cfg["llama_server_path"])
    _validate_model_path(cfg["llama_model_path"])
    port = cfg["llama_port"]

    # Already-running external server? Use it, never spawn over it.
    if _health_ready(port):
        with _state_lock:
            _process.update({
                "proc": None, "state": "external", "pid": None,
                "port": port, "external": True, "stderr_tail": None,
                "reason": (
                    f"A llama.cpp server is already running on "
                    f"http://127.0.0.1:{port} (not started by this app), "
                    "so nothing was spawned. Chat can use it; Stop will "
                    "not stop a server this app did not start."
                ),
            })
        req.ctx.set_setting("llamacpp_url", f"http://127.0.0.1:{port}")
        return {"server_process": _process_status(), "started": False,
                "external": True}
    if _port_occupied(port):
        raise ApiError(
            409,
            f"Port {port} is already in use by something that does not "
            "answer like llama.cpp (/health). Choose another port or "
            "stop whatever is using it; nothing was spawned.",
        )

    # Honest memory admission, with the numbers, before spawning.
    admission = check_memory_admission(free_ram_gb(), cfg["model_ram_gb"])
    if admission["ok"] is not True:
        raise ApiError(409, "Refusing to start llama-server. "
                       + admission["message"])

    log_path = Path(req.ctx.data_dir) / "llama-server.log"
    try:
        if log_path.is_file() and log_path.stat().st_size > _LOG_MAX_BYTES:
            log_path.write_bytes(b"")  # bounded log: start fresh
        log_handle = open(log_path, "ab")
        log_handle.write(
            f"\n--- {now_iso()} starting: {' '.join(_spawn_argv(cfg))}\n"
            .encode("utf-8", "replace"))
        log_handle.flush()
    except OSError as exc:
        raise ApiError(500, f"Could not open llama-server log {log_path}: {exc}")

    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        proc = subprocess.Popen(
            _spawn_argv(cfg),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            cwd=str(Path(cfg["llama_server_path"]).resolve().parent),
            shell=False,
            **kwargs,
        )
    except OSError as exc:
        log_handle.close()
        raise ApiError(
            500,
            f"Could not start llama-server ({cfg['llama_server_path']}): "
            f"{exc}. Check the path and that the file is executable.",
        )
    with _state_lock:
        _process.update({
            "proc": proc, "state": "starting", "pid": proc.pid,
            "port": port, "started_at": now_iso(),
            "log_path": str(log_path), "log_handle": log_handle,
            "stderr_tail": None, "external": False,
            "reason": (
                f"llama-server started (PID {proc.pid}); waiting for it "
                f"to become healthy on http://127.0.0.1:{port} "
                f"(up to {_START_TIMEOUT:.0f} seconds while the model "
                "loads)."
            ),
        })
    req.ctx.set_setting("llamacpp_url", f"http://127.0.0.1:{port}")
    threading.Thread(target=_monitor_start, args=(proc, port),
                     daemon=True, name="llama-server-monitor").start()
    return {"server_process": _process_status(), "started": True,
            "external": False, "memory": admission}


def _terminate(proc) -> None:
    """Terminate ONLY this child: terminate, wait, then kill/taskkill."""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=_STOP_WAIT)
        return
    except subprocess.TimeoutExpired:
        pass
    if os.name == "nt":
        # Tree-kill only our own PID (guarded to Windows).
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=_STOP_WAIT)
    except subprocess.TimeoutExpired:
        pass


def stop_server(req=None):
    with _state_lock:
        _refresh_process_locked()
        proc = _process["proc"]
        was_external = _process["external"]
        port = _process["port"]
        if proc is None or proc.poll() is not None:
            _process.update({
                "proc": None, "state": "stopped", "pid": None,
                "external": False,
                "reason": (
                    "No llama-server started by this app is running, so "
                    "nothing was stopped."
                    + (" The externally started server on port "
                       f"{port} was left running." if was_external else "")
                ),
            })
            _close_log_locked()
            return {"server_process": _process_status(), "stopped": False}
        pid = proc.pid
        _process["state"] = "stopped"
        _process["reason"] = f"Stopping llama-server (PID {pid})…"
    _terminate(proc)
    with _state_lock:
        gone = proc.poll() is not None
        if _process["proc"] is proc:
            _process.update({
                "proc": None, "pid": None, "external": False,
                "state": "stopped" if gone else "failed",
                "reason": (
                    f"llama-server (PID {pid}) stopped."
                    if gone else
                    f"llama-server (PID {pid}) did not exit after "
                    "terminate/kill; check Task Manager / your process "
                    "list."
                ),
                "stderr_tail": _stderr_tail(_process["log_path"]),
            })
            _close_log_locked()
    return {"server_process": _process_status(), "stopped": gone}


def shutdown(ctx=None):
    """App-shutdown hook (called by the server): stop only our child."""
    try:
        stop_server()
    except Exception:
        pass


atexit.register(shutdown)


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


def _chat_payload(req, messages, stream: bool) -> dict:
    payload = {"model": "local", "messages": messages, "stream": stream}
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
    return payload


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

        payload = _chat_payload(req, messages, stream=False)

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


def _stream_token(frame: dict):
    """Token text from one llama.cpp streaming frame, or None.

    Handles /v1/chat/completions deltas (what chat() uses) and the
    /completion shape ({"content": "..."}) defensively.
    """
    try:
        delta = frame["choices"][0].get("delta") or {}
        content = delta.get("content")
        if isinstance(content, str):
            return content
        message = frame["choices"][0].get("message") or {}
        if isinstance(message.get("content"), str):
            return message["content"]
    except (KeyError, IndexError, TypeError, AttributeError):
        pass
    if isinstance(frame.get("content"), str):
        return frame["content"]
    return None


def chat_stream(req):
    """Streaming chat: returns a StreamResult of token strings.

    Same gates as chat() (loopback URL, one heavy job, reachable probe,
    honest memory admission) run synchronously first, so those failures
    are ordinary JSON errors. Upstream failures after streaming begins
    are yielded as an honest ``{"error": ...}`` frame. A successful
    stream ends with ``{"done": True, "history_id": ...}`` and is saved
    to history; a cancelled stream (client disconnect / iterator close)
    releases the heavy-job lock and closes the upstream connection, and
    the partial reply is not saved.
    """
    messages = _validate_messages(req.body.get("messages"))
    cfg = _config(req.ctx)
    url = validate_loopback_url(cfg["llamacpp_url"])
    payload = _chat_payload(req, messages, stream=True)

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
    except Exception:
        req.ctx.heavy_job.release()
        raise

    ctx = req.ctx

    def generate():
        reply_parts = []
        resp = None
        try:
            request = urllib.request.Request(
                url + "/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Accept": "text/event-stream"},
                method="POST",
            )
            try:
                resp = urllib.request.urlopen(request, timeout=_CHAT_TIMEOUT)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read(2048).decode("utf-8", "replace")
                except Exception:
                    pass
                yield {"error": f"llama.cpp returned HTTP {exc.code}. "
                                f"{detail.strip()[:300]}"}
                return
            except Exception as exc:
                yield {"error": f"Local AI unavailable: streaming chat "
                                f"request to {url} failed ({exc}). "
                                "Deterministic features of the app are "
                                "unaffected."}
                return
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    frame = json.loads(data)
                except ValueError:
                    continue
                if isinstance(frame, dict) and frame.get("error"):
                    err = frame["error"]
                    yield {"error": err.get("message", str(err))
                           if isinstance(err, dict) else str(err)}
                    return
                token = _stream_token(frame) if isinstance(frame, dict) else None
                if token:
                    reply_parts.append(token)
                    yield token
            reply = "".join(reply_parts)
            entry_id = new_id()
            with ctx.write(NAME) as conn:
                conn.execute(
                    "INSERT INTO chat_history"
                    "(id,messages,reply,model_label,created_at)"
                    " VALUES(?,?,?,?,?)",
                    (entry_id, json.dumps(messages), reply,
                     cfg["model_label"], now_iso()),
                )
            yield {"done": True, "reply": reply, "history_id": entry_id,
                   "model_label": cfg["model_label"]}
        except GeneratorExit:
            raise  # client cancelled; finally below cleans up
        except Exception as exc:
            yield {"error": f"Streaming chat failed: {exc}"}
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            ctx.heavy_job.release()

    return StreamResult(generate())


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
        ("POST", "/api/local-ai/discover", discover),
        ("GET", "/api/local-ai/server/status", server_status),
        ("POST", "/api/local-ai/server/start", start_server),
        ("POST", "/api/local-ai/server/stop", stop_server),
        ("POST", "/api/local-ai/chat", chat),
        ("POST", "/api/local-ai/chat/stream", chat_stream),
        ("GET", "/api/local-ai/history", history),
        ("DELETE", "/api/local-ai/history", clear_history),
        ("POST", "/api/local-ai/history/clear", clear_history),
    ]
