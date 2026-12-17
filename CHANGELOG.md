# Changelog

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
