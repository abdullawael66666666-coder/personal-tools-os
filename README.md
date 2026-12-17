# Personal Tools OS

An offline-first personal workstation for Windows: medical study, life organisation, documents,
knowledge, prompts, data extraction, privacy sanitising, automation and a
local AI assistant —
in one local web app that keeps working without cloud accounts, commercial
AI subscriptions, or an internet connection.

## Vision / الرؤية

<div dir="rtl" lang="ar">

> **Personal Tools OS هو مشروع لبناء بيئة عمل شخصية متكاملة، تجمع أدوات
> الإنتاجية، والذكاء الاصطناعي، والتعليم الطبي، وإدارة المستندات، والمعرفة
> الشخصية، وتحليل البيانات، والأتمتة، داخل برنامج واحد يعمل محلياً على
> الكمبيوتر، ويكون تحت السيطرة الكاملة لصاحبه.**
>
> إحنا مش بنبني برنامج يساعدك تعمل شغلك النهارده وبس. إحنا بنبني بيئة شغل
> شخصية تملكها إنت، وتجمع فيها خبرتك وأدواتك ومعرفتك وطريقة مذاكرتك،
> وتفضل تستفيد منها وتطورها لسنين، من غير ما تبقى مربوط بشركة أو اشتراك
> معين.

</div>

**Personal Tools OS is a modular, privacy-first, offline-first personal
intelligence and productivity ecosystem designed to integrate document
processing, prompt engineering, local and hybrid artificial intelligence,
medical education, knowledge management, structured data extraction, learning
analytics, and no-code automation into a unified, resource-aware personal
workspace.**

**Its primary objective is to provide a sustainable, user-controlled digital
environment that remains functional independently of commercial AI
subscriptions while progressively organizing the user's knowledge, learning
history, documents, and reusable workflows.**

Seven principles: Offline First · Privacy First · Hybrid Intelligence ·
Resource Awareness · Integrated Ecosystem · Human in Control · Long-Term
Independence. The full vision document (Arabic, sections 1–21: philosophy,
ecosystems, honest limitations, status, and what the project is *not*) is in
[docs/VISION_AR.md](docs/VISION_AR.md), and the app has an **About / Vision**
screen presenting it in English and Arabic.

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

Optional PDF support: `pip install "personal-tools-os[pdf]"`
(`pypdf` + `cryptography` for AES-256 PDF encryption). Without it, PDF
import and PDF Studio fail honestly with an explanation and the install
command instead of pretending; everything else still works.

## Modules

| Screen | What it does |
|---|---|
| Dashboard | Health, version, per-module data footprint, module launcher |
| Medical Study Studio | Lectures with **immediately persisted** source attach (incl. searchable document-library sources), headings/marks, source-only extractive explanations with citations, flashcards (SM-2-lite), mind maps, exam tutor with **confidence tracking + calibration**, analytics, **mistake notebook + teach-me-my-mistakes, cram mode, interleaved practice, glossary extraction (pending approval), Feynman scaffold, topic coverage** |
| Personal Life OS | Tasks with due dates/priorities, habits with streaks and weekly targets, journal with mood + search, goals with progress |
| Document Intelligence + Studio | Import txt/md/csv/json/html/docx (+pdf with extra, per-page markers), extraction, dedupe, search, export; **Universal conversion matrix** (37 routes, generated from what is actually available: LibreOffice within-family conversions, images→PDF in stdlib, PDF→images via `pdftoppm` if present, docx formatting presets standard/academic/compact/large-print) with per-route fidelity notes — never a 100%-fidelity claim |
| PDF Studio | Merge, split by ranges, extract/delete/reorder/rotate pages, extract text/images, encrypt/decrypt, compress with honest before/after sizes, batch queue with per-item results; outputs are new files under `exports/`, originals untouched; needs the `pdf` extra, honest 503 + install hint without it; **no OCR** |
| Knowledge Engine | Scoped collections; search/ask hard-isolated per scope; notes pending until human approval; source-only cited answers |
| Data Extraction | Datasets/records (imports always pending review), bounded regex extraction, formula-guarded CSV export |
| Prompt Studio + Laboratory | Templates with reported missing variables, URL/quote-safe optimizer, external-AI bridge (prepare → copy out → import → validate → human approve); **Laboratory**: version history + diff compare + restore, rule-based auditor (labelled heuristic), instruction blocks, master composer, prompt chains (manual/local-AI steps, approval gates, persisted runs), experiment tracking + compare, model profiles |
| Privacy Vault (Sitr) | Sanitize sensitive text locally before sharing: pseudonymize/redact/mask/hash, encrypted reversible vault, custom terms/allowlist; detection is heuristic — always review |
| Local AI Assistant | Optional loopback llama.cpp with **auto-start**: point it at your existing llama-server + GGUF (auto-discovery scan or manual paths), Start/Stop from the screen, streaming chat with cancel, memory-admission refusal; deterministic features never need the model |
| Automation | Allowlisted workflow actions (no shell, ever), approval gates, trigger chain-depth/hourly caps, export without variable values, **import** with strict validation landing disabled + needs-review until you approve |
| Backup & Restore | Manifest+checksum archives, allowlist-validated restore, **quarantine**: automations disabled and queued runs parked after restore |
| Settings | Allowlisted settings, RAM/disk/data resource view |
| About / Vision | The project definition, seven principles, ecosystem map, hybrid-AI flow, what it is **not**, and the final vision — EN/AR; full text in [docs/VISION_AR.md](docs/VISION_AR.md) |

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

240 tests covering core/server (CSRF, routing), medical (attach
persistence, dedupe-with-answer, blank options, truncation reporting,
shuffle-safe grading, readiness gate, mistake notebook, cram, interleaved
practice, confidence calibration, glossary, Feynman), documents/knowledge/
data (docx extraction, scope isolation, CSV formula guard, regex safety,
conversion matrix honesty, images→PDF, formatting presets), PDF Studio
(merge/split/pages/text/images/encrypt/compress/batch, 503 without pypdf),
prompt/local-AI (optimizer preservation, bridge bypass blocked, memory
admission, fake llama-server auto-start/stop, streaming, prompt-lab
versions/auditor/blocks/composer/chains/experiments/profiles),
automation/backup (loop protection, approval gates, workflow import,
allowlist restore + quarantine), life-os, privacy vault, launcher, and
frontend static checks. With `pypdf` installed 239 run + 1 skipped; without
it the pypdf-dependent tests skip (14) and the honest-503 path is tested.

## Honest limitations / verification still needed

- Verified by Muse on Linux: full test suite, live server API flows.
- **Not yet verified**: Windows run (`Start.bat`, RAM probe via ctypes,
  `llama-server.exe` auto-start, LibreOffice/`pdftoppm` Windows paths),
  real llama.cpp/Qwen behaviour, browser click-through of every screen,
  large real-world files. PDF Studio/conversions were verified on Linux
  with pypdf 7.4, LibreOffice and pdftoppm present.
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
- PDF encryption is AES-256 only with the `cryptography` package (in the
  `pdf` extra); without it, encryption falls back to weaker RC4-128 and
  the response says so explicitly. Cross-family Office conversions
  (docx↔pptx etc.) are listed unavailable in the matrix because
  LibreOffice has no such export filter. Interlaced/<8-bit PNGs are
  rejected with an explanation. Prompt auditor and glossary extraction
  are heuristic (English-centric patterns); readiness/cram figures are
  prioritization heuristics, not validated predictions.

## License

MIT — see `LICENSE`.
