"""One answering pipeline for every client (web UI stream and REST API).

prepare() decides the route and gathers the evidence; answer() runs the model and
returns the API-shaped result. The streaming route calls prepare() and streams the
model's tokens itself, so routing, scoping and citations live only here.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from src.config import DOCUMENTS_DIR, DEFAULT_OLLAMA_MODEL, RECORD_KEY_SEPARATOR
from src.records import make_record_id
from src import matcher
from src.retrieval import hybrid_search
from src.router import CONFIDENT, route
from src.vectorstore import stats
from src.ollama_client import NOT_FOUND, build_rag_prompt, generate_ollama_answer, list_ollama_models
from src.scopes import QueryScope, StudentScope, PublicScope
from src.structured_query import (
    classify_student_query,
    is_aggregate_query,
    is_student_restricted_query,
    execute_universal_structured_query,
    execute_student_scoped_query,
    years_in,
)
from src.trust_layer import verify_claims

DEFAULT_TOP_K = 6  # chunks retrieved per question; fits the model's 4k-token context with room to answer
MAX_TOP_K = 12
SNIPPET_CHARS = 300
MAX_ROW_SOURCES = 20  # cited rows per SQL answer; the full result stays in the evidence text

STUDENT_RESTRICTED_NOTICE = (
    "**Access Restricted:** Institutional aggregates, batch statistics, peer rankings, and other students' "
    "records are confidential and reserved for Placement Officers. "
    "You may ask about placement eligibility criteria, company drives and schedules, "
    "or your own placement profile."
)

ELIGIBILITY_UNAVAILABLE = (
    "I can't check your eligibility right now: the drive criteria or your record are not loaded yet.\n\n"
    "- Ask the Placement Office to upload the latest company drives and student records.\n"
    "- If your record looks wrong or missing, open **Profile** and use **Raise a ticket for wrong information**."
)

_KEY_COLUMN = re.compile(r'^(id|.*_id)$', re.IGNORECASE)


class UnknownUserError(LookupError):
    """The API was given a user_id that matches no student."""


class ModelUnavailableError(RuntimeError):
    """The local model could not produce an answer."""


@dataclass
class Plan:
    """What to answer and from which evidence, before any model text is generated."""
    route: str
    citations: list[dict] = field(default_factory=list)   # evidence, each with a record_id
    context_texts: list[str] = field(default_factory=list)
    prompt: str | None = None            # send to the model, or
    instant_answer: str | None = None    # answer as is, without the model
    show_citations: bool = True          # students see the evidence text but not the citation list
    registry_verified: bool = False      # answer filled from the verified record: nothing to fact-check
    route_confidence: float = 1.0        # router probability for the route taken (1.0 for fixed routes)
    top_relevance: float = 1.0           # best evidence relevance: dense similarity of the top chunk
    question: str = ""

    def context_event(self) -> dict:
        return {
            "type": "context",
            "citations": self.citations if self.show_citations else [],
            "context_texts": self.context_texts,
            "route": self.route,
        }


# -------------------------------------------------------------------------
# Record ids
# -------------------------------------------------------------------------

def _chunk_citation(hit: dict) -> dict:
    return {
        "source": hit["source"],
        "page": hit["page"],
        "score": hit["score"],
        "text": hit["text"],
        "record_id": hit.get("record_id") or make_record_id(file=hit["source"], page=hit.get("page"),
                                                             chunk=hit.get("chunk_index")),
        "dense": hit.get("dense"),  # the two rankings hybrid search fused (shown on /dev/debug)
        "bm25": hit.get("bm25"),
    }


def _sql_row_ids(citation: dict) -> list[tuple[str, str]]:
    """(record_id, snippet) for each row an SQL answer used; the whole table when the rows
    do not carry the table's primary key (counts, averages)."""
    tables = citation.get("tables") or []
    table = tables[0] if tables else "query"
    columns = [str(c) for c in citation.get("columns") or []]
    rows = citation.get("rows") or []
    key_cols = citation.get("key_columns")
    if key_cols is None:  # older citations: guess an id-like column
        key_cols = [next((c for c in columns if _KEY_COLUMN.match(c)), None)]
    idx = [columns.index(c) for c in key_cols if c in columns]
    if not rows or not key_cols or len(idx) != len(key_cols):
        return [(make_record_id(table=t, key="*"), citation["text"]) for t in (tables or [table])]
    out = []
    for row in rows[:MAX_ROW_SOURCES]:
        snippet = "; ".join(f"{c}: {v}" for c, v in zip(columns, row))
        key = RECORD_KEY_SEPARATOR.join(str(row[i]) for i in idx)
        out.append((make_record_id(table=table, key=key), snippet))
    return out


def _with_record_ids(citations: list[dict]) -> list[dict]:
    """Attach a record_id to each citation built by structured_query."""
    out = []
    for c in citations:
        c = dict(c)
        if c.get("record_id"):
            pass  # a record card or FAQ entry already names its row
        elif c.get("kind") == "sql":
            c["record_id"] = _sql_row_ids(c)[0][0]
        elif c.get("table"):
            c["record_id"] = make_record_id(table=c["table"], key=c.get("key"))
        else:
            c["record_id"] = make_record_id(file=c.get("source"), page=c.get("page"), chunk=c.get("chunk_index"))
        out.append(c)
    return out


def api_sources(citations: list[dict]) -> list[dict]:
    """The brief's source list: [{record_id, snippet}], one entry per record."""
    seen, out = set(), []
    for c in citations:
        pairs = _sql_row_ids(c) if c.get("kind") == "sql" else [(c["record_id"], c.get("text", ""))]
        for record_id, snippet in pairs:
            if record_id in seen:
                continue
            seen.add(record_id)
            out.append({"record_id": record_id, "snippet": str(snippet).strip()[:SNIPPET_CHARS]})
    return out


# -------------------------------------------------------------------------
# Scope and routing
# -------------------------------------------------------------------------

def scope_for_api_user(user_id: str | None) -> QueryScope:
    """Student scope when user_id names a student; public-data staff scope when absent."""
    if user_id is None or not str(user_id).strip():
        return PublicScope()
    from src.auth import get_student_record_by_id, get_user_by_username
    uid = str(user_id).strip()
    record = get_student_record_by_id(uid)
    if record:
        return StudentScope(str(record.get("student_id") or uid).strip().upper())
    user = get_user_by_username(uid)
    if user and user.role == "student" and user.active:
        return StudentScope(user.student_id or user.username)
    raise UnknownUserError(uid)


def default_model() -> str:
    return next(iter(list_ollama_models()), DEFAULT_OLLAMA_MODEL)


# The matcher answers eligibility questions only; a 'match' label on, say, "what are the Apex
# selection stages" still goes to the documents.
_MATCH_CUE = re.compile(r"\b(eligib\w*|qualif\w*|shortlist\w*|candidates?|suit\w*|fit|apply|apply to|"
                        r"skill gaps?|gaps?|recommend\w*|rank\w*|best match\w*)\b", re.IGNORECASE)


def _match_plan(question: str, own_student_id: str | None, certainty: float) -> Plan | None:
    """A matching question answered by the rule engine: fixed wording, every rule cited."""
    result = matcher.answer_question(question, own_student_id)
    if not result:
        return None
    text, matches = result
    citations, seen = [], set()
    for m in matches[:40]:
        detail = f"{m.name} ({m.student_id}) for {m.company}: " + "; ".join(
            f"{r.detail} ({'pass' if r.passed else 'fail'})" for r in m.rules)
        for rid in m.record_ids:
            if rid not in seen:
                seen.add(rid)
                citations.append({"source": "placement matcher", "page": 1, "score": 1.0,
                                  "text": detail, "record_id": rid})
    return Plan(route="match", citations=citations, context_texts=[c["text"] for c in citations],
                instant_answer=text, registry_verified=True, route_confidence=certainty)


def _visibility(scope: QueryScope) -> str | None:
    return (scope.chroma_where() or {}).get("visibility")


def _public_sources() -> list[str]:
    return [d["name"] for d in stats().get("source_details", []) if d.get("visibility") == "public"]


def _search_results_text(hits: list[dict], public_only: bool) -> str:
    if public_only:
        out = "### 🔍 Vector Retrieval Results (Public Documents)\n\n"
        for i, c in enumerate(hits, 1):
            out += f"**Match {i}:** `{c['source']}` (Score: {c.get('score', 0):.3f})\n> {c['text'].strip()}\n\n"
        return out
    out = "### 🔍 Vector k-NN Retrieval Results\n\n"
    for i, c in enumerate(hits, 1):
        p_info = f" (Page {c['page']})" if c.get('page') else ""
        out += f"**Match {i}:** `{c['source']}`{p_info} — *Score: {c.get('score', 0):.3f}*\n> {c['text'].strip()}\n\n"
    return out


def prepare(question: str, scope: QueryScope, *, mode: str = "rag", top_k: int = DEFAULT_TOP_K,
            sources: list[str] | None = None, model: str | None = None, skip_sql: bool = False) -> Plan:
    """Route the question within the caller's scope and collect its evidence.
    skip_sql forces the document route (used to compare against a low-certainty SQL answer)."""
    model = model or default_model()
    sources = sources or None
    visibility = _visibility(scope)
    student = scope.sql_mode() == "own_record"
    student_id = scope.bound_student_id()

    label, certainty = route(question) if mode == "rag" else ("doc", 1.0)

    def retrieve():
        return hybrid_search(question, top_k=top_k, source_filters=sources, visibility=visibility, prefer=label)

    # Fact-check mode: no AI answer. Echo the statement with its most related evidence;
    # the browser then runs the NLI trust layer on it.
    if mode == "fact_check":
        hits = retrieve()
        return Plan(route="fact_check", citations=[_chunk_citation(h) for h in hits],
                    context_texts=[h["text"] for h in hits], instant_answer=question,
                    show_citations=not student)

    if label == "out_of_scope" and certainty >= CONFIDENT:
        return Plan(route="out_of_scope", instant_answer=NOT_FOUND, route_confidence=certainty)

    if student and is_student_restricted_query(question, student_id):
        return Plan(route="blocked", instant_answer=STUDENT_RESTRICTED_NOTICE)

    # Placement matching runs on the rule engine over student records, so public callers
    # (who may not see those records) go on to the public documents instead. A student asking
    # about their own eligibility always gets the rules, never free model text over the record.
    own_eligibility = student and classify_student_query(question) == "eligibility"
    wants_match = bool(_MATCH_CUE.search(question)) and (label == "match" or certainty < CONFIDENT or own_eligibility)
    if mode == "rag" and wants_match and not isinstance(scope, PublicScope):
        matched = _match_plan(question, student_id if student else None, certainty)
        if matched:
            return matched
        if own_eligibility:
            # No drive criteria or no record for the rules to check: never let the model guess a verdict.
            return Plan(route="no_data", instant_answer=ELIGIBILITY_UNAVAILABLE, route_confidence=certainty,
                        show_citations=False)

    if student:

        final_prompt, _, _, citations, instant = execute_student_scoped_query(
            query=question, student_id=student_id, documents_dir=DOCUMENTS_DIR, model_name=model)
        if instant:
            return Plan(route="registry", citations=_with_record_ids(citations),
                        context_texts=["Direct Verified Registry Lookup"], instant_answer=instant,
                        registry_verified=True)
        if final_prompt:
            # LLM-synthesised eligibility answer: the real record + circular texts go to the trust layer.
            citations = _with_record_ids(citations)
            return Plan(route="eligibility", citations=citations,
                        context_texts=[c["text"] for c in citations], prompt=final_prompt)

    elif mode == "rag" and not skip_sql and scope.sql_mode() != "none" and (label == "sql" or (certainty < CONFIDENT and is_aggregate_query(question))):
        # Public scope may only aggregate over structured files that are themselves public.
        selected = sources
        if isinstance(scope, PublicScope):
            public = set(_public_sources())
            selected = [s for s in (sources or public) if s in public]
        if selected is None or selected:
            final_prompt, _, _, citations = execute_universal_structured_query(
                query=question, documents_dir=DOCUMENTS_DIR, selected_sources=selected, model_name=model)
            # No usable result (error, or no rows) falls through to document search.
            if final_prompt and citations and citations[0].get("rows"):
                # The SQL rows are the evidence the prose summary is fact-checked against.
                citations = _with_record_ids(citations)
                return Plan(route="sql", citations=citations, route_confidence=certainty,
                            context_texts=[c["text"] for c in citations], prompt=final_prompt)

    if mode == "search_only":
        hits = retrieve()
        if not hits:
            empty = "No relevant public document matches found for this query in the vector store." if student \
                else "No relevant document matches found for this query in the vector store."
            return Plan(route="search_only", instant_answer=empty, show_citations=not student)
        return Plan(route="search_only", citations=[_chunk_citation(h) for h in hits],
                    context_texts=[h["text"] for h in hits],
                    instant_answer=_search_results_text(hits, public_only=student),
                    show_citations=not student)

    if mode == "rag":
        hits = retrieve()
        # A year no retrieved passage mentions: the documents do not cover that period.
        absent = [y for y in years_in(question) if not any(y in h["text"] or y in h["source"] for h in hits)]
        if absent:
            return Plan(route="no_data", citations=[_chunk_citation(h) for h in hits], instant_answer=NOT_FOUND,
                        route_confidence=certainty, show_citations=not student)
        return Plan(route="rag", citations=[_chunk_citation(h) for h in hits], route_confidence=certainty,
                    top_relevance=max((h.get("score") or 0.0 for h in hits), default=0.0),
                    context_texts=[h["text"] for h in hits], prompt=build_rag_prompt(question, hits),
                    show_citations=not student)

    # Plain chat with the model, no retrieval.
    return Plan(route="chat", prompt=question, show_citations=not student)


# -------------------------------------------------------------------------
# Full answer
# -------------------------------------------------------------------------

# Grounding thresholds. ABSTAIN_BELOW and RELEVANCE_FLOOR were tuned on the dev split only.
ABSTAIN_BELOW = 0.45     # combined confidence under this -> abstain
RELEVANCE_FLOOR = 0.55   # best retrieved chunk's dense similarity under this -> nothing relevant found
MAX_ABSTAIN_SOURCES = 3  # "closest sources" shown with an abstention
_KEPT = {"entailment", "abstain", "conclusion", "skipped"}


@dataclass
class Grounded:
    text: str
    confidence: float
    claims: list | None = None
    dropped: int = 0          # sentences removed because the evidence did not support them
    abstained: bool = False
    reason: str = ""          # why it abstained (shown on /dev/debug)


def ground(plan: Plan, text: str) -> Grounded:
    """Check the model's answer against the plan's evidence, drop unsupported sentences, score it,
    and abstain when the answer is not supported or nothing relevant was retrieved.

    confidence = 0.5 * share of checked sentences the NLI model finds supported
               + 0.3 * relevance of the best evidence (dense similarity; 1.0 for SQL rows and records)
               + 0.2 * router certainty for the route taken
    """
    if plan.route == "out_of_scope":
        return Grounded(NOT_FOUND, 0.0, abstained=True, reason="router: out of scope")
    if plan.route == "no_data":
        return Grounded(text or NOT_FOUND, 0.0, abstained=True,
                        reason="no data for that period or record")  # the plan's own "data missing" wording
    if plan.registry_verified or plan.route == "blocked":
        return Grounded(text, 1.0)  # fixed text, not model output
    if plan.instant_answer is not None:
        return Grounded(text, round(plan.top_relevance, 3))  # search results / fact-check echo
    if not plan.context_texts or not text.strip():
        return Grounded(NOT_FOUND, 0.0, abstained=True, reason="no evidence or empty answer")

    if plan.route == "sql":
        return _ground_sql(plan, text)
    try:
        result = verify_claims(text, plan.context_texts)
    except Exception as e:
        print(f"[PIPELINE] Trust layer unavailable: {e}")
        return Grounded(NOT_FOUND, 0.0, abstained=True, reason="fact-check model unavailable")
    claims = result.get("claims") or []
    if result.get("reason") == "abstain":
        return Grounded(NOT_FOUND, 0.0, claims, abstained=True,
                        reason="model said it does not know")

    counts = result.get("counts") or {}
    checked = sum(counts.get(k, 0) for k in ("entailment", "contradiction", "neutral"))
    supported = counts.get("entailment", 0) / checked if checked else 0.0
    kept = [c for c in claims if c["status"] in _KEPT]
    dropped = len(claims) - len(kept)
    relevance = max(0.0, min(1.0, plan.top_relevance))
    confidence = round(0.5 * supported + 0.3 * relevance + 0.2 * plan.route_confidence, 3)

    nothing_supported = not any(c["status"] in ("entailment", "conclusion") for c in kept)
    off_topic = plan.route == "rag" and relevance < RELEVANCE_FLOOR
    if nothing_supported or off_topic or confidence < ABSTAIN_BELOW:
        reason = ("no sentence supported by the evidence" if nothing_supported else
                  f"best chunk relevance {relevance:.2f} < {RELEVANCE_FLOOR}" if off_topic else
                  f"confidence {confidence:.2f} < {ABSTAIN_BELOW}")
        return Grounded(NOT_FOUND, min(confidence, ABSTAIN_BELOW), claims, dropped, abstained=True, reason=reason)
    final = _join_claims([c["text"] for c in kept]) if dropped else text
    return Grounded(final, confidence, claims, dropped)


_LIST_ITEM = re.compile(r"^\s*([-*•]|\d{1,2}[.)])\s")


def _join_claims(sentences: list[str]) -> str:
    """Rejoin the kept sentences; list items stay on their own lines so a list stays a list."""
    out = ""
    for s in sentences:
        out += ("\n" if _LIST_ITEM.match(s) else " ") + s if out else s
    return out


_NUMBER = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in _NUMBER.findall(text)]


def _ground_sql(plan: Plan, text: str) -> Grounded:
    """SQL answers are checked against the result rows, not with NLI: a sentence is supported when
    every number in it is a value from the rows (or from the question), and it names a row value
    or a number. NLI reads 'ctc_lpa is 22.0' poorly; exact values are the stronger test here."""
    from src.trust_layer import split_claims
    citation = plan.citations[0] if plan.citations else {}
    rows = citation.get("rows") or []
    values = [v for row in rows for v in row if v is not None]
    allowed = {round(float(v), 2) for v in values if isinstance(v, (int, float))} | {float(len(rows))}
    allowed |= {round(n, 2) for n in _numbers(plan.question)} | {round(n, 2) for v in values
                                                                 if isinstance(v, str) for n in _numbers(v)}
    words = {str(v).lower() for v in values if isinstance(v, str) and len(str(v)) > 1}
    claims, kept = [], []
    for sentence in split_claims(text):
        nums = [round(n, 2) for n in _numbers(sentence)]
        names_value = any(w in sentence.lower() for w in words)
        ok = (nums or names_value) and all(
            any(abs(n - a) <= max(0.01, abs(a) * 0.005) for a in allowed) for n in nums)
        claims.append({"text": sentence, "status": "entailment" if ok else "neutral", "evidence_index": 0,
                       "evidence_text": citation.get("text"), "confidence": 1.0 if ok else 0.0})
        if ok:
            kept.append(sentence)
    supported = len(kept) / len(claims) if claims else 0.0
    confidence = round(0.5 * supported + 0.3 * 1.0 + 0.2 * plan.route_confidence, 3)
    dropped = len(claims) - len(kept)
    if not kept or confidence < ABSTAIN_BELOW:
        reason = "no sentence matches the SQL rows" if not kept else f"confidence {confidence:.2f} < {ABSTAIN_BELOW}"
        return Grounded(NOT_FOUND, min(confidence, ABSTAIN_BELOW), claims, dropped, abstained=True, reason=reason)
    return Grounded(_join_claims(kept) if dropped else text, confidence, claims, dropped)


def answer(question: str, user_id: str | None = None, *, scope: QueryScope | None = None,
           model: str | None = None, mode: str = "rag", top_k: int = DEFAULT_TOP_K,
           sources: list[str] | None = None) -> dict:
    """Answer one question end to end.

    Returns {answer, sources: [{record_id, snippet}], confidence, route, route_confidence,
    latency_ms, claims, dropped, abstained}. Raises UnknownUserError for a user_id that is not
    a student, ModelUnavailableError when the local model cannot answer.
    """
    started = time.perf_counter()
    scope = scope or scope_for_api_user(user_id)
    model = model or default_model()
    def run(plan: Plan) -> Grounded:
        plan.question = question
        if plan.instant_answer is not None:
            return ground(plan, plan.instant_answer)
        try:
            text = generate_ollama_answer(plan.prompt, model, strict=True)
        except RuntimeError as e:
            raise ModelUnavailableError(str(e)) from e
        return ground(plan, text)

    plan = prepare(question, scope, mode=mode, top_k=top_k, sources=sources, model=model)
    grounded = run(plan)
    if plan.route == "sql" and (plan.route_confidence < CONFIDENT or grounded.abstained):
        # The router was unsure, or the rows did not support the answer: try the documents too
        # and keep whichever answer is better supported.
        doc_plan = prepare(question, scope, mode=mode, top_k=top_k, sources=sources, model=model, skip_sql=True)
        doc_grounded = run(doc_plan)
        if not doc_grounded.abstained and (grounded.abstained or doc_grounded.confidence > grounded.confidence):
            plan, grounded = doc_plan, doc_grounded
    sources_out = api_sources(plan.citations)
    if grounded.abstained:
        sources_out = sources_out[:MAX_ABSTAIN_SOURCES]  # the closest records, for the reader to check
    return {
        "answer": grounded.text,
        "sources": sources_out,
        "confidence": grounded.confidence,
        "route": plan.route,
        "route_confidence": round(plan.route_confidence, 3),
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "claims": grounded.claims,
        "dropped": grounded.dropped,
        "abstained": grounded.abstained,
    }
