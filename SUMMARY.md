# AMYPO Local Database QA: one-page summary

**HackWithAMYPO 2026 · Problem Statement 7 · Local Database Question-Answering System (no third-party API)**

**Problem.** Students and staff need quick answers from AMYPO's course material, policies and
academic records. Sending that data to a paid cloud LLM is not allowed. The answers must cite
their source records, and the system must run offline in 8 GB of RAM.

**Approach.** A self-hosted module with five routes, all local:

- **Router**: a TF-IDF + logistic-regression classifier picks SQL, single record, document,
  matching or out of scope (held-out accuracy 0.95, 57/60).
- **Structured data**: every CSV / Excel / SQLite table goes into one SQLite records DB. Counts and
  averages run as one read-only `SELECT` written by the local LLM and checked by a guard.
- **Documents and single records**: `bge-small` embeddings in an embedded Chroma index, top
  chunks sent to a local Ollama model (Qwen 2.5) at temperature 0.
- **Placement matching**: a rule engine with no model. It checks CGPA, backlogs and branch, ranks
  students by CGPA, skills and internships, and maps each skill gap to the modules that teach it.
- **Grounding**: an NLI model (`nli-deberta-v3-small`) checks each sentence against the cited
  evidence and drops unsupported ones. Low confidence means the system abstains instead of guessing.
  Every answer carries `record_id` citations (`students:STU001`, `policy.pdf#p3#c12`).

**Architecture:** [docs/architecture.png](docs/architecture.png)

**Results** (100-question benchmark, all over HTTP `POST /api/v1/ask`; thresholds tuned on dev,
test run once; full table in [eval/EVALUATION_REPORT.md](eval/EVALUATION_REPORT.md)):

| Metric (rubric weight) | dev (60) | test (40) |
|---|---|---|
| Answer accuracy (45%) | 0.93 | 0.80 |
| Retrieval Precision@3 (20%) | 0.80 | 0.68 |
| Hallucination rate (20%, lower is better) | 0.03 | 0.10 |
| Unanswerable questions abstained | 9/9 | 6/6 |
| Latency p50 | 4.9 s | 7.2 s |

Generator: `qwen2.5-coder` 7B on a laptop, partly on the GPU (a busier run; an earlier run on a
less loaded machine gave p50 2.5 s / 3.2 s). Matching questions scored 15/15. Peak RAM: backend
2.2 GB + loaded model 5.1 GB = about 7.3 GB, under the 8 GB limit. Engineering (15%): `python -m pytest -q` runs the offline test suite
(unit, RBAC, API contract, ingest, grounding); [openapi.yaml](openapi.yaml) with offline Swagger
at `/docs`; one-command Docker start.

**How to run.**
`docker compose up -d` → <http://localhost:5000>. Or locally: `pip install -r requirements.txt`,
`ollama pull qwen2.5-coder:latest`, `python app.py` (Windows: `run.bat`).
API: `POST /api/v1/ask {"question": "..."}` → `{answer, sources[{record_id, snippet}], confidence}`.

**Offline and privacy.** The pipeline calls no outside service and needs no third-party API key. Models
are baked into the Docker image (`HF_HUB_OFFLINE=1`), and `docker-compose.offline.yml` runs every
service on a network with no internet route. Data stays in local SQLite and the embedded Chroma
index. Roles (student, placement officer, developer) limit what each user sees. Students see only
their own row (parameterised SQL) and public documents. Sensitive actions are written to an audit log.

**Known limits.** Some correct answers miss on strict string scoring. The strict grounding check
causes a few false abstentions. English only. One request at a time on CPU. Details:
[MODEL_CARD.md](MODEL_CARD.md).
