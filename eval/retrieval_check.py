"""Retrieval quality on the dev split: does a gold record appear in the top k?

Runs hybrid_search directly (no LLM) on the dev questions of type doc and record, with the
visibility each question's scope allows. Reports hit@k ("P@k" in the plan: share of questions
with at least one gold record in the top k) and strict precision@k (gold hits / k).

    python eval/retrieval_check.py            # dev split (never tune on test)
    python eval/retrieval_check.py --split test
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.retrieval import hybrid_search  # noqa: E402

BENCH = Path(__file__).resolve().parent / "benchmark.json"


def is_gold(hit: dict, gold: list[str]) -> bool:
    rid = hit.get("record_id") or ""
    return rid in gold or hit["source"] in gold


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="dev")
    parser.add_argument("--target", type=float, default=0.8)
    args = parser.parse_args()
    questions = [q for q in json.loads(BENCH.read_text(encoding="utf-8"))
                 if q["split"] == args.split and q["type"] in ("doc", "record")]
    hits = {1: 0, 3: 0, 5: 0}
    precision3 = 0.0
    for q in questions:
        results = hybrid_search(q["question"], top_k=5, visibility="public" if q["scope"] == "public" else None)
        flags = [is_gold(h, q["gold_record_ids"]) for h in results]
        for k in hits:
            hits[k] += any(flags[:k])
        precision3 += sum(flags[:3]) / 3
        if not any(flags[:3]):
            print(f"  MISS@3 {q['id']} {q['question']}\n         got {[h.get('record_id') or h['source'] for h in results[:3]]}")
    n = len(questions)
    print(f"{args.split}: {n} questions | hit@1 {hits[1] / n:.2f} | P@3 (hit@3) {hits[3] / n:.2f} | "
          f"hit@5 {hits[5] / n:.2f} | strict precision@3 {precision3 / n:.2f}")
    return 0 if hits[3] / n >= args.target else 1


if __name__ == "__main__":
    raise SystemExit(main())
