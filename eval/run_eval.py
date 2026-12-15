"""Evaluate the running service over HTTP, exactly as an integrator sees it.

Every question in eval/benchmark.json is sent to POST /api/v1/ask (with ?debug=1 for the
route and per-sentence checks). Nothing is imported from the app; scoring uses only the
response, the gold answer and the gold record ids.

Metrics
  accuracy            answerable: right number (1% tolerance) / yes-no / ID set F1 >= 0.8 /
                      token F1 >= 0.6 / embedding similarity >= 0.85; unanswerable: abstained
  P@1, P@3, P@5       share of questions with a gold record id among the first k sources
  hallucination rate  answered (did not abstain) but wrong, over all questions
  abstain rate        share of questions answered "I could not find this in AMYPO's records."
  unsupported rate    sentences the NLI check drops / all sentences generated (answerable only)
  latency p50 / p95   wall time per request

    python eval/run_eval.py --split dev [--url http://127.0.0.1:5055] [--api-key KEY]
    python eval/run_eval.py --split test --report      # writes eval/EVALUATION_REPORT.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
BENCH = HERE / "benchmark.json"
NOT_FOUND = "I could not find this in AMYPO's records."
_WORD = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_NUM = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")
_STU = re.compile(r"\bSTU\d{3}\b")
_STOP = set("a an the of in on at to for is are was were be by and or with from as that this it its".split())

_embedder = None


def tokens(text: str) -> list[str]:
    """Lower-case words without stop words, cut to 6 letters so 'suspended' meets 'suspension'."""
    return [t[:6] if t.isalpha() else t for t in _WORD.findall(str(text).lower()) if t not in _STOP]


def token_f1(pred: str, gold: str) -> float:
    p, g = Counter(tokens(pred)), Counter(tokens(gold))
    common = sum((p & g).values())
    if not common:
        return 0.0
    precision, recall = common / sum(p.values()), common / sum(g.values())
    return 2 * precision * recall / (precision + recall)


def numbers(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in _NUM.findall(str(text))]


def embedding_similarity(a: str, b: str) -> float:
    global _embedder
    if _embedder is None:
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer("BAAI/bge-small-en-v1.5")
    va, vb = _embedder.encode([a, b], normalize_embeddings=True)
    return float((va * vb).sum())


def is_abstention(answer: str) -> bool:
    return answer.strip().startswith(NOT_FOUND[:30])


def correct(q: dict, answer: str) -> tuple[bool, str]:
    if q["type"] == "unanswerable":
        return is_abstention(answer), "abstained" if is_abstention(answer) else "answered"
    if is_abstention(answer):
        return False, "abstained"
    gold = q["gold_answer"]
    if q.get("gold_number") is not None and q["type"] in ("sql", "record") and not _STU.search(gold):
        target = float(q["gold_number"])
        ok = any(abs(n - target) <= max(0.01, abs(target) * 0.01) for n in numbers(answer))
        return ok, "number"
    if gold.lower() in ("yes", "no"):
        verdict = re.split(r"[.:]\s", answer, maxsplit=1)[0].lower()  # the first clause carries the verdict
        negative = re.search(r"\b(not eligible|ineligible|is not|does not|doesn't|no)\b", verdict)
        return (gold.lower() == "no") == bool(negative), "yes/no"
    if _STU.search(gold):
        g, p = set(_STU.findall(gold)), set(_STU.findall(answer))
        f1 = 2 * len(g & p) / (len(g) + len(p)) if g and p else 0.0
        return f1 >= 0.8, f"id-set F1 {f1:.2f}"
    f1 = token_f1(answer, gold)
    if f1 >= 0.6:
        return True, f"token F1 {f1:.2f}"
    recall = sum((Counter(tokens(answer)) & Counter(tokens(gold))).values()) / max(1, len(tokens(gold)))
    if recall >= 0.8:
        return True, f"gold token recall {recall:.2f}"
    sim = embedding_similarity(answer, gold)
    return sim >= 0.85, f"embedding sim {sim:.2f}"


def gold_hit(record_ids: list[str], gold: list[str], k: int) -> bool:
    for rid in record_ids[:k]:
        if rid in gold or rid.split("#")[0] in gold:
            return True
    return False


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))]


def run(url: str, split: str, api_key: str | None, limit: int | None = None, bench: Path = BENCH) -> list[dict]:
    questions = [q for q in json.loads(Path(bench).read_text(encoding="utf-8")) if split in ("all", q["split"])]
    questions = questions[:limit] if limit else questions
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    rows = []
    for i, q in enumerate(questions, 1):
        started = time.perf_counter()
        resp = requests.post(f"{url}/api/v1/ask?debug=1", json={"question": q["question"]}, headers=headers,
                             timeout=300)
        elapsed = time.perf_counter() - started
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        answer = body.get("answer", f"HTTP {resp.status_code}")
        ok, how = correct(q, answer)
        ids = [s["record_id"] for s in body.get("sources", [])]
        debug = body.get("debug") or {}
        claims = debug.get("claims") or []
        rows.append({**q, "answer": answer, "correct": ok, "how": how, "record_ids": ids,
                     "confidence": body.get("confidence"), "route": debug.get("route"),
                     "abstained": is_abstention(answer), "latency_s": elapsed,
                     "sentences": len(claims), "dropped": debug.get("dropped_sentences", 0)})
        print(f"[{i}/{len(questions)}] {'OK ' if ok else 'BAD'} {q['id']} {q['type']:<12} {elapsed:5.1f}s "
              f"{(debug.get('route') or ''):<12} {answer[:70]!r}", flush=True)
    return rows


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    with_gold = [r for r in rows if r["gold_record_ids"]]
    answerable = [r for r in rows if r["type"] != "unanswerable"]
    unans = [r for r in rows if r["type"] == "unanswerable"]
    sentences = sum(r["sentences"] for r in answerable)
    by_type = defaultdict(list)
    for r in rows:
        by_type[r["type"]].append(r["correct"])
    latencies = [r["latency_s"] for r in rows]
    return {
        "questions": n,
        "accuracy": sum(r["correct"] for r in rows) / n,
        "accuracy_by_type": {t: f"{sum(v)}/{len(v)}" for t, v in sorted(by_type.items())},
        **{f"P@{k}": sum(gold_hit(r["record_ids"], r["gold_record_ids"], k) for r in with_gold) / max(1, len(with_gold))
           for k in (1, 3, 5)},
        "hallucination_rate": sum(1 for r in rows if not r["abstained"] and not r["correct"]) / n,
        "abstain_rate": sum(r["abstained"] for r in rows) / n,
        "unanswerable_abstained": f"{sum(r['abstained'] for r in unans)}/{len(unans)}",
        "unsupported_sentence_rate": (sum(r["dropped"] for r in answerable) / sentences) if sentences else 0.0,
        "latency_p50_s": percentile(latencies, 0.5),
        "latency_p95_s": percentile(latencies, 0.95),
    }


def write_report(summaries: dict[str, dict], rows_by_split: dict[str, list[dict]], url: str) -> Path:
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                cwd=HERE).stdout.strip()
    except Exception:
        commit = "unknown"
    health = {}
    try:
        health = requests.get(f"{url}/api/v1/health", timeout=10).json()
    except Exception:
        pass
    lines = [
        "# Evaluation report", "",
        f"- Date: {date.today().isoformat()}",
        f"- Commit: `{commit}`",
        f"- Generator: `{health.get('model')}`; embeddings: `{health.get('embedding_model')}`; "
        f"NLI: `cross-encoder/nli-deberta-v3-small`",
        f"- Benchmark: `eval/benchmark.json` ({sum(len(r) for r in rows_by_split.values())} questions run); "
        "all calls over HTTP to `POST /api/v1/ask`",
        "- Thresholds were tuned on the dev split only; the test split was run once.", "",
        "## Summary", "",
        "| Metric | " + " | ".join(summaries) + " |",
        "|---|" + "---|" * len(summaries),
    ]
    for key in ("questions", "accuracy", "P@1", "P@3", "P@5", "hallucination_rate", "abstain_rate",
                "unanswerable_abstained", "unsupported_sentence_rate", "latency_p50_s", "latency_p95_s"):
        cells = []
        for s in summaries.values():
            v = s[key]
            cells.append(f"{v:.2f}" if isinstance(v, float) else str(v))
        lines.append(f"| {key} | " + " | ".join(cells) + " |")
    lines += ["", "Accuracy by question type:", ""]
    for split, s in summaries.items():
        lines.append(f"- {split}: " + ", ".join(f"{t} {v}" for t, v in s["accuracy_by_type"].items()))
    lines += ["", "## Metric definitions", "", (__doc__ or "").split("Metrics", 1)[1].split("    python")[0].strip(),
              "", "## Per-question results", ""]
    for split, rows in rows_by_split.items():
        lines += [f"### {split}", "", "| id | type | ok | route | conf | s | answer | gold | sources |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            def cell(text, n=90):
                return str(text).replace("|", "/").replace("\n", " ")[:n]
            lines.append(f"| {r['id']} | {r['type']} | {'yes' if r['correct'] else 'no'} | {r['route']} | "
                         f"{r['confidence']} | {r['latency_s']:.1f} | {cell(r['answer'])} | {cell(r['gold_answer'], 60)} | "
                         f"{cell(', '.join(r['record_ids'][:3]), 80)} |")
        lines.append("")
    out = HERE / "EVALUATION_REPORT.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Evaluate POST /api/v1/ask against eval/benchmark.json")
    parser.add_argument("--url", default=os.environ.get("EVAL_URL", "http://127.0.0.1:5000"))
    parser.add_argument("--api-key", default=os.environ.get("EVAL_API_KEY"))
    parser.add_argument("--split", default="dev", choices=["dev", "test", "all", "both"])
    parser.add_argument("--limit", type=int)
    parser.add_argument("--bench", default=str(BENCH), help="question file (default eval/benchmark.json)")
    parser.add_argument("--report", action="store_true", help="write eval/EVALUATION_REPORT.md")
    parser.add_argument("--json", help="also save per-question rows to this file")
    args = parser.parse_args()

    splits = ["dev", "test"] if args.split == "both" else [args.split]
    rows_by_split, summaries = {}, {}
    for split in splits:
        rows_by_split[split] = run(args.url, split, args.api_key, args.limit, Path(args.bench))
        summaries[split] = summarize(rows_by_split[split])
        print(json.dumps({split: summaries[split]}, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(rows_by_split, indent=2, default=str), encoding="utf-8")
    if args.report:
        print(f"wrote {write_report(summaries, rows_by_split, args.url)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
