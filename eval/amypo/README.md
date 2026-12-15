# Running AMYPO's evaluation

**AMYPO's own harness needs no adapter.** It calls `POST /api/v1/ask` with
`{"question": ..., "user_id": ...}` and gets the brief's exact response shape
(`answer`, `sources[].record_id`, `sources[].snippet`, `confidence`). Point it at
`http://<host>:5000`.

- If the server runs with `API_KEY` set, the harness must send `X-API-Key`. With the key, a
  call without `user_id` sees all records; with no key configured the API answers from public
  documents only.
- Record ids are `<table>:<primary key>` for rows (`courses:AMY303`, `grades:STU001|AMY101`
  for a two-column key) and `<file>#p<page>#c<chunk>` for text.

**To score AMYPO's questions with our metrics** (accuracy, P@k, hallucination and abstain
rates, latency), convert their file and run our evaluator on it:

```bash
python eval/amypo/to_benchmark.py amypo_questions.csv eval/amypo/benchmark_amypo.json
python eval/run_eval.py --bench eval/amypo/benchmark_amypo.json --split test --api-key "$API_KEY"
```

Load AMYPO's sample database first: copy its files into `documents/` and run
`python -m src.ingest`.
