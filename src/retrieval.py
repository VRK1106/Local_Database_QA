"""Hybrid retrieval: BM25 keyword search + dense (bge-small) search, fused with Reciprocal Rank Fusion.

Dense search finds paraphrases; BM25 finds exact tokens the embedder blurs (course codes,
student IDs, company names). An entity linker turns names in the question into the IDs
the record cards carry ("Aarav Patel" -> STU001), so a single-record question finds its row.
"""

from __future__ import annotations

import difflib
import math
import re
import threading
from collections import Counter

from src.embeddings import embed_query
from src.vectorstore import all_chunks, index_version, search

CANDIDATES = 20   # taken from each retriever before fusion
RRF_K = 60        # standard RRF constant: score = sum(1 / (RRF_K + rank))
BM25_K1, BM25_B = 1.5, 0.75

_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
_STOP = set("""a an and are as at be by can do does for from has have how i in is it its me my of on or
the their there this to was what when where which who whom whose why will with you your""".split())


def _stem(token: str) -> str:
    """Light plural folding so 'skills' meets 'skill' (codes and numbers stay as they are)."""
    if len(token) > 3 and token.isalpha():
        if token.endswith("ies"):
            return token[:-3] + "y"
        if token.endswith("s") and not token.endswith("ss"):
            return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class BM25:
    """Okapi BM25 over a fixed list of documents."""

    def __init__(self, docs: list[list[str]]):
        self.docs = docs
        self.lengths = [len(d) for d in docs]
        self.avg = (sum(self.lengths) / len(docs)) if docs else 0.0
        self.tf = [Counter(d) for d in docs]
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str], allowed: list[int]) -> list[tuple[int, float]]:
        out = []
        for i in allowed:
            tf, length, s = self.tf[i], self.lengths[i], 0.0
            for t in query:
                f = tf.get(t)
                if f:
                    s += self.idf[t] * f * (BM25_K1 + 1) / (f + BM25_K1 * (1 - BM25_B + BM25_B * length / (self.avg or 1)))
            if s > 0:
                out.append((i, s))
        return sorted(out, key=lambda t: t[1], reverse=True)


_cache = {"version": None, "chunks": [], "bm25": None, "entities": {}}
_cache_lock = threading.Lock()


def _corpus():
    """Chunks, BM25 index and entity dictionary, rebuilt when the vector index changes."""
    version = index_version()
    with _cache_lock:
        if _cache["version"] != version:
            chunks = all_chunks()
            _cache.update(version=version, chunks=chunks,
                          bm25=BM25([tokenize(c["text"]) for c in chunks]),
                          entities=_entity_names(chunks))
        return _cache["chunks"], _cache["bm25"], _cache["entities"]


# -------------------------------------------------------------------------
# Entity linking
# -------------------------------------------------------------------------

_NAME_FIELD = re.compile(r"; (name|student name|company|course name|module name) ([^;]+)")


def _entity_names(chunks: list[dict]) -> dict[str, set[str]]:
    """{lower-case name: {record keys}} from record cards ('students STU001: ...; name Aarav Patel; ...')."""
    names: dict[str, set[str]] = {}
    for c in chunks:
        rid = c.get("record_id") or ""
        if c.get("kind") != "record" or ":" not in rid:
            continue
        key = rid.split(":", 1)[1].split("|")[0]
        head, _, fields = c["text"].partition(": ")
        for m in _NAME_FIELD.finditer("; " + fields):
            names.setdefault(m.group(2).strip().lower(), set()).add(key)
    return names


def link_entities(question: str, names: dict[str, set[str]] | None = None) -> list[tuple[str, str]]:
    """[(name found, record key)] for names, companies and courses mentioned (typos tolerated)."""
    if names is None:
        names = _corpus()[2]
    words = re.findall(r"[A-Za-z][A-Za-z.&'-]*", question)
    grams = {" ".join(words[i:i + n]).lower() for n in (1, 2, 3, 4) for i in range(len(words) - n + 1)}
    grams = {g for g in grams if len(g) >= 4 and g not in _STOP}
    found = []
    for name, keys in names.items():
        if len(name) < 4:
            continue
        hit = name in grams or (len(name) >= 6 and difflib.get_close_matches(name, grams, n=1, cutoff=0.88))
        if not hit and " " in name:
            # a leading part of a long title ("Data Structures" for "Data Structures and Algorithms")
            hit = any(" " in g and len(g) >= 8 and name.startswith(g + " ") for g in grams)
        if not hit and " " in name:
            # a two-word name matches on its full first + last word (e.g. "Aarav Patel's")
            hit = all(part in {re.sub(r"'s$", "", w.lower()) for w in words} for part in name.split())
        if hit:
            found.extend((name, k) for k in sorted(keys))
    return found


def expand_query(question: str) -> str:
    """The question for keyword search, with each linked name replaced by its record key.

    Replacing (not adding) matters: a name left in would favour tables that repeat the name
    (registrations) over the row asked about (a grade row carries only the student ID).
    """
    links = link_entities(question)
    if not links:
        return question
    name_words = {w for name, _ in links for w in name.split()}
    kept = [w for w in question.split() if re.sub(r"('s|[^\w])+$", "", w.lower()) not in name_words]
    return " ".join(kept + sorted({k for _, k in links}))


# -------------------------------------------------------------------------
# Hybrid search
# -------------------------------------------------------------------------

# Which kinds of chunk each router label is about: those get their fused score raised.
PREFER = {"doc": {None, "faq"}, "record_lookup": {"record"}, "match": {"record"}}
PREFER_BOOST = 1.5


def hybrid_search(question: str, top_k: int = 5, source_filters: list[str] | None = None,
                  visibility: str | None = None, prefer: str | None = None) -> list[dict]:
    """Top top_k chunks by RRF over BM25 and dense rankings, within the same filters as search().
    prefer is the router's label: a policy question favours prose and FAQ entries over table
    rows, a record question favours rows (a soft boost, not a filter)."""
    chunks, bm25, _ = _corpus()
    kind_of = {_hit_key(c): c.get("kind") for c in chunks}
    dense = search(query_embedding=embed_query(question), top_k=CANDIDATES, source_filters=source_filters,
                   threshold=0.0, visibility=visibility)
    allowed = [i for i, c in enumerate(chunks)
               if (not source_filters or c["source"] in source_filters)
               and (visibility is None or c["visibility"] == visibility)]
    expanded = expand_query(question)
    keyword = bm25.scores(tokenize(expanded), allowed)[:CANDIDATES] if bm25 else []
    # A question that names a student, company or course is a lookup: exact keys beat paraphrase.
    keyword_weight = 2.0 if expanded != question else 1.0

    fused: dict[str, dict] = {}
    for rank, hit in enumerate(dense):
        key = _hit_key(hit)
        fused[key] = {**hit, "rrf": 1.0 / (RRF_K + rank + 1), "dense": hit.get("score"), "bm25": None}
    for rank, (i, bm25_score) in enumerate(keyword):
        c = chunks[i]
        key = _hit_key(c)
        entry = fused.setdefault(key, {**{k: c[k] for k in ("text", "source", "page", "chunk_index",
                                                              "visibility", "record_id")}, "score": 0.0, "rrf": 0.0,
                                         "dense": None})
        entry["rrf"] += keyword_weight / (RRF_K + rank + 1)
        entry["bm25"] = bm25_score
    wanted = PREFER.get(prefer)
    if wanted:
        for key, hit in fused.items():
            if kind_of.get(key, None) in wanted:
                hit["rrf"] *= PREFER_BOOST
    ranked = sorted(fused.values(), key=lambda h: h["rrf"], reverse=True)
    hidden = _deleted_students()
    if hidden:
        ranked = [h for h in ranked if not _names_hidden_student(h, hidden)]
    return ranked[:top_k]


def _deleted_students() -> set[str]:
    try:
        from src.auth import deleted_student_ids
        return deleted_student_ids()
    except Exception:
        return set()


_WORD_ID = re.compile(r"[A-Za-z0-9]+")


def _names_hidden_student(hit: dict, hidden: set[str]) -> bool:
    """A table-row chunk keyed by, or naming, a student in the recycle bin."""
    record_id = hit.get("record_id") or ""
    if ":" not in record_id:
        return False  # prose chunk, not a table row
    key = record_id.split(":", 1)[1]
    if any(part.strip().upper() in hidden for part in key.split("|")):
        return True
    return any(w.upper() in hidden for w in _WORD_ID.findall(hit.get("text") or ""))


def _hit_key(hit: dict) -> str:
    return hit.get("record_id") or f"{hit['source']}#{hit.get('page')}#{hit.get('chunk_index')}"
