# Personal Tools OS

An offline-first personal workstation for Windows: medical study, life organisation, documents,
knowledge, prompts, data extraction, privacy sanitising, automation and a
local AI assistant —
in one local web app that keeps working without cloud accounts, commercial
AI subscriptions, or an internet connection.

> **About this build.** This is Muse's fresh implementation of Personal
> Tools OS, written from scratch at the owner's request («انا عايزه هو هو
> بس انت اللي تعمله» — the same project, built by us). It replicates the
> project's identity, module scope and design rules; it is not a copy or a
> patch of the owner's earlier v0.18.x code, and no source files were
> carried over. Lessons from an independent audit of that earlier build
> (restore quarantine, trigger-loop budgets, no silent success, …) are
> designed in from the start.

## Quick start

Requires Python 3.11+. The core has **zero runtime dependencies**
(Python standard library only, vanilla JS frontend, no CDN/fonts).

- Windows: double-click `Start.bat` — it opens your browser at
  <http://127.0.0.1:8765> after a few seconds; keep its window open while
  you use the app (closing it stops the app). If the port is already in
  use, the window says so clearly instead of vanishing.
- Any OS: `python -m ptos serve` then open <http://127.0.0.1:8765>

The server binds **loopback only**. Data lives in
`~/.personal-tools-os/data/` (override with `--data DIR` or
`PTOS_DATA_DIR`), one SQLite database per module. Nothing leaves the
machine: no telemetry, no accounts, no uploads.

Optional PDF text extraction: `pip install "personal-tools-os[pdf]"`
(the `pypdf` extra). Without it, PDF import fails honestly with an
explanation instead of pretending.

## Modules

| Screen | What it does |
|---|---|
| Dashboard | Health, version, per-module data footprint, module launcher |
| Medical Study Studio | Lectures with **immediately persisted** source attach (incl. searchable document-library sources), headings/marks, source-only extractive explanations with citations, flashcards (SM-2-lite), mind maps, exam tutor, analytics |
| Personal Life OS | Tasks with due dates/priorities, habits with streaks and weekly targets, journal with mood + search, goals with progress |
| Document Intelligence + Studio | Import txt/md/csv/json/html/docx (+pdf with extra, per-page markers), extraction, dedupe, search, export; Office conversion (docx/odt/rtf/… → pdf/txt) via your local LibreOffice if installed, honest unavailable state otherwise |
| Knowledge Engine | Scoped collections; search/ask hard-isolated per scope; notes pending until human approval; source-only cited answers |
| Data Extraction | Datasets/records (imports always pending review), bounded regex extraction, formula-guarded CSV export |
| Prompt Studio | Templates with reported missing variables, URL/quote-safe optimizer, external-AI bridge (prepare → copy out → import → validate → human approve) |
| Privacy Vault (Sitr) | Sanitize sensitive text locally before sharing: pseudonymize/redact/mask/hash, encrypted reversible vault, custom terms/allowlist; detection is heuristic — always review |
| Local AI Assistant | Optional loopback llama.cpp with **auto-start**: point it at your existing llama-server + GGUF (auto-discovery scan or manual paths), Start/Stop from the screen, streaming chat with cancel, memory-admission refusal; deterministic features never need the model |
| Automation | Allowlisted workflow actions (no shell, ever), approval gates, trigger chain-depth/hourly caps, export without variable values, **import** with strict validation landing disabled + needs-review until you approve |
| Backup & Restore | Manifest+checksum archives, allowlist-validated restore, **quarantine**: automations disabled and queued runs parked after restore |
| Settings | Allowlisted settings, RAM/disk/data resource view |

Mapping to the original 13-module list: Active Recall, Exam Simulator,
Learning Analytics and Mind Map Studio live inside Medical Study Studio;
Document Studio lives inside Document Intelligence (conversion via local
LibreOffice, never touching your running Office); Personal Life OS is its
own module since v1.1.0. Removed modules (Research Command Center, Protocol
Builder, Reference Manager, Screening Studio, Smart PC Guardian, Duplicate
Intelligence, Safe File Organizer) stay removed. **No OCR** — scanned
documents are reported as having no extractable text.

## Design rules

- **Offline-first, low-RAM friendly** (built for a 2-core / ~7.4 GB
  machine): stdlib core, lazy everything, one heavy job at a time,
  honest memory-admission messages before any model use.
- **Local AI is optional**: point the Local AI screen at your existing
  llama.cpp install (discovery scan finds `llama-server` + `.gguf` files,
  e.g. under an existing project folder) and Start/Stop it from the app;
  it runs loopback-only as our own child process and is stopped on exit.
  The model/runtime are never bundled or downloaded by this app.
- **Manual external-AI bridge** preserved: prepare → copy → submit
  externally → import → validate → review → approve → save locally.
  A pasted payload cannot bypass source-only validation
  (`allow_outside` in imported JSON is ignored and warned about).
- **Source-only medical explanations** by default, extractive with
  citations; human review gates for generated/imported content.
- **No silent success**: partial imports, truncation, conflicts,
  blocked automation loops and failed steps are reported with counts
  and reasons.
- Exam attempts snapshot questions/options; option shuffling remaps the
  correct answer; later bank edits never change past attempts.
  Question dedupe includes the answer key. Analytics readiness requires
  ≥20 distinct items and labels measured vs inferred.

## Tests

```
python -m unittest discover -s tests
```

176 tests covering core/server (CSRF, routing), medical (attach
persistence, dedupe-with-answer, blank options, truncation reporting,
shuffle-safe grading, readiness gate), documents/knowledge/data (docx
extraction, scope isolation, CSV formula guard, regex safety),
prompt/local-AI (optimizer preservation, bridge bypass blocked, memory
admission, fake llama-server auto-start/stop, streaming), automation/backup
(loop protection, approval gates, workflow import, allowlist restore +
quarantine), life-os, privacy vault, document studio conversion, launcher,
and frontend static checks.

## Honest limitations / verification still needed

- Verified by Muse on Linux: full test suite, live server API flows.
- **Not yet verified**: Windows run (`Start.bat`, RAM probe via ctypes,
  `llama-server.exe` auto-start, LibreOffice Windows paths), real
  llama.cpp/Qwen behaviour, browser click-through of every screen,
  PDF extraction with `pypdf` installed, large real-world files.
- Office conversion needs LibreOffice installed locally; without it the
  screen says so honestly. Original uploads are not retained, so
  converting an already-imported document converts its extracted text
  (labelled as such); upload the file in the conversion panel for a
  faithful conversion. Converted files accumulate under `exports/`.
- Regex extraction safety is heuristic bounds, not a ReDoS proof.
- Backup list checksum-verifies every archive (honest, slower with huge DBs).
- Workflow import is one workflow at a time (each needs your review);
  secret detection on import is heuristic, but variable values are always
  stripped structurally.

## License

MIT — see `LICENSE`.
