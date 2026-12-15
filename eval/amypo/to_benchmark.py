"""Convert AMYPO's benchmark questions into eval/benchmark.json format, so eval/run_eval.py
scores them with the same metrics.

Accepts a JSON list or a CSV. Column / key names are matched loosely:
  question                      question | query | q
  expected answer               expected_answer | answer | gold | gold_answer
  expected record ids (opt.)    record_ids | sources | gold_record_ids   (list, or ';' / ',' separated)
  type (optional)               type | category   ("unanswerable" marks a question to abstain on)

    python eval/amypo/to_benchmark.py amypo_questions.csv eval/amypo/benchmark_amypo.json
    python eval/run_eval.py --bench eval/amypo/benchmark_amypo.json --split test --report
"""

import csv
import json
import re
import sys
from pathlib import Path

KEYS = {
    "question": ("question", "query", "q"),
    "gold_answer": ("expected_answer", "answer", "gold", "gold_answer", "expected"),
    "gold_record_ids": ("record_ids", "sources", "gold_record_ids", "source_ids"),
    "type": ("type", "category"),
}


def pick(row: dict, names) -> str:
    lowered = {k.strip().lower(): v for k, v in row.items()}
    for n in names:
        if lowered.get(n) not in (None, ""):
            return lowered[n]
    return ""


def load(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return data["questions"] if isinstance(data, dict) and "questions" in data else data
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def convert(rows: list[dict]) -> list[dict]:
    out = []
    for i, row in enumerate(rows, 1):
        ids = pick(row, KEYS["gold_record_ids"])
        if isinstance(ids, str):
            ids = [x.strip() for x in re.split(r"[;,]", ids) if x.strip()]
        gold = str(pick(row, KEYS["gold_answer"]))
        number = None
        if re.fullmatch(r"-?\d+(\.\d+)?", gold.strip()):
            number = float(gold)
        qtype = str(pick(row, KEYS["type"]) or "amypo").lower()
        out.append({"id": f"A{i:03d}", "question": str(pick(row, KEYS["question"])),
                    "type": "unanswerable" if "unanswer" in qtype else ("sql" if number is not None else qtype),
                    "split": "test", "scope": "staff", "gold_answer": gold, "gold_number": number,
                    "gold_record_ids": list(ids)})
    return out


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    rows = convert(load(Path(sys.argv[1])))
    Path(sys.argv[2]).write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(rows)} questions -> {sys.argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
