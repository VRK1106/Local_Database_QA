"""Query router: a small self-trained classifier (TF-IDF word + character n-grams, logistic
regression) that sends each question to one route:

  sql            counts, averages, extremes, filtered lists      -> text-to-SQL over the records DB
  record_lookup  one fact about one named record                 -> hybrid search over record cards
  doc            policies, FAQ, circulars                        -> hybrid search over documents
  match          placement eligibility and skill gaps            -> (until the matcher exists) search
  out_of_scope   not about AMYPO's records                       -> abstain

Trained at first use from router/questions.csv (300 labelled questions; well under a second),
so there is no binary model file to keep in sync. `python router/train.py` reports held-out accuracy.
"""

from __future__ import annotations

import csv
import re
import threading
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "router" / "questions.csv"
LABELS = ("sql", "record_lookup", "doc", "match", "out_of_scope")
CONFIDENT = 0.6   # below this the pipeline also tries the other route (see pipeline.prepare)

_model = None
_lock = threading.Lock()


def load_questions(split: str | None = None) -> list[tuple[str, str]]:
    with open(DATA, encoding="utf-8", newline="") as f:
        return [(r["question"], r["label"]) for r in csv.DictReader(f) if split is None or r["split"] == split]


_IDS = [(re.compile(r"\bSTU\d+\b", re.I), " studentid "), (re.compile(r"\bAMY\d+\b", re.I), " coursecode "),
        (re.compile(r"\bM\d{3}-\d\b", re.I), " modulecode ")]


def normalize(question: str) -> str:
    """Replace student, course and module IDs with placeholders, so the router learns the
    question's shape rather than which ID it named."""
    text = question.strip()
    for pattern, token in _IDS:
        text = pattern.sub(token, text)
    return text


def train(examples: list[tuple[str, str]]):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline
    features = FeatureUnion([
        ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)),
        ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, lowercase=True)),
    ])
    model = Pipeline([("features", features), ("clf", LogisticRegression(C=10.0, max_iter=2000))])
    model.fit([normalize(q) for q, _ in examples], [label for _, label in examples])
    return model


def _get_model():
    global _model
    with _lock:
        if _model is None:
            _model = train(load_questions("train"))
        return _model


def route(question: str) -> tuple[str, float]:
    """(label, probability of that label)."""
    model = _get_model()
    probs = model.predict_proba([normalize(question)])[0]
    best = int(probs.argmax())
    return str(model.classes_[best]), float(probs[best])
