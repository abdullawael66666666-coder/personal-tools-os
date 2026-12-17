# Personal Tools OS — Muse fresh build: internal contract

Fresh implementation written by Muse. Reference material (audit docs, module list)
informed scope only; no source copied from the owner's v0.18.0 tree.

## Stack
- Python >=3.11 stdlib only. No runtime dependencies. Optional `pdf` extra (`pypdf` + `cryptography`) for PDF Studio/text/AES-256 encryption.
- Vanilla JS/CSS frontend, no CDN/fonts/frameworks. Loopback-only server.
- SQLite, one database file per module under `<data_dir>/<module>.db`.
- Offline-first; local llama.cpp optional over loopback; model never bundled/downloaded.
- No OCR. Removed modules stay removed. No unrestricted shell anywhere.

## Backend contract (ptos/core.py, ptos/server.py — coordinator-owned)
- Module = file `ptos/modules/<name>.py` exposing:
  - `NAME: str` (db file stem, kebab-case)
  - `init(ctx)` — create tables (idempotent)
  - `routes()` — list of `(method, pattern, handler)`
- Pattern segments `{name}` capture one path segment into `req.params`.
- `handler(req) -> (status:int, obj)` where obj is JSON-serialisable, or
  `obj` alone meaning 200. Raise `ApiError(status, message)` for errors;
  response body is `{"error": message}`. Never fake success: partial/failed
  work must surface counts and errors.
- `req`: `.ctx`, `.params`, `.query` (dict of str), `.body` (parsed JSON dict or {}),
  `.raw` (bytes), `.headers`.
- `ctx.db(name)` -> sqlite3 connection (Row factory, WAL, foreign_keys on),
  one cached connection per module per process, guarded by ctx lock for writes:
  use `with ctx.write(name) as conn:` for mutations (commits, rolls back on error).
- `ctx.data_dir: Path`, `ctx.settings` dict-like persisted in core.db.
- Helpers in core: `new_id()`, `now_iso()`, `require(body, field)`, `ApiError`.
- Server: binds 127.0.0.1 only, CSRF token via `GET /api/session`, POST/PUT/DELETE
  require `X-PTOS-CSRF` header, CSP/nosniff/no-referrer, 40MB body cap (base64 file payloads), no request
  body logging. `GET /api/health`, `GET /api/modules`, `GET /api/dashboard`.

## Frontend contract (web/ — shell coordinator/stream-owned)
- `web/index.html` shell: grouped collapsible sidebar, dark/light toggle,
  RTL toggle (EN/AR labels for shell), dashboard landing.
- Screens: `web/screens/<name>.js`, each calls
  `PTOS.registerScreen({id, title, titleAr, group, render(el, api)})`.
- `api.get(path)`, `api.post(path, body)`, `api.del(path)` — JSON, CSRF handled,
  throw Error with server message. `PTOS.h(tag, attrs, ...children)` DOM builder
  (textContent only, never innerHTML with user data), `PTOS.toast(msg, kind)`,
  `PTOS.esc` not needed if using h(). Loading/empty/error states required per screen.

## Safety lessons designed in (from audit)
- Restore quarantine: automations disabled + queued runs parked after restore;
  archive allowlist (only manifest-listed module DBs + settings; reject WAL/journal/tmp).
- Automation trigger chains: origin tagging + depth budget + per-hour cap; no shell action.
- Lecture source attach persists immediately on import/attach, not on a later Save.
- Question dedupe fingerprint includes correct answer; blank options rejected/remapped safely;
  importer reports truncation instead of silently capping.
- Workflow export strips variable values; import lands disabled +
  needs-review, values never imported. CSV export formula-guards cells.
- External-AI bridge: imported `allow_outside` flags from pasted JSON are ignored;
  source-only validation cannot be bypassed by the payload; human approve gate.
- Analytics: readiness needs distinct items; measured vs inferred labelled separately.
- Memory: honest admission message before model use; one heavy job at a time;
  deterministic features never require the model.

## Module map (original 13 -> this build)
active-recall, exam-simulator, learning-analytics, mind-map-studio -> inside
Medical Study Studio screens/APIs (flashcards, exam, analytics, mind map) but
separate route prefixes. document-studio merged into Document Intelligence
(+ LibreOffice headless conversion since 1.1.0). life-os: implemented
since 1.1.0 (tasks/habits/journal/goals). privacy (Sitr) added 1.1.0.
Others 1:1.

## v1.2.0 additions
- Vision: `docs/VISION_AR.md` is the owner's canonical Arabic vision
  (sections 1-21); README Vision section + About/Vision screen mirror it.
- `pdf_studio` module (screen `pdf`): pypdf-optional page operations,
  batch, encrypt/compress; honest 503 without the extra; outputs to
  `exports/`, originals untouched, no OCR.
- Documents conversion matrix is generated from the same plan the
  endpoint enforces; unavailable routes say why; no fidelity overclaims.
- Prompt Laboratory tables live in the existing prompt-studio DB;
  chains persist runs and pause honestly when local AI is unavailable.
- Medical extras derive mistakes idempotently from attempts; confidence
  calibration is measured-only; glossary/Feynman stay source-cited.
