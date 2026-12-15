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
from src.retrieval import hybrid_search
from src.router import CONFIDENT, route
from src.vectorstore import stats
from src.ollama_client import build_rag_prompt, generate_ollama_answer, list_ollama_models
from src.scopes import QueryScope, StudentScope, PublicScope
from src.structured_query import (
    is_aggregate_query,
    is_student_restricted_query,
    execute_universal_structured_query,
    execute_student_scoped_query,
)
from src.trust_layer import verify_claims

DEFAULT_TOP_K = 6  # chunks retrieved per question; fits the model's 4k-token context with room to answer
MAX_TOP_K = 12
SNIPPET_CHARS = 300
MAX_ROW_SOURCES = 20  # cited rows per SQL answer; the full result stays in the evidence text

NOT_FOUND = "I could not find this in AMYPO's records."

STUDENT_RESTRICTED_NOTICE = (
    "**Access Restricted:** Institutional aggregates, batch statistics, peer rankings, and other students' "
    "records are confidential and reserved for Placement Officers. "
    "You may ask about placement eligibility criteria, company drives and schedules, "
    "or your own placement profile."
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
            sources: list[str] | None = None, model: str | None = None) -> Plan:
    """Route the question within the caller's scope and collect its evidence."""
    model = model or default_model()
    sources = sources or None
    visibility = _visibility(scope)
    student = scope.sql_mode() == "own_record"
    student_id = scope.bound_student_id()

    def retrieve():
        return hybrid_search(question, top_k=top_k, source_filters=sources, visibility=visibility)

    # Fact-check mode: no AI answer. Echo the statement with its most related evidence;
    # the browser then runs the NLI trust layer on it.
    if mode == "fact_check":
        hits = retrieve()
        return Plan(route="fact_check", citations=[_chunk_citation(h) for h in hits],
                    context_texts=[h["text"] for h in hits], instant_answer=question,
                    show_citations=not student)

    label, certainty = route(question) if mode == "rag" else ("doc", 1.0)
    if label == "out_of_scope" and certainty >= CONFIDENT:
        return Plan(route="out_of_scope", instant_answer=NOT_FOUND, route_confidence=certainty)

    if student:
        if is_student_restricted_query(question, student_id):
            return Plan(route="blocked", instant_answer=STUDENT_RESTRICTED_NOTICE)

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

    elif mode == "rag" and (label == "sql" or (certainty < CONFIDENT and is_aggregate_query(question))):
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
        return Plan(route="rag", citations=[_chunk_citation(h) for h in hits], route_confidence=certainty,
                    context_texts=[h["text"] for h in hits], prompt=build_rag_prompt(question, hits),
                    show_citations=not student)

    # Plain chat with the model, no retrieval.
    return Plan(route="chat", prompt=question, show_citations=not student)


# -------------------------------------------------------------------------
# Full answer
# -------------------------------------------------------------------------

def _confidence(plan: Plan, text: str) -> tuple[float, list | None]:
    """Share of the answer's claims the NLI trust layer finds in the evidence (0.0-1.0)."""
    if plan.route == "out_of_scope":
        return 0.0, None  # an abstention, not an answer
    if plan.registry_verified or plan.route == "blocked":
        return 1.0, None  # fixed text, not model output
    if not plan.context_texts or not text.strip():
        return 0.0, None
    try:
        result = verify_claims(text, plan.context_texts)
    except Exception as e:
        print(f"[PIPELINE] Trust layer unavailable: {e}")
        return 0.0, None
    score = result.get("score")
    return (round(score / 100.0, 3) if score is not None else 0.0), result.get("claims")


def answer(question: str, user_id: str | None = None, *, scope: QueryScope | None = None,
           model: str | None = None, mode: str = "rag", top_k: int = DEFAULT_TOP_K,
           sources: list[str] | None = None) -> dict:
    """Answer one question end to end.

    Returns {answer, sources: [{record_id, snippet}], confidence, route, latency_ms, claims}.
    Raises UnknownUserError for a user_id that is not a student, ModelUnavailableError when
    the local model cannot answer.
    """
    started = time.perf_counter()
    scope = scope or scope_for_api_user(user_id)
    model = model or default_model()
    plan = prepare(question, scope, mode=mode, top_k=top_k, sources=sources, model=model)

    if plan.instant_answer is not None:
        text = plan.instant_answer
    else:
        try:
            text = generate_ollama_answer(plan.prompt, model, strict=True)
        except RuntimeError as e:
            raise ModelUnavailableError(str(e)) from e

    confidence, claims = _confidence(plan, text)
    return {
        "answer": text,
        "sources": api_sources(plan.citations),
        "confidence": confidence,
        "route": plan.route,
        "route_confidence": round(plan.route_confidence, 3),
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "claims": claims,
    }
