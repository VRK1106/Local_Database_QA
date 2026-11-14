# Team Contributions

Two members, equal share of the work (50 / 50). Each section lists what the member owns, the files,
the key functions, a 30-second explanation for judges, and likely questions with short answers.

---

## Sanjai M S — Team Lead (50 %)

**Owns:** product vision and architecture · document understanding and RAG · the trust layer ·
evaluation · leading the pitch.

| Area | Files | Key functions |
|---|---|---|
| Architecture & product scope | `README.md`, `docs/`, `docker-compose.yml` (service design) | — |
| Document ingestion | `src/ingest.py` | `extract_pages`, `chunk_pages`, `document_title`, `CHUNKER_VERSION` |
| Embeddings & vector search | `src/embeddings.py`, `src/vectorstore.py` | `embed_query`, `embed_documents`, `search`, `add_chunks` |
| Grounded prompting | `src/ollama_client.py` | `build_rag_prompt`, `generate_ollama_stream` |
| NLI trust layer | `src/trust_layer.py`, `/api/verify_trust` in `app.py`, `static/js/trust.js` | `verify_claims`, `_premise_windows`, `_numeric_check`, `_score` |
| Evaluation | `eval/run_benchmark.py`, `eval/*.json`, `eval/EVALUATION_REPORT.md` | `run_hallucination_benchmark`, `run_tabular_eval`, `run_policy_eval` |

**30-second explanation:**
"Documents are split into small titled chunks and turned into vectors with a local embedding model.
For a question we fetch the six closest chunks and tell the local LLM to answer only from them. Then
a second, independent model — a natural-language-inference model — reads each sentence of the
answer next to each source sentence and decides: supported, contradicted, or not found. We show the
exact source line for every verdict, so nobody has to trust the AI blindly."

**Likely questions**
- *Why a separate model for checking?* The model that wrote the answer cannot be trusted to grade it. NLI models are trained only to judge "does A support B" and are small enough to run offline.
- *Why sentence windows instead of the whole chunk?* The checker reads at most 512 tokens and is far more accurate on sentence-sized evidence; we also only compare a claim with on-topic sentences to avoid false alarms.
- *How do you measure it?* 28 claim/source pairs with 14 injected falsehoods: 100 % caught, 93.3 % precision.
- *What does the trust score mean?* Share of factual sentences confirmed by your documents; any contradiction caps it at 30 % and shows a red alert.

---

## Reshekumar V (50 %)

**Owns:** the hybrid SQL engine · security and roles · the user interface and offline voice ·
deployment and the test suites.

| Area | Files | Key functions |
|---|---|---|
| Query router & text-to-SQL | `src/structured_query.py` | `is_aggregate_query`, `execute_universal_structured_query`, `is_safe_select`, `rows_to_evidence` |
| Student isolation | `src/structured_query.py`, `src/scopes.py` | `execute_student_scoped_query`, `is_student_restricted_query`, `scope_for` |
| Auth, roles, audit, tickets | `src/auth.py`, `src/tickets.py`, `app.py` | `has_permission`, `permission_required`, `log_audit_event`, View-As routes |
| Streaming API | `app.py` | `api_stream_query` (SSE), `fact_check` mode |
| UI | `templates/`, `static/js/query.js`, `static/css/query.css`, `static/js/safe_html.js` | `handleQuerySubmit`, `renderCitations`, `SafeHtml.renderMarkdown` |
| Offline voice | `src/stt.py`, `/api/transcribe`, `static/js/voice.js` | `transcribe`, recorder state machine |
| Deployment & tests | `Dockerfile`, `docker-compose.yml`, `test_resources/` | — |

**30-second explanation:**
"A router reads the question. Counting, averaging or ranking questions go to SQL: every spreadsheet
becomes a table, the LLM writes one read-only SELECT, and we refuse anything else. Policy questions
go to RAG. Each role sees only what it should — students only their own row and public documents.
Voice is recorded in the browser and transcribed by Whisper on our server, so it also works offline."

**Likely questions**
- *Why SQL at all?* LLMs are bad at counting. On our benchmark the SQL route answered 20/20 numeric questions; plain RAG answered 2/20.
- *Can the model run a harmful query?* No: one SELECT only, checked by a guard, executed on a temporary copy with `PRAGMA query_only`, max 200 rows.
- *How is a student stopped from seeing others?* Their scope is bound to their ID on the server; peer questions are refused before any search; internal documents are filtered at the vector-store level.
- *Why not the browser's speech recognition?* In Chrome it sends audio to Google — that breaks the offline promise. Whisper runs locally in about a second per question.

---

## Shared

- Requirement analysis, sample data design and demo rehearsal.
- Code reviews of each other's modules.
- Final hardening pass (bug fixes, dead-code removal, docs) — tracked commit by commit in git;
  see `docs/POLISH_PROGRESS.md`.
