# Finals Polish Progress

Rollback point: `git reset --hard pre-finals-polish` (tag) or `git revert <sha>` per phase.

| Phase | Status | Verified | Next |
|---|---|---|---|
| A — security/correctness | done | SQL guard + routing unit tests pass; app imports, `/health` 200 | B — trust layer |
| B — trust layer | done | 7 trust unit tests pass; benchmark `--only-trust`: recall 100%, precision 90.9%, F1 95.2%; SQL answers now NLI-checked | C — offline voice |
