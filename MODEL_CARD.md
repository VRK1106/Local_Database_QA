# Model and technique card

AMYPO Local Database QA, HackWithAMYPO 2026, Problem Statement 7. This card covers what the
system runs, how it was configured, how it scores on the benchmark, and where it fails.
One-page overview: [SUMMARY.md](SUMMARY.md). Setup: [README.md](README.md).

## Approach

Each question goes down one of five routes. A TF-IDF classifier picks the route.

| Route | What answers it | Model involved |
|---|---|---|
| `sql` (counts, averages, top-N, filtered lists) | The LLM writes one read-only `SELECT`. A guard checks it, then it runs on a read-only SQLite records DB | LLM writes SQL only |
| `record_lookup` (one fact about one row) | Retrieval over record cards (one card per table row) and an answer from the LLM | embedder + LLM |
| `doc` (policies, FAQs, circulars) | Retrieval over document chunks and an answer from the LLM | embedder + LLM |
| `match` (eligibility, ranking, skill gaps) | A rule engine ([src/matcher.py](src/matcher.py)) with no model | none |
| `out_of_scope` | Abstains right away | none |

Every model-written answer then goes through the **grounding check** in
[src/pipeline.py](src/pipeline.py) and [src/trust_layer.py](src/trust_layer.py). Each sentence is
checked against the cited evidence with an NLI cross-encoder. Numbers are also checked exactly
against SQL results. Unsupported sentences are dropped. The confidence score is
`0.5 x supported share + 0.3 x retrieval relevance + 0.2 x router probability`. Below 0.45, or with
no supported sentence, the system answers *"I could not find this in AMYPO's records."* and lists
the closest sources.

The matcher's rules are CGPA ≥ company minimum, backlogs ≤ company maximum, and branch in the
eligible list. It ranks eligible students by
`0.4 x CGPA/10 + 0.4 x share of required skills + 0.2 x min(internships, 3)/3`. A skill gap is
each required skill the student lacks, mapped to the modules that teach it.

## Models

All models run on the local machine. No paid or third-party API is called anywhere in the pipeline.

| Role | Model | Where it is set | Licence |
|---|---|---|---|
| Answer and SQL generator (used for the evaluation) | `qwen2.5-coder:latest` via Ollama (7B, Q4 GGUF, 4.7 GB on disk) | `DEFAULT_OLLAMA_MODEL` in `.env` / [src/config.py](src/config.py) default | Apache 2.0 |
| Generator default in Docker | `qwen2.5:3b-instruct` via Ollama | [docker-compose.yml](docker-compose.yml) | **Qwen Research Licence** (non-commercial; see caveat below) |
| Embeddings | `BAAI/bge-small-en-v1.5` (sentence-transformers) | `EMBEDDING_MODEL_NAME` | MIT |
| Grounding / NLI check | `cross-encoder/nli-deberta-v3-small` | [src/trust_layer.py](src/trust_layer.py) | Apache 2.0 |
| Query router | TF-IDF (word 1-2-grams + char 2-5-grams) + logistic regression, scikit-learn | [src/router.py](src/router.py), data in [router/questions.csv](router/questions.csv) | trained here |
| Speech to text (optional) | `faster-whisper` (`base.en` by default) | off in Docker unless built with `WHISPER_MODEL` and run with `VOICE_ENABLED=1` | MIT |
| Reranker | none: there is no separate reranker | | |

**Licence caveat.** The 3B Qwen 2.5 model is under the Qwen Research Licence, not Apache 2.0.
That licence is fine for a hackathon demo but not for commercial use. For a production
deployment, set `DEFAULT_OLLAMA_MODEL` to an Apache-licensed model such as `qwen2.5-coder:latest`
(7B) or `qwen2.5:1.5b-instruct`. The 3B model was **not** run on the benchmark: every number
below comes from the 7B coder model.

**Training and configuration data.** No LLM, embedder or NLI model was fine-tuned. The only
trained part is the router. It was trained on the `train` split of
[router/questions.csv](router/questions.csv) and scored on 60 held-out questions with
`python router/train.py`: **0.95 (57/60)**. Two thresholds were tuned on the benchmark's dev
split only: `ABSTAIN_BELOW = 0.45` and the retrieval relevance floor. Generation runs at
temperature 0.

## Intended use

- Students and staff asking about AMYPO course content, FAQs, placement policy and their own
  academic and placement records, in English.
- Placement officers checking eligibility and skill gaps for a company drive.
- Runs on one machine or a closed network, with no internet once the models are in place.

Not intended for: final placement or academic decisions without a person checking the cited
records; questions outside AMYPO's data; languages other than English.

## Evaluation

From [eval/EVALUATION_REPORT.md](eval/EVALUATION_REPORT.md), made by
`python eval/run_eval.py --split both --report`. Every question went over HTTP to
`POST /api/v1/ask`. Benchmark: [eval/benchmark.json](eval/benchmark.json), 100 questions (25 SQL,
30 document, 15 single-record, 15 matching, 15 unanswerable). Gold answers are computed from
`documents/` with pandas, apart from the app. Run on 2026-12-16 at commit `932e8d6`, generator
`qwen2.5-coder:latest`, on a laptop (model partly on the GPU). Thresholds were tuned on dev only.

| Metric | dev (60) | test (40) |
|---|---|---|
| Accuracy | 0.93 | **0.80** |
| Precision@1 / @3 / @5 (gold record id in first k sources) | 0.71 / 0.80 / 0.82 | 0.62 / 0.68 / 0.68 |
| Hallucination rate (answered but wrong, over all questions) | 0.03 | 0.10 |
| Unsupported-sentence rate (sentences the NLI check drops) | 0.02 | 0.07 |
| Unanswerable questions abstained | 9/9 | 6/6 |
| Abstain rate (all questions) | 0.18 | 0.25 |
| Latency p50 / p95 | 4.86 s / 14.15 s | 7.23 s / 22.75 s |

Test accuracy by type: SQL 7/10, documents 9/12, single record 4/6, matching 6/6, unanswerable 6/6.
Dev: SQL 15/15, documents 14/18, single record 9/9, matching 9/9, unanswerable 9/9.
Matcher answers take under 1 s because no model runs.

Latency was measured with a second copy of the app and the live server on the same laptop, and Ollama split the model 19% CPU / 81% GPU. The earlier run at `66e9ffd` on a less loaded machine gave p50 2.5 s (dev) / 3.2 s (test). The previous run at `66e9ffd` scored 0.75 test accuracy and 0.15 test
hallucination; answer-formatting and grounding commits landed between the two runs.

## Resource footprint

| Item | Value | Source |
|---|---|---|
| Docker memory caps | Ollama 3.5 GB + backend 2.5 GB = 6 GB (brief limit 8 GB) | [docker-compose.yml](docker-compose.yml) |
| Generator weights on disk | `qwen2.5-coder:latest` 4.7 GB | `ollama list` |
| Backend peak RAM during the 100-question run | 2.2 GB (2,249 MB working set) | sampled every 2 s |
| Generator loaded (`qwen2.5-coder` 7B, 4k context) | 5.1 GB (19% CPU RAM / 81% GPU memory on the test laptop) | `ollama ps` |
| Total, backend + model | about 7.3 GB (brief limit 8 GB) | sum of the two rows above |
| Index size on sample data | 545 chunks, 10 tables; full rebuild about 40 s on a laptop CPU | `/api/v1/health`, README |
| GPU | not required; a GPU makes answers faster | — |

The Docker caps are sized for the 3B model. The 7B coder model needs about 5.1 GB loaded, so
with Docker either raise `OLLAMA_MEM_LIMIT` or keep the 3B default. On a CPU-only machine the
7B setup sits close to the 8 GB limit.

## Known failures

From the per-question table in the evaluation report:

- **Strict scoring of correct answers.** Some misses are right in substance but phrased away
  from the gold text. Q004 names Rahul Verma with 9.5 but leaves out the id STU007. Q026 says
  "80%" but not "in placement training sessions".
- **SQL off by one or by rounding.** Q021 counts 28 attendance rows below 80% (gold 27). Q008
  reports an average of 1.0 internships (gold 0.9).
- **Wrong route for a document question.** Q038 (resume copies for Apex) went to SQL and gave
  "3" (gold "3 updated hard copies"). Q053 asks for a CGPA rule and got a matcher answer.
- **False abstentions.** Q031, Q042, Q045, Q052, Q057 and Q069 had the answer in the data, but
  retrieval or the grounding check did not find enough support and the system abstained. This is
  the main cost of the strict grounding check, and the main source of misses.
- **No answered unanswerable questions** in this run (15/15 abstained). The previous run
  answered one (Q091, "students placed in 2019").

## Abstain behaviour

- Out-of-scope questions abstain at once (route `out_of_scope`, about 0.2 s).
- RAG and SQL answers abstain when no sentence is supported by the evidence, the retrieval is off
  topic, or confidence falls below 0.45. The response still lists up to 3 closest sources so a
  person can look.
- When records needed for eligibility are missing, the matcher says so instead of letting the
  model guess.
- An abstained answer has `confidence` at or below 0.45 and the fixed text
  *"I could not find this in AMYPO's records."*

## Limits

- English only. Tested on AMYPO-style sample data (30 students, 10 tables). Not tested at larger scale.
- One answer at a time on CPU. With many users at once, requests queue (Ollama runs with
  `OLLAMA_NUM_PARALLEL=1`).
- Text-to-SQL depends on the generator. A smaller model (such as the 3B default) is likely to
  write worse SQL, but this was **not measured**.
- Without `API_KEY` set on the server, `user_id` in `/api/v1/ask` is an unverified claim. Set
  `API_KEY` on any shared deployment (see [openapi.yaml](openapi.yaml)).
