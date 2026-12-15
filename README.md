# Local Database QA — Offline Placement Assistant with a Trust Layer

> Ask questions about your institution's records and documents — by typing or by voice — and get
> answers that **never leave the machine** and are **fact-checked sentence by sentence** before you rely on them.

[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/framework-Flask-black.svg)](https://flask.palletsprojects.com/)
[![Offline](https://img.shields.io/badge/runs-100%25%20offline-brightgreen.svg)](#what-runs-where-offline-guarantee)
[![License](https://img.shields.io/badge/license-MIT-purple.svg)](LICENSE)

**Problem statements addressed**

1. **Offline database retrieval** — a hybrid engine: questions about numbers and lists run as SQL over
   spreadsheets/CSVs; questions about policies run as retrieval-augmented generation (RAG) over documents.
   The LLM, embeddings, vector store, speech-to-text and the UI assets all run locally.
2. **Reducing false information from hallucinations** — an NLI *trust layer* checks every sentence of
   every answer against the exact text it was given and shows the matching source sentence. A
   **Fact-Check mode** lets anyone paste a claim or rumour and check it against the documents.

![Q&A with the trust layer](docs/img/qa_trust_layer.png)

| Student fact-check | Knowledge base |
|---|---|
| ![Student fact-check](docs/img/student_fact_check.png) | ![Knowledge base](docs/img/knowledge_base.png) |

---

## Contents

- [How it works](#how-it-works)
- [Features](#features)
- [What runs where (offline guarantee)](#what-runs-where-offline-guarantee)
- [Demo accounts](#demo-accounts)
- [Quick start — Docker (recommended)](#quick-start--docker-recommended)
- [Quick start — local Python](#quick-start--local-python)
- [Loading your own data](#loading-your-own-data)
- [Configuration](#configuration)
- [Testing](#testing)
- [Evaluation results](#evaluation-results)
- [Repository structure](#repository-structure)
- [Troubleshooting](#troubleshooting)
- [Team](#team)

---

## How it works

```
 Browser (vanilla JS, all assets local)
   │  type or speak ──► /api/transcribe ──► faster-whisper (local)
   ▼
 Flask app  ── role scope (student / placement officer / developer), audit log
   │
   ├─ Router ── "how many / average / highest / list…" ──► Text-to-SQL
   │                                                     LLM writes ONE read-only SELECT
   │                                                     → guard → temp SQLite (query_only)
   │                                                     → rows rendered as evidence
   │
   └─ otherwise ──► RAG: bge-small embeddings → ChromaDB (visibility-filtered)
                    → top-6 titled chunks → Ollama (qwen2.5-coder, temperature 0)
   │
   ▼  answer streams to the browser (Server-Sent Events)
 Trust layer  /api/verify_trust
   split answer into sentences → pick on-topic evidence sentences → NLI cross-encoder
   (nli-deberta-v3-small) + exact number check for SQL results
   → Verified / Not found / Contradicts source, with the matching source sentence
```

Students are additionally isolated at row level: questions about their own record are answered from
their verified registry row with parameterised SQL (no LLM-written SQL), and questions about other
students are refused.

## Features

| Area | What you get |
|---|---|
| **Hybrid retrieval** | SQL over every `.xlsx/.csv/.json/.sqlite` in `documents/`; RAG over `.pdf/.docx/.txt/.md`. The SQL that ran is shown under the answer. |
| **Trust layer** | Per-sentence verdicts with the quoted source sentence; score = share of facts confirmed, any contradiction caps it at 30 % and raises a red alert. Answers that say "not in the documents" get a *no guess* badge. |
| **Fact-Check mode** | Paste a statement ("students with 3 backlogs can sit for Apex") → contradiction shown with the official line it contradicts. |
| **Offline voice** | Mic → local Whisper → question box → auto-ask (toggle in Settings). Real level meter, auto-stop on silence, clear errors (blocked/missing mic). |
| **Roles (RBAC)** | Student · Placement officer · Developer. Public/internal document visibility, row-level student isolation, developer *View-As*, audit log. |
| **Tickets** | Students raise issues (e.g. CGPA mismatch) to the placement cell; staff can add internal notes students never see. |
| **Admin** | Upload/index documents, set visibility, manage students and users, guarded database reset. |
| **Read aloud** | Answers can be spoken with the computer's built-in voices (Settings → voice, speed). |

## What runs where (offline guarantee)

| Component | Where it runs | Internet needed? |
|---|---|---|
| LLM (Ollama, `qwen2.5-coder`) | local container / local Ollama | No (model pulled once) |
| Embeddings (`BAAI/bge-small-en-v1.5`) | backend | No (baked into image) |
| Trust layer (`cross-encoder/nli-deberta-v3-small`) | backend | No (baked into image) |
| Speech-to-text (`faster-whisper base.en`) | backend | No (baked into image) |
| Vector store (ChromaDB) | local container | No |
| Users, records, tickets, audit (PostgreSQL / SQLite fallback) | local | No |
| Fonts, icons, Markdown, sanitiser (UI) | served from `static/vendor` | No |

The Docker image sets `HF_HUB_OFFLINE=1`. Verified in the browser network panel: a full session makes
requests to `localhost` only.

## Demo accounts

Seeded on first start. `admin` must set a new password at first login (the app blocks
everything else until then; API calls get `403 {"error": "password_change_required"}`).
Change the others before any real use:

| Role | Username | Password |
|---|---|---|
| Student (STU001) | `stu001` | `Password@123` |
| Placement officer | `admin` | `admin123` |
| Developer | `dev_admin` | `DeveloperPass@1234` |

## Quick start — Docker (recommended)

Needs Docker Desktop (and an NVIDIA GPU for fast answers; CPU works, slower).

```bash
cp .env.example .env            # optional: WHISPER_MODEL etc. (secrets are generated)
docker compose up -d --build
docker exec amypo_ollama ollama pull qwen2.5-coder:latest   # first time only
```

Open <http://localhost:5000>. Sample documents in `documents/` are copied in and indexed on first start.

> Tip for demos: stop any other Ollama instance on the same GPU first, or the model is split
> between CPU and GPU and answers slow down several times.

## Quick start — local Python

```bash
python -m venv .venv
.venv\Scripts\activate           # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
ollama pull qwen2.5-coder:latest
python app.py                    # dev server on http://127.0.0.1:5000
python run_production.py         # or: Waitress production server
```

Without `DATABASE_URL` / `CHROMA_SERVER_URL` the app uses a local SQLite file (`auth.db`) and an
embedded ChromaDB in `vector_db/`. Windows users can run `setup.bat` then `run.bat`.

The microphone works on `http://localhost` or over HTTPS (a browser rule for secure pages). Opening
the app from another device by plain-HTTP IP address will block the mic.

## Loading your own data

Put files in `documents/` and run one command:

```bash
python -m src.ingest            # index new or changed files; a re-run with no changes does nothing
python -m src.ingest --rebuild  # drop the vector index and records DB and rebuild both from documents/
```

The app runs the same sync on every start, and uploads from the Documents page go through it too.

- **Tables** (`.csv`, `.tsv`, `.xlsx`/`.xls` sheets, `.db`/`.sqlite` tables) are loaded into one SQLite
  records DB (`vector_db/records.db`). The loader skips title or summary rows above the table, finds
  the primary key (an id column, an id pair such as student + course, or the first unique column)
  and the column types. The catalog (table, typed columns, 3 sample values, row count, key) is what
  the text-to-SQL prompt sees.
- **Every row becomes a record card** such as `courses AMY303: course name Embedded Systems and IoT;
  faculty Dr. Venkatesh Iyer`, indexed for retrieval and cited as `<table>:<key>`
  (`courses:AMY303`, `grades:STU001|AMY101` for a two-column key). Tables with a question and an
  answer column (such as logged queries) are indexed as "previously asked" FAQ entries.
- **Prose** (`.pdf`, `.docx`, `.txt`, `.md`) is chunked and cited as `<file>#p<page>#c<chunk>`.
- **Answered support tickets** are indexed as a staff-only FAQ (`tickets:<ticket number>`).
- **Visibility:** a new file is `internal` unless its name contains `public`, `circular` or `notice`;
  officers can change it on the Documents page and re-indexing keeps their choice. The table name
  drops a `sample_public_` / `sample_internal_` prefix (`sample_public_courses.csv` -> `courses`).
  API calls without a `user_id` can only search, and run SQL over, public files.

On the sample data a full rebuild takes about 40 s on a laptop CPU (545 chunks, 10 tables).

## Configuration

All settings are environment variables; `.env` is loaded automatically (see `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `5000` | Bind address (`0.0.0.0` to serve the LAN) |
| `FLASK_DEBUG` | `0` | Never enable on a shared network (interactive debugger) |
| `APP_SECRET_KEY` / `ADMIN_TOKEN` | generated | Empty → random values created on first start and kept in `instance/secrets.json` (git-ignored); `ADMIN_TOKEN` is printed once |
| `DATABASE_URL` | empty → SQLite | PostgreSQL connection string |
| `CHROMA_SERVER_URL` | empty → embedded | ChromaDB server |
| `OLLAMA_BASE_URL` / `DEFAULT_OLLAMA_MODEL` | `http://localhost:11434` / `qwen2.5-coder:latest` | LLM |
| `EMBEDDING_MODEL_NAME` | `BAAI/bge-small-en-v1.5` | Embeddings |
| `WHISPER_MODEL` | `base.en` | Speech model (`tiny.en` for slower laptops) |
| `DOCUMENTS_DIR` / `VECTOR_DB_DIR` / `RECORDS_DB_PATH` | `documents/` / `vector_db/` / `vector_db/records.db` | Source files, vector index, records DB |
| `API_KEY` | empty (off) | When set, `/api/v1/ask` requires the `X-API-Key` header |

## Testing

```bash
# Full offline suite (no server needed; models download once if not cached).
# Uses a throwaway auth DB and vector index, so local data is never touched.
python -m pytest -q

# Live tests (app running on :5000)
python tests/test_e2e_audit.py                       # 19 end-to-end checks incl. voice
python test_resources/e2e_live_workflow.py           # 52 workflow checks
python test_resources/verify_all_features.py         # 32 feature checks

# Evaluation (app running; set API_KEY on the server and pass the same key here)
python eval/run_eval.py --url http://127.0.0.1:5000 --api-key "$API_KEY" --split both --report
python eval/retrieval_check.py                       # retrieval only (dev split), no LLM
python router/train.py                               # query router held-out accuracy
```

## Evaluation results

From `python eval/run_eval.py --split both --report` (full per-question table in
[eval/EVALUATION_REPORT.md](eval/EVALUATION_REPORT.md)). Every question goes over HTTP to
`POST /api/v1/ask`; the benchmark (`eval/benchmark.json`, 100 questions: 25 SQL, 30 document,
15 single-record, 15 matching, 15 unanswerable) has gold answers computed from `documents/`
with pandas, independently of the app. Thresholds were tuned on the 60 dev questions only; the
40 test questions were run once.

| Metric | dev (60) | test (40) |
|---|---|---|
| Accuracy | 0.93 | **0.75** |
| P@1 / P@3 / P@5 (gold record id in first k sources) | 0.75 / 0.82 / 0.84 | 0.59 / 0.65 / 0.65 |
| Hallucination rate (answered but wrong) | 0.05 | 0.15 |
| Unanswerable questions abstained | 8/9 | 6/6 |
| Abstain rate (all questions) | 0.15 | 0.25 |
| Latency p50 / p95 | 2.5 s / 5.4 s | 3.2 s / 8.0 s |

Accuracy by type on test: SQL 7/10, documents 7/12, single record 4/6, matching 6/6,
unanswerable 6/6. Run on 2026-12-16, commit `66e9ffd`, generator `qwen2.5-coder:latest`, on a
laptop CPU. The dev/test gap is the honest generalisation estimate; several test misses are the
strict scorer (a correct answer phrased differently from the gold text), listed in the report.

## Repository structure

```
app.py                     Flask routes: auth, RBAC, streaming Q&A, trust, voice, documents, tickets
run_production.py          Waitress server (used by Docker)
src/
  pipeline.py              one answer pipeline (routing, scope, citations) for the UI stream and /api/v1
  api_v1.py                POST /api/v1/ask, GET /api/v1/health
  records.py               records DB: table loading, header/key/type detection, catalog, record cards
  structured_query.py      router, text-to-SQL + SELECT-only guard, student-scoped lookups
  vectorstore.py           ChromaDB access with visibility filters
  ingest.py                parsing, chunking and the one sync (`python -m src.ingest`)
  embeddings.py            bge-small embeddings
  ollama_client.py         RAG prompt + streaming client
  trust_layer.py           NLI fact-checking (sentence windows, numeric check, scoring)
  stt.py                   offline speech-to-text (faster-whisper)
  auth.py  scopes.py       users, permissions, audit log, per-role data scope
  tickets.py               issue tickets
templates/  static/        UI (Jinja + vanilla JS); static/vendor holds offline fonts/icons/DOMPurify
documents/                 sample data (public circulars/handbook, internal memo, CSV/XLSX records)
eval/                      benchmark (100 Qs), HTTP evaluator, report, AMYPO adapter
router/                    router training questions and train script
tests/                     pytest suite (unit, RBAC/BFLA, API)
test_resources/            live-server scripts, fixtures, sample upload documents
docs/                      demo script, pitch script, research notes, reports, screenshots (docs/img)
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No answer was produced" / Ollama offline | `docker compose ps` (or `ollama serve`), then pull the model. |
| Answers take 30 s+ | The model is split CPU/GPU: close other GPU apps / other Ollama instances. Check `docker exec amypo_ollama ollama ps`. |
| Mic button shows "Microphone blocked" | Allow the microphone for the site in the browser address bar; use `http://localhost`. |
| "No speech detected" | Speak closer to the mic; the level bar should move while you talk. |
| Port 5000 busy | Set `PORT` (local) or `HOST_PORT` (Docker) in `.env`. |
| Create a developer from the terminal | `flask --app app create-developer` |

## Team

See [CONTRIBUTIONS.md](CONTRIBUTIONS.md) — **Sanjai M S** (Team Lead) and **Reshekumar V**.
Demo walkthrough: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) · Pitch: [docs/PITCH_SCRIPT.md](docs/PITCH_SCRIPT.md).

MIT licensed — see [LICENSE](LICENSE).
