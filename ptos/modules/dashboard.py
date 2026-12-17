"""Unified dashboard summary: module inventory + local data footprint."""
from __future__ import annotations

from .. import __version__

NAME = "dashboard"


def init(ctx):
    pass


def summary(req):
    ctx = req.ctx
    databases = []
    total = 0
    for path in sorted(ctx.data_dir.glob("*.db")):
        size = path.stat().st_size
        total += size
        databases.append({"name": path.stem, "bytes": size})
    return {
        "app": "Personal Tools OS",
        "version": __version__,
        "offline_first": True,
        "databases": databases,
        "total_data_bytes": total,
        "heavy_job_running": ctx.heavy_job.locked(),
    }


def routes():
    return [("GET", "/api/dashboard", summary)]
