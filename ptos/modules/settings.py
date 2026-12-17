"""Settings: allowlisted persisted preferences + honest resource report.

Values live in core.db via ctx.get_setting/set_setting (SPEC contract).
Only allowlisted keys can be written, every value is validated before any
of them is applied (no partial writes), and the llama.cpp URL must be
loopback-only: the model is a local process, never a remote service.
"""
from __future__ import annotations

import ctypes
import platform
import shutil
from pathlib import Path
from urllib.parse import urlparse

from ..core import ApiError

NAME = "settings"

DEFAULTS = {
    "theme": "system",            # light | dark | system
    "language": "en",             # en | ar
    "llamacpp_url": "http://127.0.0.1:8080",
    "model_label": "",
    "model_ram_gb": None,
    "automation_hourly_cap": 60,
}

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def init(ctx):
    # Settings persist in core.db; touching it creates the table lazily.
    ctx.get_setting("theme", DEFAULTS["theme"])


# -- validation ------------------------------------------------------------

def _validate(key, value):
    """Return the normalised value or raise ApiError(400)."""
    if key == "theme":
        if value not in ("light", "dark", "system"):
            raise ApiError(400, "theme must be one of: light, dark, system.")
        return value
    if key == "language":
        if value not in ("en", "ar"):
            raise ApiError(400, "language must be one of: en, ar.")
        return value
    if key == "llamacpp_url":
        if value is None or value == "":
            return ""
        if not isinstance(value, str) or len(value) > 300:
            raise ApiError(400, "llamacpp_url must be a short URL string.")
        parsed = urlparse(value.strip())
        if parsed.scheme not in ("http", "https"):
            raise ApiError(400, "llamacpp_url must use http or https.")
        if (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
            raise ApiError(
                400,
                "llamacpp_url must be loopback-only "
                "(127.0.0.1, localhost or ::1); remote model servers are not allowed.",
            )
        if parsed.username or parsed.password:
            raise ApiError(400, "llamacpp_url must not contain credentials.")
        try:
            _ = parsed.port  # raises on a malformed port
        except ValueError:
            raise ApiError(400, "llamacpp_url has an invalid port.")
        if parsed.query or parsed.fragment:
            raise ApiError(400, "llamacpp_url must not contain a query or fragment.")
        return value.strip().rstrip("/")
    if key == "model_label":
        if not isinstance(value, str) or len(value) > 200:
            raise ApiError(400, "model_label must be a string of at most 200 characters.")
        return value.strip()
    if key == "model_ram_gb":
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ApiError(400, "model_ram_gb must be a number (gigabytes) or null.")
        if not (0 < float(value) <= 1024):
            raise ApiError(400, "model_ram_gb must be greater than 0 and at most 1024.")
        return float(value)
    if key == "automation_hourly_cap":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ApiError(400, "automation_hourly_cap must be an integer.")
        if not (1 <= value <= 10000):
            raise ApiError(400, "automation_hourly_cap must be between 1 and 10000.")
        return value
    raise ApiError(400, f"Unknown setting: {key}. Allowed: {', '.join(sorted(DEFAULTS))}.")


def get_all(ctx) -> dict:
    return {key: ctx.get_setting(key, default) for key, default in DEFAULTS.items()}


# -- handlers ---------------------------------------------------------------

def get_settings(req):
    return {"settings": get_all(req.ctx), "allowed_keys": sorted(DEFAULTS)}


def put_settings(req):
    body = req.body or {}
    updates = body.get("settings") if isinstance(body.get("settings"), dict) else body
    if not isinstance(updates, dict) or not updates:
        raise ApiError(400, "Provide at least one setting to update.")
    # Validate everything first: a bad key/value must not leave a partial write.
    normalised = {key: _validate(key, value) for key, value in updates.items()}
    for key, value in normalised.items():
        req.ctx.set_setting(key, value)
    return {"settings": get_all(req.ctx), "updated": sorted(normalised)}


def _ram_linux():
    info = {}
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            info[name.strip()] = int(parts[0]) * 1024  # kB -> bytes
    total = info.get("MemTotal")
    free = info.get("MemAvailable", info.get("MemFree"))
    if total is None:
        return None
    return {"total_bytes": total, "free_bytes": free, "source": "/proc/meminfo"}


def _ram_windows():
    class MemoryStatusEx(ctypes.Structure):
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

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(MemoryStatusEx)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return {
        "total_bytes": int(status.ullTotalPhys),
        "free_bytes": int(status.ullAvailPhys),
        "source": "GlobalMemoryStatusEx",
    }


def _ram():
    """Real numbers or honest nulls — never invented."""
    try:
        system = platform.system()
        if system == "Linux":
            return _ram_linux()
        if system == "Windows":
            return _ram_windows()
    except Exception:
        return None
    return None


def get_resources(req):
    ctx = req.ctx
    databases = []
    total_db = 0
    for path in sorted(ctx.data_dir.glob("*.db")):
        size = path.stat().st_size
        total_db += size
        databases.append({"name": path.stem, "file": path.name, "bytes": size})
    backups_dir = ctx.data_dir / "backups"
    backup_files = sorted(backups_dir.glob("*.zip")) if backups_dir.is_dir() else []
    try:
        disk = shutil.disk_usage(ctx.data_dir)
        disk_info = {"total_bytes": disk.total, "free_bytes": disk.free}
    except OSError:
        disk_info = {"total_bytes": None, "free_bytes": None}
    ram = _ram()
    return {
        "platform": platform.system(),
        "ram_total_bytes": ram["total_bytes"] if ram else None,
        "ram_free_bytes": ram["free_bytes"] if ram else None,
        "ram_source": ram["source"] if ram else None,
        "data_dir": str(ctx.data_dir),
        "databases": databases,
        "total_db_bytes": total_db,
        "backups": {
            "count": len(backup_files),
            "bytes": sum(p.stat().st_size for p in backup_files),
        },
        "disk": disk_info,
        "heavy_job_running": ctx.heavy_job.locked(),
    }


def routes():
    return [
        ("GET", "/api/settings", get_settings),
        ("PUT", "/api/settings", put_settings),
        # POST alias: the frontend api helper exposes get/post/del only.
        ("POST", "/api/settings", put_settings),
        ("GET", "/api/settings/resources", get_resources),
    ]
