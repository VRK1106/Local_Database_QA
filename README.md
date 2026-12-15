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

## Testing

```bash
# Full offline suite (no server needed; models download once if not cached).
# Uses a throwaway auth DB and vector index, so local data is never touched.
python -m pytest -q

# Live tests (app running on :5000)
python tests/test_e2e_audit.py                       # 19 end-to-end checks incl. voice
python test_resources/e2e_live_workflow.py           # 52 workflow checks
python test_resources/verify_all_features.py         # 32 feature checks

# Benchmarks
python eval/run_benchmark.py --only-trust            # trust layer only, offline, ~10 s
python eval/run_benchmark.py                         # full benchmark (needs Ollama)
```

## Evaluation results

From `eval/run_benchmark.py` (details in [eval/EVALUATION_REPORT.md](eval/EVALUATION_REPORT.md)):

| Benchmark | Result |
|---|---|
| Hallucination detection (28 claim/source pairs, 14 injected falsehoods) | **100 % recall**, 93.3 % precision, F1 96.6 % |
| 20 tabular questions — hybrid SQL router / plain vector RAG / LLM with no retrieval | **100 %** / 10 % / 0 % |
| 20 policy questions via RAG | **100 %** |

Run on 2026-11-14 with `qwen2.5:1.5b` for the LLM-dependent parts (the demo uses the larger `qwen2.5-coder`).

## Repository structure

```
app.py                     Flask routes: auth, RBAC, streaming Q&A, trust, voice, documents, tickets
run_production.py          Waitress server (used by Docker)
src/
  structured_query.py      router, text-to-SQL + SELECT-only guard, student-scoped lookups
  vectorstore.py           ChromaDB access with visibility filters
  ingest.py                PDF/DOCX/TXT/MD/CSV/XLSX/JSON/SQLite parsing + titled chunking
  embeddings.py            bge-small embeddings
  ollama_client.py         RAG prompt + streaming client
  trust_layer.py           NLI fact-checking (sentence windows, numeric check, scoring)
  stt.py                   offline speech-to-text (faster-whisper)
  auth.py  scopes.py       users, permissions, audit log, per-role data scope
  tickets.py               issue tickets
templates/  static/        UI (Jinja + vanilla JS); static/vendor holds offline fonts/icons/DOMPurify
documents/                 sample data (public circulars/handbook, internal memo, CSV/XLSX records)
eval/                      benchmark script, datasets, results, report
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
