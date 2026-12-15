"""Train the query router on the train split and report accuracy on the 60 held-out questions.

    python router/train.py
"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.router import load_questions, normalize, train  # noqa: E402


def main() -> int:
    model = train(load_questions("train"))
    test = load_questions("test")
    predicted = model.predict([normalize(q) for q, _ in test])
    wrong = [(q, gold, pred) for (q, gold), pred in zip(test, predicted) if gold != pred]
    accuracy = 1 - len(wrong) / len(test)
    print(f"held-out accuracy: {accuracy:.3f} ({len(test) - len(wrong)}/{len(test)})")
    per_class = Counter(gold for _, gold in test)
    for label in sorted(per_class):
        misses = sum(1 for _, g, _ in wrong if g == label)
        print(f"  {label:<14} {per_class[label] - misses}/{per_class[label]}")
    for q, gold, pred in wrong:
        print(f"  MISS [{gold} -> {pred}] {q}")
    return 0 if accuracy >= 0.95 else 1


if __name__ == "__main__":
    raise SystemExit(main())
