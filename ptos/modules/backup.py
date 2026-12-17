"""Backup / restore with archive allowlist and restore quarantine.

Safety design (audit A-01 lesson): a restored database must never silently
resume automation. Restore therefore
  1. validates the archive against an allowlist — entries are exactly
     manifest.json plus the manifest-listed module *.db files; extra
     entries, *-wal / *-journal, tmp paths and path traversal are rejected
     with reasons before anything is touched;
  2. stages to a temp dir and verifies every SHA-256 + SQLite integrity;
  3. writes a journal file BEFORE swapping, keeps pre-restore copies, so a
     crash mid-restore is detectable (and rolled back) on next init;
  4. after the swap, QUARANTINES automation: all workflows disabled,
     queued/pending runs parked as needs_review, pending approvals cleared,
     and reports exactly what was quarantined.
Backup creation checkpoints WAL first and archives only *.db files —
never -wal/-journal/tmp sidecars.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..core import ApiError, new_id, now_iso

NAME = "backup"

_MANIFEST = "manifest.json"
_DB_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*\.db$")
_BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_ARCHIVE_BYTES = 4 * 1024 * 1024 * 1024
_JOURNAL_NAME = "restore-journal.json"
_STATUS_NAME = "restore-status.json"


def _backups_dir(ctx) -> Path:
    path = ctx.data_dir / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def init(ctx):
    _backups_dir(ctx)
    recover_if_needed(ctx)


# -- journal / recovery -------------------------------------------------------

def _journal_path(ctx) -> Path:
    return ctx.data_dir / _JOURNAL_NAME


def _write_json_atomic(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_journal(ctx):
    path = _journal_path(ctx)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"phase": "unreadable", "error": "Restore journal exists but cannot be parsed."}


def _record_status(ctx, status: dict) -> None:
    try:
        _write_json_atomic(ctx.data_dir / _STATUS_NAME, status)
    except OSError:
        pass


def _last_status(ctx):
    path = ctx.data_dir / _STATUS_NAME
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def _rollback(ctx, journal) -> list[str]:
    """Restore pre-restore copies over swapped DBs. Returns problems."""
    problems = []
    pre_dir = ctx.data_dir / "pre-restore" / str(journal.get("pre_restore_id", ""))
    ctx.close()  # drop cached connections before replacing files under them
    for name in journal.get("files", []):
        if not _DB_NAME_RE.match(name):
            problems.append(f"journal lists unsafe file name {name!r}; skipped")
            continue
        source = pre_dir / name
        target = ctx.data_dir / name
        try:
            if source.is_file():
                shutil.copyfile(source, target)
            elif name in journal.get("absent_before", []):
                target.unlink(missing_ok=True)
            else:
                problems.append(f"no pre-restore copy for {name}")
                continue
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(target) + suffix).unlink(missing_ok=True)
        except OSError as exc:
            problems.append(f"could not roll back {name}: {exc}")
    return problems


def recover_if_needed(ctx) -> dict | None:
    """On init: a leftover journal means a restore crashed mid-flight."""
    journal = _read_journal(ctx)
    if journal is None:
        return None
    phase = journal.get("phase")
    if phase in ("prepared", "complete"):
        # Swap never started (or fully finished): current DBs are authoritative.
        _journal_path(ctx).unlink(missing_ok=True)
        status = {"state": "aborted_before_swap" if phase == "prepared" else "completed",
                  "backup_id": journal.get("backup_id"), "recovered_at": now_iso(),
                  "detail": f"Restore journal in phase '{phase}' cleared; no rollback needed."}
        _record_status(ctx, status)
        return status
    if phase in ("swapping", "swapped", "quarantine"):
        problems = _rollback(ctx, journal)
        if problems:
            status = {"state": "recovery_failed", "backup_id": journal.get("backup_id"),
                      "recovered_at": now_iso(), "problems": problems,
                      "detail": "Crash during restore detected; rollback incomplete. "
                                "Journal kept for inspection; pre-restore copies remain "
                                "under pre-restore/."}
            _record_status(ctx, status)
            return status  # journal deliberately kept: state is not clean
        _journal_path(ctx).unlink(missing_ok=True)
        status = {"state": "rolled_back", "backup_id": journal.get("backup_id"),
                  "recovered_at": now_iso(),
                  "detail": "Crash during restore detected on startup; pre-restore "
                            "database copies were restored."}
        _record_status(ctx, status)
        return status
    status = {"state": "journal_unreadable", "recovered_at": now_iso(),
              "detail": "A restore journal exists in an unknown state; it was kept "
                        "untouched. Inspect restore-journal.json before restoring."}
    _record_status(ctx, status)
    return status


# -- create ---------------------------------------------------------------------

def _checkpoint(ctx, db_path: Path) -> None:
    conn = ctx.db(db_path.stem)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def create_backup(ctx) -> dict:
    if _read_journal(ctx) is not None:
        raise ApiError(409, "A restore journal is present; resolve the interrupted "
                            "restore before creating a backup.")
    backups = _backups_dir(ctx)
    db_files = sorted(p for p in ctx.data_dir.glob("*.db") if _DB_NAME_RE.match(p.name))
    if not db_files:
        raise ApiError(400, "No module databases exist yet; nothing to back up.")
    entries = []
    payloads = {}
    for path in db_files:
        _checkpoint(ctx, path)  # fold WAL into the .db before archiving it
        data = path.read_bytes()
        payloads[path.name] = data
        entries.append({"name": path.name,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "bytes": len(data)})
    created = now_iso()
    manifest = {"created": created, "app_version": __version__,
                "format": "ptos-backup-1", "files": entries}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_id = f"backup-{stamp}-{new_id()[:8]}"
    final = backups / f"{backup_id}.zip"
    tmp = backups / f".{backup_id}.zip.tmp"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(_MANIFEST, json.dumps(manifest, indent=2))
            for entry in entries:
                zf.writestr(entry["name"], payloads[entry["name"]])
        os.replace(tmp, final)
    finally:
        tmp.unlink(missing_ok=True)
    return {"id": backup_id, "file": final.name, "created": created,
            "app_version": __version__, "files": entries,
            "bytes": final.stat().st_size}


# -- validation -------------------------------------------------------------------

def _entry_problems(name: str) -> list[str]:
    problems = []
    if name.startswith("/") or name.startswith("\\") or re.match(r"^[A-Za-z]:", name):
        problems.append(f"absolute path entry rejected: {name!r}")
    if ".." in Path(name.replace("\\", "/")).parts:
        problems.append(f"path traversal entry rejected: {name!r}")
    if "/" in name or "\\" in name:
        problems.append(f"nested path entry rejected (flat archive only): {name!r}")
    lowered = name.lower()
    if lowered.endswith(("-wal", "-journal", "-shm")) or lowered.endswith(".db-wal") \
            or lowered.endswith(".db-journal") or lowered.endswith(".db-shm"):
        problems.append(f"SQLite sidecar entry rejected: {name!r}")
    if lowered.endswith(".tmp") or "/tmp" in lowered or lowered.startswith("tmp"):
        problems.append(f"temporary path entry rejected: {name!r}")
    return problems


def validate_archive(path: Path):
    """Return (manifest|None, reasons[]). Empty reasons == allowlist-clean."""
    reasons: list[str] = []
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        return None, [f"not a readable zip archive: {exc}"]
    with zf:
        infos = zf.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            reasons.append("archive contains duplicate entries")
        if sum(info.file_size for info in infos) > _MAX_ARCHIVE_BYTES:
            reasons.append("archive uncompressed size exceeds the 4 GiB safety cap")
        for info in infos:
            reasons.extend(_entry_problems(info.filename))
            if info.is_dir():
                reasons.append(f"directory entry rejected: {info.filename!r}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                reasons.append(f"symlink entry rejected: {info.filename!r}")
        if _MANIFEST not in names:
            reasons.append("manifest.json is missing")
            return None, reasons
        try:
            manifest = json.loads(zf.read(_MANIFEST).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, KeyError) as exc:
            return None, reasons + [f"manifest.json is not valid JSON: {exc}"]
        files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(files, list) or not files:
            return None, reasons + ["manifest.json has no files list"]
        listed = []
        for entry in files:
            if not isinstance(entry, dict):
                reasons.append("manifest file entry is not an object")
                continue
            name = entry.get("name", "")
            if not isinstance(name, str) or not _DB_NAME_RE.match(name):
                reasons.append(f"manifest lists a non-module-db name: {name!r}")
                continue
            if not _SHA_RE.match(str(entry.get("sha256", ""))):
                reasons.append(f"manifest sha256 for {name} is malformed")
            if not isinstance(entry.get("bytes"), int) or entry["bytes"] < 0:
                reasons.append(f"manifest byte count for {name} is malformed")
            listed.append(name)
        if len(listed) != len(set(listed)):
            reasons.append("manifest lists the same database twice")
        expected = {_MANIFEST, *listed}
        for name in names:
            if name not in expected:
                reasons.append(f"extra entry not in manifest allowlist: {name!r}")
        for name in listed:
            if name not in names:
                reasons.append(f"manifest-listed database missing from archive: {name}")
        # Checksum + size verification against the actual entry bytes.
        by_name = {info.filename: info for info in infos}
        for entry in files:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if name not in by_name or not _DB_NAME_RE.match(str(name)):
                continue
            digest, size = hashlib.sha256(), 0
            with zf.open(name) as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
                    size += len(chunk)
            if size != entry.get("bytes"):
                reasons.append(
                    f"size mismatch for {name}: manifest {entry.get('bytes')} bytes, "
                    f"archive {size} bytes")
            if digest.hexdigest() != entry.get("sha256"):
                reasons.append(f"checksum mismatch for {name}: contents do not match "
                               "the manifest SHA-256")
    return manifest, reasons


def _quarantine_counts_from_db(db_path: Path) -> dict:
    counts = {"workflows_to_disable": 0, "runs_to_park": 0,
              "pending_approvals_to_clear": 0, "source": "archive"}
    if not db_path.is_file():
        counts["source"] = "none"
        return counts
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "workflows" in tables:
            counts["workflows_to_disable"] = conn.execute(
                "SELECT COUNT(*) FROM workflows WHERE enabled=1").fetchone()[0]
        if "runs" in tables:
            counts["runs_to_park"] = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE status IN"
                " ('queued','pending','pending_approval','running')").fetchone()[0]
            counts["pending_approvals_to_clear"] = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE status='pending_approval'"
            ).fetchone()[0]
    except sqlite3.Error:
        counts["source"] = "unreadable"
    finally:
        conn.close()
    return counts


def _preview_counts(ctx, path: Path, manifest) -> dict:
    listed = [f["name"] for f in manifest["files"]]
    if "automation.db" in listed:
        with tempfile.TemporaryDirectory(prefix="ptos-preview-") as tmp:
            target = Path(tmp) / "automation.db"
            with zipfile.ZipFile(path) as zf:
                target.write_bytes(zf.read("automation.db"))
            return _quarantine_counts_from_db(target)
    counts = _quarantine_counts_from_db(ctx.data_dir / "automation.db")
    counts["source"] = ("current (archive has no automation.db; current automations "
                        "are still quarantined after restore)")
    return counts


# -- quarantine ---------------------------------------------------------------------

_AUTOMATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, steps_json TEXT NOT NULL,
    variables_json TEXT NOT NULL DEFAULT '{}',
    requires_approval INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1, trigger_event TEXT,
    created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, workflow_name TEXT NOT NULL,
    status TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'manual',
    depth INTEGER NOT NULL DEFAULT 0, chain_json TEXT NOT NULL DEFAULT '[]',
    step_results_json TEXT NOT NULL DEFAULT '[]', error TEXT, reason TEXT,
    created TEXT NOT NULL, started TEXT, finished TEXT
);
"""


def quarantine_automation(ctx) -> dict:
    """Disable every workflow and park in-flight runs. Returns exact counts."""
    with ctx.write("automation") as conn:
        conn.executescript(_AUTOMATION_SCHEMA)
        disabled = conn.execute(
            "SELECT COUNT(*) FROM workflows WHERE enabled=1").fetchone()[0]
        pending_approvals = conn.execute(
            "SELECT COUNT(*) FROM runs WHERE status='pending_approval'").fetchone()[0]
        parked = conn.execute(
            "SELECT COUNT(*) FROM runs WHERE status IN"
            " ('queued','pending','pending_approval','running')").fetchone()[0]
        conn.execute("UPDATE workflows SET enabled=0 WHERE enabled=1")
        conn.execute(
            "UPDATE runs SET status='needs_review',"
            " reason='Parked by restore quarantine; review before re-running.'"
            " WHERE status IN ('queued','pending','pending_approval','running')")
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        approvals_table_cleared = 0
        if "approvals" in tables:  # foreign/older schema safety
            approvals_table_cleared = conn.execute(
                "SELECT COUNT(*) FROM approvals").fetchone()[0]
            conn.execute("DELETE FROM approvals")
    return {"workflows_disabled": disabled, "runs_parked_needs_review": parked,
            "pending_approvals_cleared": pending_approvals,
            "approvals_table_rows_cleared": approvals_table_cleared}


# -- restore --------------------------------------------------------------------------

def _resolve_backup(ctx, backup_id: str) -> Path:
    if not _BACKUP_ID_RE.match(backup_id or ""):
        raise ApiError(400, "Invalid backup id.")
    path = _backups_dir(ctx) / f"{backup_id}.zip"
    if not path.is_file():
        raise ApiError(404, "Backup not found.")
    return path


def preview_restore(ctx, backup_id: str):
    path = _resolve_backup(ctx, backup_id)
    manifest, reasons = validate_archive(path)
    if reasons:
        return 400, {"error": "Backup archive failed allowlist validation; "
                              "restore is refused.", "valid": False,
                     "reasons": reasons, "backup_id": backup_id}
    return {"valid": True, "backup_id": backup_id,
            "created": manifest.get("created"),
            "app_version": manifest.get("app_version"),
            "files": manifest["files"],
            "quarantine": _preview_counts(ctx, path, manifest),
            "warning": "Restore replaces the listed module databases. Afterwards "
                       "ALL automations are quarantined: workflows disabled, "
                       "queued/pending runs parked as needs_review, pending "
                       "approvals cleared. Pre-restore copies are kept."}


def restore_backup(ctx, backup_id: str) -> dict:
    path = _resolve_backup(ctx, backup_id)
    if _read_journal(ctx) is not None:
        raise ApiError(409, "A restore journal is already present; an earlier "
                            "restore may have been interrupted. See backup list status.")
    manifest, reasons = validate_archive(path)
    if reasons:
        raise ApiError(400, "Backup archive failed allowlist validation: "
                            + "; ".join(reasons))
    listed = [entry["name"] for entry in manifest["files"]]
    staging = Path(tempfile.mkdtemp(prefix=".restore-staging-", dir=ctx.data_dir))
    pre_restore_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{new_id()[:8]}"
    pre_dir = ctx.data_dir / "pre-restore" / pre_restore_id
    journal = {"backup_id": backup_id, "phase": "prepared", "started": now_iso(),
               "files": listed, "pre_restore_id": pre_restore_id, "absent_before": []}
    swapped = False
    try:
        # Stage + verify integrity before touching live databases.
        with zipfile.ZipFile(path) as zf:
            for entry in manifest["files"]:
                data = zf.read(entry["name"])
                if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                    raise ApiError(400, f"Checksum mismatch for {entry['name']} "
                                        "during staging; restore aborted.")
                (staging / entry["name"]).write_bytes(data)
        for name in listed:
            conn = sqlite3.connect(f"file:{staging / name}?mode=ro", uri=True)
            try:
                verdict = conn.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                conn.close()
            if verdict != "ok":
                raise ApiError(400, f"{name} failed SQLite integrity_check "
                                    f"({verdict}); restore aborted.")
        # Journal BEFORE the swap; then pre-restore copies; then swap.
        _write_json_atomic(_journal_path(ctx), journal)
        pre_dir.mkdir(parents=True, exist_ok=True)
        for name in listed:
            current = ctx.data_dir / name
            if current.is_file():
                _checkpoint(ctx, current)
                shutil.copyfile(current, pre_dir / name)
            else:
                journal["absent_before"].append(name)
        journal["phase"] = "swapping"
        _write_json_atomic(_journal_path(ctx), journal)
        ctx.close()  # no cached connection may point at a replaced file
        for name in listed:
            target = ctx.data_dir / name
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(target) + suffix).unlink(missing_ok=True)
            os.replace(staging / name, target)
            swapped = True
        journal["phase"] = "quarantine"
        _write_json_atomic(_journal_path(ctx), journal)
        quarantine = quarantine_automation(ctx)
        journal["phase"] = "complete"
        _write_json_atomic(_journal_path(ctx), journal)
        _journal_path(ctx).unlink(missing_ok=True)
        report = {"restored": True, "backup_id": backup_id,
                  "created": manifest.get("created"),
                  "app_version": manifest.get("app_version"),
                  "files_restored": listed,
                  "pre_restore_copies": f"pre-restore/{pre_restore_id}",
                  "quarantine": quarantine, "finished": now_iso()}
        _record_status(ctx, {"state": "completed", "backup_id": backup_id,
                             "recovered_at": report["finished"],
                             "quarantine": quarantine})
        return report
    except Exception as exc:
        if swapped:
            problems = _rollback(ctx, journal)
            if problems:
                # Keep the journal: next init retries/reports the recovery.
                raise ApiError(500, f"Restore failed ({exc}) and rollback was "
                                    f"incomplete: {'; '.join(problems)}. "
                                    "Journal kept; pre-restore copies preserved.")
            _journal_path(ctx).unlink(missing_ok=True)
            _record_status(ctx, {"state": "rolled_back", "backup_id": backup_id,
                                 "recovered_at": now_iso(),
                                 "detail": f"Restore failed ({exc}); rolled back."})
            raise ApiError(500, f"Restore failed and was rolled back: {exc}")
        _journal_path(ctx).unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# -- handlers ---------------------------------------------------------------------------

def list_backups(req):
    ctx = req.ctx
    items = []
    for path in sorted(_backups_dir(ctx).glob("*.zip"), reverse=True):
        manifest, reasons = validate_archive(path)
        items.append({
            "id": path.stem, "file": path.name, "bytes": path.stat().st_size,
            "valid": not reasons, "reasons": reasons,
            "created": manifest.get("created") if manifest else None,
            "app_version": manifest.get("app_version") if manifest else None,
            "files": manifest.get("files", []) if manifest else [],
        })
    journal = _read_journal(ctx)
    return {"backups": items,
            "restore_journal": journal,
            "last_restore_status": _last_status(ctx)}


def create(req):
    return 201, create_backup(req.ctx)


def preview(req):
    return preview_restore(req.ctx, req.params["id"])


def restore(req):
    if not (req.body or {}).get("confirm"):
        raise ApiError(400, "Restore requires {\"confirm\": true} after previewing "
                            "the quarantine warning.")
    return restore_backup(req.ctx, req.params["id"])


def delete_backup(req):
    path = _resolve_backup(req.ctx, req.params["id"])
    path.unlink()
    return {"deleted": req.params["id"]}


def routes():
    return [
        ("GET", "/api/backup", list_backups),
        ("POST", "/api/backup", create),
        ("GET", "/api/backup/{id}/preview", preview),
        ("POST", "/api/backup/{id}/preview", preview),
        ("POST", "/api/backup/{id}/restore", restore),
        ("DELETE", "/api/backup/{id}", delete_backup),
    ]
