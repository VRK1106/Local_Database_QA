# AMYPO Local Database QA

A self-hosted question-answering module over AMYPO's course material, policies and academic
records. It answers in plain English, cites the record behind every answer, and abstains when the
data does not support an answer. Every model, index and database runs on this machine. No paid or
third-party API is called.

Built for HackWithAMYPO 2026, Problem Statement 7 ([PS7_Database_Answering.pdf](PS7_Database_Answering.pdf)).

- One-page summary for judges: [SUMMARY.md](SUMMARY.md)
- Models, licences, evaluation, known failures: [MODEL_CARD.md](MODEL_CARD.md)
- Full evaluation report: [eval/EVALUATION_REPORT.md](eval/EVALUATION_REPORT.md)
- API spec: [openapi.yaml](openapi.yaml) (Swagger UI at `/docs`, served offline)

![Architecture](docs/architecture.png)

## Contents

- [How it works](#how-it-works)
- [Quick start: local Python](#quick-start-local-python)
- [Quick start: Docker](#quick-start-docker)
- [API](#api)
- [Accounts and roles](#accounts-and-roles)
- [Loading data](#loading-data)
- [Configuration](#configuration)
- [Tests](#tests)
- [Evaluation](#evaluation)
- [Repository layout](#repository-layout)
- [Troubleshooting](#troubleshooting)

## How it works

```
question
  │
  ▼
Router (TF-IDF + logistic regression)
  ├─ sql            counts, averages, top-N   → LLM writes ONE read-only SELECT → guard
  │                                             → SQLite records DB (query_only)
  ├─ record_lookup  one fact about one row     ┐ bge-small embeddings → embedded Chroma
  ├─ doc            policies, FAQs, circulars  ┘ → top chunks → Ollama (Qwen 2.5, temp 0)
  ├─ match          eligibility, skill gaps    → rule engine (no model)
  └─ out_of_scope                              → abstain
  │
  ▼
Grounding: NLI (nli-deberta-v3-small) checks each sentence against its evidence, plus an exact
number check for SQL; unsupported sentences dropped; confidence < 0.45 → abstain
  │
  ▼
{ answer, sources: [{record_id, snippet}], confidence }
```

Storage is local files only: an SQLite records DB and an embedded Chroma index (both rebuilt
from `documents/`), and an SQLite auth DB for users, tickets and the audit log.

The web UI (Flask, vanilla JS, all assets in `static/vendor`) adds a chat view with streamed
answers, per-sentence fact-check badges, a fact-check mode for pasted claims, a placement matcher
page, document management, support tickets and optional offline voice input.

## Quick start: local Python

Needs Python 3.10+ and [Ollama](https://ollama.com) running locally.

```bash
python -m venv .venv
.venv\Scripts\activate             # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m src.fetch_models         # one time: embedder, NLI model, tokenizer (add --whisper for voice)
ollama pull qwen2.5-coder:latest   # the model used for the evaluation
python app.py                      # http://127.0.0.1:5000
```

The two download steps are the only ones that need the internet. The app itself runs offline:
importing `src` sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` before any model library
loads, so models come from the local cache only and nothing contacts the Hugging Face Hub at
runtime. A value you set yourself wins.

On Windows, `setup.bat` (which also runs `fetch_models`) then `run.bat` does the same. `run.sh` is the Linux/macOS launcher.
`python run_production.py` starts the Waitress server instead of the Flask dev server.

On first start the app builds the index from `documents/` (about 40 s on a laptop CPU for the
sample data) and generates its secrets into `instance/secrets.json` (git-ignored).

## Quick start: Docker

```bash
docker compose up -d --build
```

Open <http://localhost:5000>. This starts Ollama, a one-shot `ollama-init` that loads the model,
and the backend. The model comes from a bundled GGUF in [models/](models/README.md) if there is one;
otherwise it is pulled once. The embedder and NLI models are baked into the image
(`HF_HUB_OFFLINE=1`).

- Default model in Docker: `qwen2.5:3b-instruct`. It fits the memory caps (Ollama 3.5 GB +
  backend 2.5 GB). The benchmark was run with `qwen2.5-coder:latest` (7B). To use it, set
  `DEFAULT_OLLAMA_MODEL=qwen2.5-coder:latest` and raise `OLLAMA_MEM_LIMIT` in `.env`.
  The 3B model's licence is the Qwen Research Licence (see [MODEL_CARD.md](MODEL_CARD.md)).
- NVIDIA GPU: `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d`
- Offline proof (no internet route, no published port):
  `docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d`, then query from
  inside the network as shown in [docker-compose.offline.yml](docker-compose.offline.yml).
- Voice input is off in Docker. Build with `--build-arg WHISPER_MODEL=base.en` and run with
  `VOICE_ENABLED=1` to turn it on.

## API

| Method and path | Auth | Purpose |
|---|---|---|
| `POST /api/v1/ask` | none, or `X-API-Key` when `API_KEY` is set | Answer a question with cited sources |
| `GET /api/v1/health` | none | Status, model, index size |
| `GET /api/v1/match/company/{name}` | `X-API-Key`, or a signed-in officer / developer | Eligible students for a drive, ranked, with skill gaps |
| `GET /api/v1/match/student/{student_id}` | `X-API-Key`, or a signed-in officer / developer | Drives a student is eligible for |
| `GET /openapi.yaml`, `GET /docs` | none | OpenAPI spec and offline Swagger UI |

```bash
curl -s -X POST http://127.0.0.1:5000/api/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "How many elective courses are offered?"}'
```

```json
{ "answer": "There are 4 elective courses offered.",
  "sources": [ { "record_id": "courses:*", "snippet": "..." } ],
  "confidence": 0.98 }
```

- `user_id` (optional): a student ID or student username. The answer is then limited to that
  student's own record and public documents.
- Without `user_id`: with `API_KEY` set and sent, the caller sees all data; with no key
  configured, answers come from public data only.
- An abstention returns *"I could not find this in AMYPO's records."* with `confidence` ≤ 0.45
  and the closest sources.
- **Set `API_KEY` on any shared deployment.** Without it, `user_id` is an unverified claim.

`record_id` format:

| Source | Format | Example |
|---|---|---|
| Table row | `<table>:<primary key>` | `courses:AMY303` |
| Row with a two-column key | `<table>:<key1>\|<key2>` | `grades:STU001\|AMY101` |
| SQL aggregate (count, average) | `<table>:*` | `courses:*` |
| Document chunk | `<file>#p<page>#c<chunk>` | `sample_public_faq.md#p1#c0` |
| Answered support ticket | `tickets:<number>` | `tickets:TCK-0825` |

The web UI's own endpoints (`/api/upload`, `/api/transcribe`, streaming chat) need a signed-in
session. `openapi.yaml` documents the upload and voice endpoints too.

## Accounts and roles

| Role | Can see and do |
|---|---|
| Student | Own record only (parameterised SQL, no LLM-written SQL), public documents, raise tickets |
| Placement officer | All records and documents, matcher, upload documents and set visibility, manage students, answer tickets, audit log |
| Developer | Everything above, plus user roles, config, logs, *View As* another role, guarded DB reset |

Three demo accounts (`stu001`, `admin`, `dev_admin`) are seeded on first start, and the
server console shows their starting passwords. Each of the three must set a new password at its
first login: the starting password signs in once, and the app then allows nothing but the
change-password page (API calls get `403 password_change_required`). On an older install where an
account still has its starting password, the next start flags it the same way. Developer accounts can only be created
from the terminal: `flask --app app create-developer <username>`.

## Loading data

Put files in `documents/` and run:

```bash
python -m src.ingest            # index new or changed files; does nothing if nothing changed
python -m src.ingest --rebuild  # drop the index and records DB, rebuild both from documents/
```

The app runs the same sync on every start, and uploads from the Documents page use it too.

- **Tables** (`.csv`, `.tsv`, `.xlsx`/`.xls` sheets, `.db`/`.sqlite` tables) load into one SQLite
  records DB (`vector_db/records.db`). The loader skips title rows and finds each table's
  primary key and column types. Every row also becomes a short "record card" indexed for retrieval.
- **Prose** (`.pdf`, `.docx`, `.txt`, `.md`) is split into chunks.
- **Answered support tickets** are indexed as a staff-only FAQ.
- **Visibility:** a file is `internal` unless its name contains `public`, `circular` or
  `notice`. Officers can change this on the Documents page. A `sample_public_` /
  `sample_internal_` name prefix is dropped from table names.

Sample data: 545 chunks from 10 tables and the policy, FAQ and circular files in `documents/`.

## Configuration

Environment variables; `.env` is loaded automatically. Template: [.env.example](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `5000` | Bind address (`0.0.0.0` serves the LAN) |
| `FLASK_DEBUG` | `0` | Keep `0` on any shared network |
| `APP_SECRET_KEY` / `ADMIN_TOKEN` | generated | Empty → random values kept in `instance/secrets.json` |
| `API_KEY` | empty (off) | When set, `/api/v1/*` (except `/health`) needs the `X-API-Key` header |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama server |
| `DEFAULT_OLLAMA_MODEL` | `qwen2.5-coder:latest` (Docker: `qwen2.5:3b-instruct`) | Generator |
| `EMBEDDING_MODEL_NAME` | `BAAI/bge-small-en-v1.5` | Embedder |
| `DOCUMENTS_DIR` / `VECTOR_DB_DIR` / `RECORDS_DB_PATH` | `documents/` / `vector_db/` / `vector_db/records.db` | Source files, index, records DB |
| `AUTH_DB_PATH` | `auth.db` | Users, tickets, audit log |
| `WHISPER_MODEL` / `VOICE_ENABLED` | `base.en` / on locally, off in Docker | Optional voice input |

## Tests

```bash
python -m pytest -q
```

Runs offline with no server. It uses a throwaway auth DB and index, so local data is never touched.
It covers the API contract, RBAC and broken-function-level-authorisation checks, ingest and
record ids, the SQL guard, routing, grounding and the matcher. The embedder and NLI models
download once if they are not cached.

Router accuracy on its 60 held-out questions: `python router/train.py`.

## Evaluation

With the app running:

```bash
python eval/run_eval.py --url http://127.0.0.1:5000 --api-key "$API_KEY" --split both --report
python eval/retrieval_check.py    # retrieval only, no LLM
```

`--report` rewrites [eval/EVALUATION_REPORT.md](eval/EVALUATION_REPORT.md). The benchmark
([eval/benchmark.json](eval/benchmark.json)) has 100 questions with gold answers computed from
`documents/` apart from the app. To score AMYPO's own question set, see
[eval/amypo/README.md](eval/amypo/README.md).

Last run (2026-12-16, commit `932e8d6`, `qwen2.5-coder:latest` on a laptop, model partly on the GPU):

| Metric | dev (60) | test (40) |
|---|---|---|
| Accuracy | 0.93 | 0.80 |
| Precision@3 | 0.80 | 0.68 |
| Hallucination rate | 0.03 | 0.10 |
| Unanswerable abstained | 9/9 | 6/6 |
| Latency p50 / p95 | 4.9 s / 14.2 s | 7.2 s / 22.8 s |

Latency in this run was measured on a busy machine (two app servers running, model split between
CPU and GPU). An earlier run on a less loaded machine gave p50 2.5 s / 3.2 s. Peak RAM was
backend 2.2 GB + loaded 7B model 5.1 GB, about 7.3 GB in all. Failure analysis: [MODEL_CARD.md](MODEL_CARD.md#known-failures).

## Repository layout

```
app.py                  Flask app: web UI routes, auth, RBAC, chat stream, trust check, voice, tickets
run_production.py       Waitress server (used by Docker)
src/
  api_v1.py             /api/v1/ask, /api/v1/health, /api/v1/match/*
  pipeline.py           one answer pipeline: routing, scope, citations, grounding, abstain
  router.py             TF-IDF query router
  structured_query.py   text-to-SQL, SELECT-only guard, student-scoped lookups
  matcher.py            placement eligibility, ranking, skill gaps (rule engine)
  records.py            records DB: table loading, key and type detection, record cards
  ingest.py             parsing, chunking, the one sync (python -m src.ingest)
  vectorstore.py        embedded Chroma access with visibility filters
  embeddings.py         bge-small embeddings
  ollama_client.py      prompts and Ollama client
  trust_layer.py        NLI sentence checks, number checks, scoring
  auth.py scopes.py     users, permissions, audit log, per-role data scope
  tickets.py stt.py     support tickets; offline speech-to-text
templates/ static/      UI; static/vendor holds offline fonts, icons, DOMPurify, Swagger UI
documents/              sample AMYPO-style data (CSV/XLSX records, policy, FAQ, circulars)
eval/                   benchmark, HTTP evaluator, report, AMYPO adapter
router/                 router training questions and train script
models/                 optional bundled GGUF for a fully offline first start
tests/                  pytest suite
test_resources/         live-server scripts and fixtures
docs/                   architecture diagram, demo and pitch scripts, screenshots, reports
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No answer was produced" / Ollama offline | Start Ollama (`ollama serve` or `docker compose ps`) and pull the model |
| Answers take 30 s or more | The model is split between CPU and GPU: close other GPU apps and other Ollama instances (`ollama ps`) |
| `401 invalid_api_key` from `/api/v1` | The server has `API_KEY` set: send it as `X-API-Key` |
| Microphone blocked | Allow the mic for the site; use `http://localhost` or HTTPS |
| Port 5000 busy | Set `PORT` (local) or `HOST_PORT` (Docker) in `.env` |

## Team

See [CONTRIBUTIONS.md](CONTRIBUTIONS.md). Demo walkthrough: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).
Pitch: [docs/PITCH_SCRIPT.md](docs/PITCH_SCRIPT.md). MIT licence: [LICENSE](LICENSE).
