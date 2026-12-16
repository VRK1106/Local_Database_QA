"""Developer console helpers: PII masking, service status, question debugging, eval runs.

Every value these helpers hand to a /dev page is a count, a name of a file or table, or text
passed through mask_pii(). Nothing here reads a student record for display.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

from src.config import BASE_DIR

STARTED_AT = time.time()

# -------------------------------------------------------------------------
# PII masking
# -------------------------------------------------------------------------

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d\s-]{8,}\d(?!\w)(?!\.\d)")
# A roll number: letters and digits together, at least 5 long, with 2+ digits (STU001, 1RV20CS001).
_ROLL = re.compile(r"\b(?=[A-Za-z0-9]*\d[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{5,}\b")
_GRADE = re.compile(r"\b(cgpa|gpa|backlogs?)([\s=:]+(?:(?:is|of|was)\s+)?)(\d+(?:\.\d+)?)", re.IGNORECASE)
_MASKED = "***"


def _mask_roll(match: re.Match) -> str:
    token = match.group(0)
    if token.isdigit():
        return token
    return f"{token[:3].upper()}***{token[-1]}"


def _mask_phone(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if len(digits) < 10:
        return match.group(0)
    return "*" * (len(digits) - 2) + digits[-2:]


def student_names() -> list[str]:
    """Every name (and each name part of 4+ letters) in student_records, longest first."""
    try:
        from src.auth import get_all_student_records
        names = {str(r.get("name") or "").strip() for r in get_all_student_records(include_deleted=True)}
    except Exception:
        names = set()
    parts = set()
    for name in names:
        if name:
            parts.add(name)
            parts.update(p for p in re.split(r"\s+", name) if len(p) >= 4 and p.isalpha())
    return sorted(parts, key=len, reverse=True)


def name_pattern(names: list[str] | None = None) -> re.Pattern | None:
    names = student_names() if names is None else names
    if not names:
        return None
    return re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b", re.IGNORECASE)


def mask_pii(text, names: re.Pattern | None | bool = True) -> str:
    """Mask emails, phone numbers, roll numbers, grades and known student names in one line.

    names: a compiled pattern from name_pattern(), None to skip names, or True to build one now.
    """
    if text is None:
        return ""
    out = str(text)
    out = _EMAIL.sub(lambda m: m.group(0)[0] + "***@***", out)
    out = _PHONE.sub(_mask_phone, out)
    out = _GRADE.sub(lambda m: m.group(1) + m.group(2) + _MASKED, out)
    pattern = name_pattern() if names is True else names
    if pattern is not None:
        out = pattern.sub(lambda m: " ".join(p[0].upper() + "***" for p in m.group(0).split()), out)
    out = _ROLL.sub(_mask_roll, out)
    return out


def mask_lines(lines, names: re.Pattern | None | bool = True) -> list[str]:
    pattern = name_pattern() if names is True else names
    return [mask_pii(line, pattern) for line in lines]


# -------------------------------------------------------------------------
# Last error (set by the app's exception hook)
# -------------------------------------------------------------------------

_last_error: dict | None = None


def record_error(exc: BaseException, where: str = "") -> None:
    global _last_error
    _last_error = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "where": where, "type": type(exc).__name__,
                   "message": mask_pii(str(exc), None)[:300]}


def last_error() -> dict | None:
    return _last_error


# -------------------------------------------------------------------------
# Service status (counts only)
# -------------------------------------------------------------------------

def _check(fn):
    try:
        return fn()
    except Exception as e:
        return {"ok": False, "detail": f"{type(e).__name__}: {mask_pii(str(e), None)[:160]}"}


def service_status() -> dict:
    """Ollama, Chroma, NLI, Whisper and auth DB status plus RAM and uptime. No model is loaded here."""
    from src.ollama_client import check_ollama_health, list_ollama_models
    from src.config import DEFAULT_OLLAMA_MODEL, AUTH_DB_PATH

    def ollama():
        ok = check_ollama_health()
        models = list_ollama_models() if ok else []
        return {"ok": bool(ok), "detail": f"{len(models)} model(s); default '{DEFAULT_OLLAMA_MODEL}' "
                                          f"{'present' if DEFAULT_OLLAMA_MODEL in models else 'missing'}"}

    def chroma():
        from src.vectorstore import stats
        s = stats()
        return {"ok": True, "detail": f"{s.get('sources', 0)} documents, {s.get('total_chunks', 0)} chunks"}

    def nli():
        from src import trust_layer
        loaded = trust_layer._verifier_model is not None
        return {"ok": True, "detail": f"{trust_layer.VERIFIER_MODEL_NAME} ({'loaded' if loaded else 'loads on first use'})"}

    def whisper():
        if os.environ.get("VOICE_ENABLED", "1") == "0":
            return {"ok": True, "detail": "voice input turned off"}
        from src import stt
        return {"ok": True, "detail": f"{stt.WHISPER_MODEL} ({'loaded' if stt._model is not None else 'loads on first use'})"}

    def auth_db():
        from src.auth import get_db_connection
        conn = get_db_connection()
        try:
            users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            conn.close()
        size = Path(AUTH_DB_PATH).stat().st_size if Path(AUTH_DB_PATH).exists() else 0
        return {"ok": True, "detail": f"{users} accounts, {size // 1024} KB"}

    from src.memory_utils import get_process_memory_mb
    return {
        "services": {name: _check(fn) for name, fn in
                     (("Ollama", ollama), ("Chroma", chroma), ("NLI fact-check", nli),
                      ("Whisper voice", whisper), ("Auth DB", auth_db))},
        "memory": _check(get_process_memory_mb),
        "uptime_s": int(time.time() - STARTED_AT),
        "last_error": last_error(),
    }


def counts() -> dict:
    """Row counts for the dashboard. Numbers only."""
    from src.auth import get_db_connection
    conn = get_db_connection()
    try:
        by_role = {r[0]: r[1] for r in conn.execute("SELECT role, COUNT(*) FROM users GROUP BY role").fetchall()}
        tickets_open = conn.execute("SELECT COUNT(*) FROM tickets WHERE status IN ('open', 'in_progress')").fetchone()[0]
        audit_rows = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    finally:
        conn.close()
    return {"users_by_role": by_role, "tickets_open": tickets_open, "audit_rows": audit_rows}


# -------------------------------------------------------------------------
# Config (read-only, secrets masked)
# -------------------------------------------------------------------------

_SECRET_NAME = re.compile(r"SECRET|TOKEN|PASSWORD|PASSWD|KEY|CREDENTIAL", re.IGNORECASE)
_URL_PASSWORD = re.compile(r"(://[^:/@]+:)[^@]+(@)")


def config_view() -> list[tuple[str, str]]:
    """(name, value) for every setting in src.config; secrets are shown as set / not set."""
    from src import config
    rows = []
    for name in sorted(dir(config)):
        if not name.isupper() or name.startswith("_"):
            continue
        value = getattr(config, name)
        if callable(value):
            continue
        if _SECRET_NAME.search(name):
            shown = "****** (set)" if value else "(not set)"
        else:
            shown = _URL_PASSWORD.sub(r"\1••••\2", str(value))
        rows.append((name, shown))
    return rows


# -------------------------------------------------------------------------
# Background jobs (re-index, eval): one run of each at a time
# -------------------------------------------------------------------------

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def job_status(name: str) -> dict:
    return dict(_jobs.get(name) or {"state": "idle"})


def start_job(name: str, fn, *args) -> bool:
    """Run fn(progress, *args) in a thread. False when a run of this job is already going."""
    with _jobs_lock:
        if (_jobs.get(name) or {}).get("state") == "running":
            return False
        job = {"state": "running", "started": time.strftime("%Y-%m-%d %H:%M:%S"), "progress": "", "error": None}
        _jobs[name] = job

    def progress(text: str):
        job["progress"] = mask_pii(text, None)

    def run():
        try:
            job["result"] = fn(progress, *args)
            job["state"] = "done"
        except Exception as e:
            record_error(e, f"job {name}")
            job["state"], job["error"] = "failed", f"{type(e).__name__}: {mask_pii(str(e), None)[:200]}"
        job["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")

    threading.Thread(target=run, name=f"dev-{name}", daemon=True).start()
    return True


# -------------------------------------------------------------------------
# Index overview (file and table shapes only, no rows)
# -------------------------------------------------------------------------

def index_overview(documents_dir: Path) -> dict:
    from src.vectorstore import stats
    from src import records
    s = stats()
    docs = []
    for d in s.get("source_details") or []:
        path = Path(documents_dir) / d["name"]
        docs.append({"name": d["name"], "size_kb": round(path.stat().st_size / 1024, 1) if path.is_file() else None,
                     "chunks": d["chunks"], "visibility": d.get("visibility")})
    try:
        tables = [{"table": e["table"], "source": e["source"], "rows": e["row_count"],
                   "columns": [(c["name"], c["type"]) for c in e["columns"]]} for e in records.catalog()]
    except Exception:
        tables = []
    return {"docs": docs, "tables": tables, "total_chunks": s.get("total_chunks", 0)}


def reindex(progress, documents_dir: Path, who: str = "system") -> dict:
    """Back up, then rebuild the vector index and records DB from documents/ (same code as
    `python -m src.ingest --rebuild`). A failed backup stops the rebuild."""
    from src import backup
    from src.ingest import sync_documents
    progress("Backing up before re-index...")
    safety = backup.create_backup("pre-reindex", who)
    lines = []

    def log(msg):
        lines.append(msg)
        progress(msg)

    sync_documents(Path(documents_dir), rebuild=True, log=log)
    from src.vectorstore import invalidate_stats_cache
    invalidate_stats_cache()
    return {"log_lines": len(lines), "backup": safety["name"]}


# -------------------------------------------------------------------------
# Question debugger
# -------------------------------------------------------------------------

DEBUG_ROLES = ("student", "placement")
ROW_ROUTES = {"sql", "match", "registry", "eligibility"}  # answers built from table rows


def _is_row(citation: dict) -> bool:
    """A table row (record id 'table:key'), as opposed to a prose chunk ('file#p1#c0')."""
    return ":" in str(citation.get("record_id") or "") or citation.get("kind") == "sql"


def _scope_for_debug(role: str):
    from src.auth import VIEW_AS_STUDENT_ID
    from src.scopes import PlacementScope, StudentScope
    if role == "student":
        return StudentScope(VIEW_AS_STUDENT_ID)
    if role == "placement":
        return PlacementScope()
    raise ValueError("Test-as role must be the demo student or the demo officer.")


def debug_question(question: str, role: str, top_k: int = 6, generate: bool = True) -> dict:
    """Run one question through pipeline.prepare/ground as the demo student or officer and report
    each step: router pick, SQL, top chunks with BM25 and dense scores, fact-check verdict,
    abstain reason and timings.

    Table rows are never shown: a row chunk shows only its masked record id, and when the
    evidence holds rows the answer and claim texts are hidden (only verdicts are kept). Prose
    chunks and answers are shown with names, roll numbers, contacts and grades masked."""
    from src import pipeline
    from src.router import route
    from src.ollama_client import generate_ollama_answer

    scope = _scope_for_debug(role)
    names = name_pattern()
    timings = {}

    t = time.perf_counter()
    label, certainty = route(question)
    timings["router_ms"] = int((time.perf_counter() - t) * 1000)

    t = time.perf_counter()
    plan = pipeline.prepare(question, scope, top_k=top_k)
    timings["prepare_ms"] = int((time.perf_counter() - t) * 1000)
    plan.question = question

    sql, sql_columns, sql_rows = None, [], 0
    chunks = []
    for c in plan.citations:
        if c.get("kind") == "sql" or c.get("sql"):
            sql = mask_pii(c.get("sql"), names)
            sql_columns = c.get("columns") or []
            sql_rows = len(c.get("rows") or [])
        else:
            row = _is_row(c)
            chunks.append({"source": c.get("source"), "page": c.get("page"),
                           "dense": c.get("dense", c.get("score")), "bm25": c.get("bm25"),
                           "text": f"[table row {mask_pii(c.get('record_id'), names)}: values hidden]" if row
                           else mask_pii((c.get("text") or "")[:240], names)})
    rows_in_evidence = plan.route in ROW_ROUTES or any(_is_row(c) for c in plan.citations)
    answer_text, model_error = None, None
    t = time.perf_counter()
    if plan.instant_answer is not None:
        answer_text = plan.instant_answer
    elif generate:
        try:
            answer_text = generate_ollama_answer(plan.prompt, pipeline.default_model(), strict=True)
        except Exception as e:
            model_error = f"{type(e).__name__}: {mask_pii(str(e), names)[:200]}"
    timings["model_ms"] = int((time.perf_counter() - t) * 1000)

    grounded = None
    if answer_text is not None:
        t = time.perf_counter()
        grounded = pipeline.ground(plan, answer_text)
        timings["fact_check_ms"] = int((time.perf_counter() - t) * 1000)

    hidden = "[hidden: built from table rows]"
    claims = [{"text": hidden if rows_in_evidence else mask_pii(c.get("text"), names), "status": c.get("status")}
              for c in ((grounded.claims if grounded else None) or [])]
    shown = grounded.text if grounded else (answer_text or "")
    return {
        "question": mask_pii(question, names),
        "role": role,
        "router": {"label": label, "certainty": round(certainty, 3)},
        "route": plan.route,
        "sql": sql,
        "sql_columns": sql_columns,
        "sql_rows": sql_rows,
        "chunks": chunks,
        "answer": (f"{hidden} ({len(shown)} characters)" if rows_in_evidence and shown
                   else mask_pii(shown, names)),
        "rows_in_evidence": rows_in_evidence,
        "confidence": grounded.confidence if grounded else None,
        "abstained": grounded.abstained if grounded else None,
        "abstain_reason": grounded.reason if grounded else (model_error and "model unavailable"),
        "claims": claims,
        "model_error": model_error,
        "timings": timings,
    }


# -------------------------------------------------------------------------
# Gold-set evaluation (in process; eval/run_eval.py's scoring)
# -------------------------------------------------------------------------

EVAL_RESULT_PATH = Path(os.environ.get("DEV_EVAL_RESULT") or BASE_DIR / "logs" / "dev_eval_last.json")


def _run_eval_module():
    spec = importlib.util.spec_from_file_location("run_eval", BASE_DIR / "eval" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_eval(progress, split: str = "dev", limit: int | None = None, answer_fn=None,
             result_path: Path | None = None) -> dict:
    """Answer each gold question with pipeline.answer() (no HTTP self-call) and score it with
    run_eval.correct()/summarize(). Saves the run; returns it with a diff against the last run."""
    from src import pipeline
    ev = _run_eval_module()
    answer_fn = answer_fn or (lambda q: pipeline.answer(q))
    result_path = Path(result_path or EVAL_RESULT_PATH)
    questions = [q for q in json.loads(ev.BENCH.read_text(encoding="utf-8")) if split in ("all", q["split"])]
    questions = questions[:limit] if limit else questions

    rows = []
    for i, q in enumerate(questions, 1):
        progress(f"{i}/{len(questions)} {q['id']}")
        started = time.perf_counter()
        try:
            body = answer_fn(q["question"])
        except Exception as e:
            body = {"answer": f"error: {type(e).__name__}", "sources": []}
        elapsed = time.perf_counter() - started
        answer = body.get("answer", "")
        ok, how = ev.correct(q, answer)
        rows.append({**q, "answer": answer, "correct": ok, "how": how,
                     "record_ids": [s["record_id"] for s in body.get("sources", [])],
                     "confidence": body.get("confidence"), "route": body.get("route"),
                     "abstained": ev.is_abstention(answer), "latency_s": elapsed,
                     "sentences": len(body.get("claims") or []), "dropped": body.get("dropped", 0)})

    summary = ev.summarize(rows) if rows else {}
    previous = None
    if result_path.exists():
        try:
            previous = json.loads(result_path.read_text(encoding="utf-8"))
        except ValueError:
            previous = None
    result = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "split": split,
        "summary": summary,
        "questions": [{"id": r["id"], "type": r["type"], "correct": r["correct"], "how": r["how"],
                       "route": r["route"], "latency_s": round(r["latency_s"], 2)} for r in rows],
    }
    result["diff"] = eval_diff(previous, result)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def eval_diff(previous: dict | None, current: dict) -> dict | None:
    if not previous:
        return None
    keys = ("accuracy", "P@3", "hallucination_rate", "abstain_rate", "latency_p50_s")
    before = {q["id"]: q["correct"] for q in previous.get("questions", [])}
    now = {q["id"]: q["correct"] for q in current.get("questions", [])}
    return {
        "previous_at": previous.get("at"),
        "metrics": {k: round((current["summary"].get(k) or 0) - (previous.get("summary", {}).get(k) or 0), 4)
                    for k in keys},
        "newly_passing": sorted(i for i in now if now[i] and before.get(i) is False),
        "newly_failing": sorted(i for i in now if not now[i] and before.get(i) is True),
    }


def last_eval(result_path: Path | None = None) -> dict | None:
    path = Path(result_path or EVAL_RESULT_PATH)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


# -------------------------------------------------------------------------
# Log files
# -------------------------------------------------------------------------

LOG_DIR = Path(os.environ.get("LOG_DIR") or BASE_DIR / "logs")


def tail_logs(max_lines: int = 200, log_dir: Path | None = None) -> list[tuple[str, list[str]]]:
    """(file name, last lines masked) for each *.log file."""
    log_dir = Path(log_dir or LOG_DIR)
    names = name_pattern()
    out = []
    for path in sorted(log_dir.glob("*.log")) if log_dir.is_dir() else []:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-max_lines:]
        except OSError:
            continue
        out.append((path.name, mask_lines(lines, names)))
    return out
