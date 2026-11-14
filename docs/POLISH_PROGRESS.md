# Finals Polish Progress

Rollback point: `git reset --hard pre-finals-polish` (tag) or `git revert <sha>` per phase.

| Phase | Status | Verified | Next |
|---|---|---|---|
| A — security/correctness | done | SQL guard + routing unit tests pass; app imports, `/health` 200 | B — trust layer |
| B — trust layer | done | 7 trust unit tests pass; benchmark `--only-trust`: recall 100%, precision 90.9%, F1 95.2%; SQL answers now NLI-checked | C — offline voice |
| C — offline voice | done | 5 transcribe API tests pass (wav + webm/opus decode, 400/413/422 paths); ~1 s per clip on CPU | D — frontend polish |
| D — frontend polish | done | Browser: login, RAG + SQL answers with evidence panel, sources + SQL shown, mic-blocked error, full fake-mic record→Whisper→ask→verify flow; 8 trust tests pass | E — cleanup + sample data |
| E — cleanup + data | done | 19 unit tests + 30 RBAC tests pass; benchmark 28 cases (recall 100%, precision 93.3%); browser SQL on new CSV correct (4) + verified; stale index pruned | F — full verification |
| F — verification | done | Docker stack: unit 22, RBAC 30/30, audit 19/19, workflow 52/52, features 32/32; browser: 0 external requests; fact-check mode + eligibility evidence panel checked; answers 5-10 s after freeing host Ollama VRAM | G — docs + pitch |
| G — docs + pitch | done | README rewritten (accurate stack, Docker, offline table, tests, benchmark rerun: SQL 100% vs RAG 10% vs none 0%, policy 100%, trust recall 100%); DEMO_SCRIPT, CONTRIBUTIONS (50/50), PITCH_SCRIPT | — |
