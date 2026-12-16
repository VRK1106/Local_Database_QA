"""
NLI trust layer: fact-check every sentence of an AI answer against the evidence it was given.

How a claim is checked:
  1. Evidence chunks are cut into short premise windows (single sentences and adjacent pairs).
     The small NLI model is far more accurate on sentence-sized premises than on a whole
     chunk, and a long joined premise would be silently truncated at 512 tokens.
  2. For each claim, only the windows that share content words with it are scored (top few).
     This keeps latency low and stops the model from calling unrelated text a "contradiction".
  3. A claim is
       "entailment"    if any relevant window supports it,
       "contradiction" if none supports it and a clearly on-topic window confidently contradicts it,
       "neutral"       otherwise (not found in the evidence = unverified).
     Fragments that are not factual statements (headings, "Here is the answer:") are "skipped",
     the model admitting it does not know is "abstain", and multi-fact conclusions
     ("Therefore you are eligible") are "conclusion". None of these affect the score.
"""
import re
import threading

import nltk
import numpy as np
from sentence_transformers import CrossEncoder

from src import offline_mode

# The punkt_tab tokenizer is baked into the Docker image at build time and fetched locally by
# `python -m src.fetch_models`. If it is missing, fall back to a regex splitter: the app never
# downloads at runtime unless offline mode was explicitly turned off.
_PUNKT_AVAILABLE = True
try:
    nltk.data.find('tokenizers/punkt_tab')
except LookupError:
    _PUNKT_AVAILABLE = False
    if not offline_mode():
        try:
            _PUNKT_AVAILABLE = bool(nltk.download('punkt_tab', quiet=True, raise_on_error=True))
        except Exception:
            _PUNKT_AVAILABLE = False

# Local, offline NLI model. Label order: 0 = contradiction, 1 = entailment, 2 = neutral.
VERIFIER_MODEL_NAME = 'cross-encoder/nli-deberta-v3-small'
CONTRADICTION, ENTAILMENT, NEUTRAL = 0, 1, 2

MAX_EVIDENCE_CHUNKS = 8         # retrieved chunks considered
WINDOWS_PER_CLAIM = 6           # premise windows scored per claim
CONTRADICTION_THRESHOLD = 0.70  # model confidence needed to flag a contradiction
# Share of the claim's content words a window must contain before it may contradict the claim.
# Kept low on purpose: hallucinations are often paraphrases that reuse only one or two topic
# words; windows with zero shared words (unrelated text) never count.
CONTRADICTION_MIN_OVERLAP = 0.1
MIN_CLAIM_WORDS = 3

_STOPWORDS = set("""
a an the and or but if then than so of to in on at by for with from into over under about as is are
was were be been being am do does did done has have had having it its this that these those there here
which who whom whose what when where why how all any each some such no not only own same too very can
will would should could may might must shall i you he she we they me him her us them my your our their
also just more most other into per via based according yes
""".split())

_verifier_model = None
_verifier_lock = threading.Lock()


def get_verifier():
    """The NLI cross-encoder, loaded once under a lock (concurrent loads break torch)."""
    global _verifier_model
    if _verifier_model is None:
        with _verifier_lock:
            if _verifier_model is None:
                _verifier_model = CrossEncoder(VERIFIER_MODEL_NAME)
    return _verifier_model


_MD_NOISE = re.compile(r'(^\s*([#>*\-+]|\d+\.)\s+)|(\*\*|__|`|\|)', re.MULTILINE)


_SOURCE_MARK = re.compile(r'\s*\[\d+(?:\s*,\s*\d+)*\]')


def _clean(text: str) -> str:
    """Strip markdown markers and [n] source markers so the NLI model sees plain sentences."""
    return re.sub(r'\s+', ' ', _MD_NOISE.sub(' ', _SOURCE_MARK.sub('', text))).strip()


_VERDICT_TAG = re.compile(r"\(\s*(not\s+)?(eligible|met|yes|no|ok|pass|fail(ed)?)\s*\)", re.IGNORECASE)


def _hypothesis(claim: str) -> str:
    """Claim text as the NLI model should read it: plain, without '(Eligible)'-style verdict tags."""
    return re.sub(r"\s+", " ", _VERDICT_TAG.sub("", _clean(claim))).strip()


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r'[a-z0-9]+(?:\.[0-9]+)?', text.lower())
            if w not in _STOPWORDS and (len(w) > 2 or w.isdigit())}


def _sentences(text: str) -> list[str]:
    out = []
    for line in re.split(r'\n+', text or ''):
        line = line.strip()
        if not line:
            continue
        sentences = None
        if _PUNKT_AVAILABLE:
            try:
                sentences = nltk.tokenize.sent_tokenize(line)
            except LookupError:
                sentences = None
        if sentences is None:
            sentences = re.split(r'(?<=[.!?])\s+', line)
        merged = []
        for s in (x.strip() for x in sentences if x.strip()):
            # Undo splits after abbreviations such as "B.E. / M.Tech" or "approx. 5".
            if merged and (s[0] in "/,;:)" or s[0].islower()):
                merged[-1] = f"{merged[-1]} {s}"
            else:
                merged.append(s)
        out.extend(merged)
    return out


def split_claims(text: str) -> list[str]:
    """Split an answer into sentence-level claims (lines first, then sentences)."""
    return _sentences(text)


# The model saying it does not know is the opposite of a hallucination: never score it.
_ABSTAIN = re.compile(
    r"\b(not specified|not mentioned|not stated|not provided|not available|cannot be (confirmed|determined|verified)"
    r"|no (explicit |specific )?(information|details)|(does|do|did) not (contain|specify|mention|provide|include|state)"
    r"|(cannot|can't|unable to|could not|couldn't) (confirm|determine|provide|find))\b",
    re.IGNORECASE,
)
# Conclusions combine several facts (record + criteria). A single-premise NLI check cannot judge
# them fairly, so they are shown as conclusions; the facts they rest on are checked one by one.
_CONCLUSION = re.compile(
    r"^\W*(conclusion|in conclusion|therefore|thus|hence|overall|in summary|summary|so,|as a result)\b",
    re.IGNORECASE,
)


def _premise_windows(evidence: list[str]) -> list[tuple[int, str, set[str]]]:
    """(chunk index, window text, content words) for each sentence and adjacent sentence pair."""
    windows = []
    for j, chunk in enumerate(evidence):
        # A leading "[Document title]" line (added at ingestion) is context for every window.
        title = ""
        m = re.match(r"\s*\[([^\]\n]{3,160})\]\s*\n", chunk)
        if m:
            title, chunk = m.group(1).strip(), chunk[m.end():]
        sents = [_clean(s) for s in _sentences(chunk)]
        sents = [s for s in sents if s]
        prefix = f"{title}: " if title else ""
        for k, s in enumerate(sents):
            text = prefix + s
            windows.append((j, text, _content_words(text), s))
            if k + 1 < len(sents):
                pair = f"{prefix}{s} {sents[k + 1]}"
                windows.append((j, pair, _content_words(pair), pair[len(prefix):]))
    return windows


# Evidence for single-value SQL results is written by structured_query.rows_to_evidence as
# "The answer to the question '<question>' is <value>." Numbers are checked exactly, because
# small NLI models are unreliable at numeric reasoning ("no students" vs "0").
_SCALAR_EVIDENCE = re.compile(r"^The answer to the question '(?P<q>.*)' is (?P<v>-?[\d.,]+)\.$", re.DOTALL)
_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)*")
_ZERO_WORDS = re.compile(r"\b(no|none|zero|not any|nobody)\b", re.IGNORECASE)


def _to_float(text: str):
    try:
        return float(text.replace(',', ''))
    except ValueError:
        return None


def _numeric_check(claim: str, evidence: list[str]):
    """Return 'entailment'/'contradiction' for a claim about a single SQL number, or None."""
    if len(evidence) != 1:
        return None
    m = _SCALAR_EVIDENCE.match(evidence[0])
    if not m:
        return None
    value = _to_float(m.group('v'))
    if value is None:
        return None
    question_numbers = {_to_float(n) for n in _NUMBER.findall(m.group('q'))}
    claim_numbers = {_to_float(n) for n in _NUMBER.findall(claim)} - question_numbers - {None}
    if any(abs(n - value) < 1e-6 or abs(round(n, 2) - round(value, 2)) < 1e-6 for n in claim_numbers):
        return "entailment"
    if value == 0 and not claim_numbers and _ZERO_WORDS.search(claim):
        return "entailment"
    if claim_numbers or (value != 0 and _ZERO_WORDS.search(claim)):
        return "contradiction"
    return None


# A verified student record (structured_query) reads "Verified student record for X: field: value; ...".
_RECORD_EVIDENCE = re.compile(r"^Verified student record for [^:]+:\s*(?P<fields>.*)$", re.DOTALL)


def _record_fields(evidence: list[str]) -> list[tuple[int, str, float]]:
    """(evidence index, field name, numeric value) for every numeric field of a student record."""
    out = []
    for j, ev in enumerate(evidence):
        m = _RECORD_EVIDENCE.match(ev)
        if not m:
            continue
        for part in m.group("fields").split(";"):
            name, _, value = part.partition(":")
            number = _to_float(value.strip())
            if name.strip() and number is not None:
                out.append((j, name.strip().lower().replace("_", " "), number))
    return out


def _stem(word: str) -> str:
    return word[:-1] if word.endswith("s") else word


def _record_check(claim: str, evidence: list[str]):
    """(status, evidence index) for a claim stating a record field's value ("Your CGPA is 8.2"),
    checked exactly against the record; None when the claim names no numeric record field."""
    words = {_stem(w) for w in re.findall(r"[a-z]+", claim.lower())}
    numbers = {_to_float(n) for n in _NUMBER.findall(claim)} - {None}
    if not numbers:
        return None
    for j, name, value in _record_fields(evidence):
        if not {_stem(w) for w in name.split()} <= words:
            continue
        if any(abs(n - value) < 1e-6 for n in numbers):
            return "entailment", j
        return "contradiction", j
    return None


def _is_cross_source_comparison(claim: str, evidence: list[str]) -> bool:
    """True when the claim lines up numbers that all appear in the evidence but come from different
    sources, e.g. 'your 88.5% meets the 70% cutoff'. That is a comparison, not a single quoted fact."""
    numbers = {n for n in _NUMBER.findall(claim) if len(n.strip("0.,")) > 0}
    if len(numbers) < 2:
        return False
    homes = []
    for n in numbers:
        where = {j for j, ev in enumerate(evidence) if re.search(rf"(?<![\d.]){re.escape(n)}(?![\d])", ev)}
        if not where:
            return False          # an ungrounded number: let the model check it
        homes.append(where)
    return not set.intersection(*homes)


def _is_checkable(claim: str) -> bool:
    plain = _clean(claim)
    if len(plain.split()) < MIN_CLAIM_WORDS:
        return False
    return not (plain.endswith(':') or plain.endswith('?'))


def _softmax(logits: np.ndarray) -> np.ndarray:
    z = logits - logits.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


CONTRADICTION_SCORE_CAP = 30


def _score(supported: int, contradicted: int, neutral: int) -> int:
    """Share of factual sentences confirmed by the documents (0..100).
    Any contradiction caps the score at CONTRADICTION_SCORE_CAP so it can never look trustworthy."""
    total = supported + contradicted + neutral
    if total == 0:
        return 100
    score = int(round(100 * supported / total))
    return min(score, CONTRADICTION_SCORE_CAP) if contradicted else score


def verify_claims(draft_answer, context_texts):
    """
    Verify each claim of `draft_answer` against `context_texts` (list of evidence strings).

    Returns {"score": int|None, "claims": [{text, status, evidence_index, evidence_text, confidence}],
             "counts": {...}}. score is None when there is no evidence to check against.
    """
    draft_answer = (draft_answer or '').strip()
    evidence = [c.strip() for c in (context_texts or []) if c and c.strip()][:MAX_EVIDENCE_CHUNKS]

    if not draft_answer:
        return {"score": 100, "claims": [], "counts": {}}
    if not evidence:
        return {
            "score": None,
            "claims": [{"text": draft_answer, "status": "neutral", "evidence_index": None,
                        "evidence_text": None, "confidence": 0.0}],
            "counts": {"neutral": 1},
        }

    claims = split_claims(draft_answer)
    windows = _premise_windows(evidence)
    evidence_plain = [_clean(e).lower() for e in evidence]

    # Pick the relevant windows for each checkable claim; batch every pair into one model call.
    plan = {}    # claim index -> list of (window index, overlap)
    pairs = []
    fixed = {}   # claim index -> status decided without the model
    for idx, claim in enumerate(claims):
        if not _is_checkable(claim):
            continue
        if _ABSTAIN.search(claim):
            fixed[idx] = "abstain"
            continue
        if _CONCLUSION.search(_clean(claim)) or _is_cross_source_comparison(_clean(claim), evidence):
            fixed[idx] = "conclusion"
            continue
        words = _content_words(_clean(claim))
        if not words:
            continue
        ranked = sorted(
            ((w, len(words & win_words) / len(words)) for w, (_, _, win_words, _) in enumerate(windows)),
            key=lambda t: t[1], reverse=True,
        )
        chosen = [(w, ov) for w, ov in ranked[:WINDOWS_PER_CLAIM] if ov > 0]
        plan[idx] = chosen
        pairs.extend([windows[w][1], _hypothesis(claim)] for w, _ in chosen)

    probs = _softmax(np.asarray(get_verifier().predict(pairs))) if pairs else np.zeros((0, 3))

    results = []
    counts = {"entailment": 0, "contradiction": 0, "neutral": 0, "abstain": 0, "conclusion": 0, "skipped": 0}
    cursor = 0
    for idx, claim in enumerate(claims):
        if idx not in plan:
            status = fixed.get(idx, "skipped")
            results.append({"text": claim, "status": status, "evidence_index": None,
                            "evidence_text": None, "confidence": 0.0})
            counts[status] += 1
            continue

        chosen = plan[idx]
        p = probs[cursor:cursor + len(chosen)]
        cursor += len(chosen)
        plain = _clean(claim).lower()
        verbatim = next((j for j, ev in enumerate(evidence_plain) if len(plain) > 5 and plain in ev), None)

        status, ev_idx, conf, ev_text = "neutral", None, 0.0, None
        numeric = _numeric_check(_clean(claim), evidence)
        record = _record_check(_clean(claim), evidence)
        if record is not None:
            status, ev_idx, conf, ev_text = record[0], record[1], 1.0, evidence[record[1]]
        elif numeric is not None:
            status, ev_idx, conf, ev_text = numeric, 0, 1.0, evidence[0]
        elif verbatim is not None:
            status, ev_idx, conf = "entailment", verbatim, 1.0
        elif len(chosen):
            labels = p.argmax(axis=-1)
            entail_rows = np.where(labels == ENTAILMENT)[0]
            if entail_rows.size:
                best = int(entail_rows[p[entail_rows, ENTAILMENT].argmax()])
                status, conf = "entailment", float(p[best, ENTAILMENT])
                ev_idx = windows[chosen[best][0]][0]
                ev_text = windows[chosen[best][0]][1]
            else:
                # A claim stating a quantity ("0 backlogs") can only be contradicted by a premise that
                # gives a quantity; a rule without numbers ("cleared backlogs do not count") cannot.
                needs_number = bool(_NUMBER.search(plain))
                on_topic = [r for r, (w, ov) in enumerate(chosen) if ov >= CONTRADICTION_MIN_OVERLAP
                            and (not needs_number or _NUMBER.search(windows[w][3]))]
                if on_topic:
                    best = max(on_topic, key=lambda r: p[r, CONTRADICTION])
                    if p[best, CONTRADICTION] >= CONTRADICTION_THRESHOLD:
                        status, conf = "contradiction", float(p[best, CONTRADICTION])
                        ev_idx = windows[chosen[best][0]][0]
                        ev_text = windows[chosen[best][0]][1]

        counts[status] += 1
        results.append({"text": claim, "status": status, "evidence_index": ev_idx,
                        "evidence_text": ev_text, "confidence": round(conf, 3)})

    checked = counts["entailment"] + counts["contradiction"] + counts["neutral"]
    if checked == 0 and counts["abstain"]:
        # The answer only says the documents do not cover the question: nothing to score, no guess made.
        return {"score": None, "reason": "abstain", "claims": results, "counts": counts}
    return {
        "score": _score(counts["entailment"], counts["contradiction"], counts["neutral"]),
        "claims": results,
        "counts": counts,
    }
