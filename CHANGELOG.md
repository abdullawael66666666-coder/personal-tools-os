# Changelog

## 1.1.0 — "add everything" (2026-12-17)

### Added
- **Local AI auto-start**: settings for llama-server executable + GGUF
  model paths, context size, threads, port; bounded auto-discovery scan
  (app/sibling/models folders, `~/models`, and on Windows
  `D:\Tools\DPersonal-Tools-OS`) with one-click select; Start/Stop from
  the Local AI screen spawning only the configured executable (argument
  list, no shell, loopback), PID tracking, health polling with honest
  starting/ready/failed states + stderr tail, memory-admission refusal
  with needed/free numbers, external-server detection (never stopped by
  us), cleanup on app shutdown. Nothing is downloaded.
- **Streaming local-AI chat**: SSE endpoint + incremental UI rendering,
  Cancel button, automatic non-streaming fallback.
- **Personal Life OS**: tasks (due/priority/overdue), habits with
  check-ins, streaks and weekly targets, journal with mood + search,
  goals with progress, summary header. EN/AR.
- **Document Studio**: LibreOffice headless conversion (docx/odt/rtf/…
  → pdf/txt) with isolated profile, timeout, output verification and
  honest unavailable state; PDF per-page markers + page count, scanned
  PDFs reported as no-text (no OCR); medical `document_id` lecture
  sources are now searchable with citations, missing ones reported.
- **Workflow import**: strict validation with all problems listed,
  lands disabled + needs-review, variable/secret values never imported,
  explicit approval before enable, round-trip tested.
- **Privacy Vault (Sitr)**: local sanitize/restore screen —
  pseudonymize/redact/mask/hash, Luhn/IBAN/Egyptian-ID-validated
  detectors, custom terms/allowlist, encrypted reversible vault.
- **Launcher fix**: `Start.bat` opens the browser, keeps its window,
  explains itself and pauses on exit; busy port 8765 now prints a clear
  message; startup line flushes immediately.
- 176 tests (was 104), all passing on Linux; 157 API routes.

### Still not verified
- Windows execution (`Start.bat`, `llama-server.exe` spawn/taskkill,
  LibreOffice Windows paths, RAM probe), real Qwen behaviour, full
  browser click-through, PDF path with `pypdf` installed.

## 1.0.0 — Muse fresh build (2026-12-17)

Fresh implementation of Personal Tools OS written from scratch by Muse at
the owner's request; same project identity/scope, no code carried over from
the owner's v0.18.x tree.

### Added
- Core: loopback-only stdlib server, CSRF, per-module SQLite, settings,
  one-heavy-job lock, dashboard summary (120 API routes total).
- Medical Study Studio: lectures, immediately-persisted source attach,
  headings/marks, source-only extractive explain with citations,
  flashcards (SM-2-lite), mind maps, exam tutor with snapshots and
  shuffle-safe answers, analytics with distinct-item readiness gate.
- Document Intelligence: txt/md/csv/json/html/docx import + extraction,
  optional pypdf PDF text, dedupe, search, export; honest no-text warnings.
- Knowledge Engine: scoped collections, pending-until-approved notes,
  scope-isolated source-only ask with citations.
- Data Extraction: pending-by-default records, bounded regex extraction,
  formula-guarded CSV export.
- Prompt Studio + external-AI bridge: templates, URL/quote-safe optimizer,
  prepare/copy/import/validate/approve with `allow_outside` bypass blocked.
- Local AI: loopback-only llama.cpp status/chat, memory-admission refusal
  with needed/free numbers, heavy-job busy refusal, chat history.
- Automation: allowlisted actions only (no shell), approval gates,
  origin-chain depth budget + hourly caps + self-trigger block,
  export without variable values, honest partial-failure runs.
- Backup/restore: manifest+checksums, archive allowlist (rejects
  WAL/journal/tmp/extra/traversal), restore journal with crash rollback,
  post-restore quarantine (automations disabled, queued runs parked,
  approvals cleared) with exact counts.
- Frontend: grouped collapsible sidebar, dark/light, EN/AR RTL toggle,
  dashboard landing, responsive, vanilla/no CDN.
- 104 tests, all passing on Linux.

### Deferred / merged (honest)
- Personal Life OS deferred (planned-only upstream too).
- Document Studio merged into Document Intelligence; no Office automation.
- Active Recall / Exam / Analytics / Mind Map inside Medical Study Studio.
- Windows, real-model, and browser click-through verification pending
  owner's local check.
