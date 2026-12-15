"""Integration API from the PS7 brief: POST /api/v1/ask and GET /api/v1/health.

No session login. A caller names a student with user_id (student scope) or leaves it out.
Without user_id: if API_KEY is set (every call must then send it as X-API-Key) the caller is
a trusted integration and gets staff scope over all data; if no key is configured the API is
open and answers from public data only.
"""

from __future__ import annotations

import hmac
import time

from flask import Blueprint, jsonify, request

from src import matcher, pipeline
from src.auth import get_db_connection, is_postgres_connection, log_audit_event
from src.config import API_KEY, EMBEDDING_MODEL_NAME, OLLAMA_BASE_URL
from src.ollama_client import get_sync_client
from src.scopes import PlacementScope
from src.vectorstore import stats

bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

MAX_QUESTION_CHARS = 2000
_STARTED = time.monotonic()


def _error(status: int, code: str, message: str):
    return jsonify({"error": code, "message": message}), status


@bp.before_request
def _require_api_key():
    """Off unless API_KEY is set; health stays open for container probes."""
    if API_KEY is None or request.endpoint == "api_v1.health":
        return None
    given = request.headers.get("X-API-Key", "")
    if not hmac.compare_digest(given.encode(), API_KEY.encode()):
        return _error(401, "invalid_api_key", "Send a valid X-API-Key header.")
    return None


@bp.route("/ask", methods=["POST"])
def ask():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _error(400, "invalid_request", 'Send a JSON body: {"question": "...", "user_id": "..."}.')
    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        return _error(400, "invalid_question", "'question' must be a non-empty string.")
    if len(question) > MAX_QUESTION_CHARS:
        return _error(400, "invalid_question", f"'question' must be at most {MAX_QUESTION_CHARS} characters.")
    user_id = data.get("user_id")
    if user_id is not None and not isinstance(user_id, str):
        return _error(400, "invalid_user_id", "'user_id' must be a string when given.")

    audit = dict(actor_username="api", effective_role="student" if user_id else "public",
                 effective_student_id=user_id or None, action="api_ask", endpoint="/api/v1/ask",
                 detail=question.strip()[:200], ip_address=request.remote_addr)
    try:
        # A caller holding the API key is a trusted integration: with no user_id it gets staff
        # scope. Without a configured key the API is open, so it answers from public data only.
        scope = PlacementScope() if (API_KEY and not user_id) else None
        result = pipeline.answer(question.strip(), user_id or None, scope=scope)
    except pipeline.UnknownUserError:
        log_audit_event(**audit, status="unknown_user")
        return _error(404, "unknown_user", "user_id does not match any student.")
    except pipeline.ModelUnavailableError:
        log_audit_event(**audit, status="model_unavailable")
        return _error(503, "model_unavailable", "The local model is not available. Check that Ollama is running.")
    log_audit_event(**audit, status="success",
                    sources=", ".join(s["record_id"] for s in result["sources"])[:500])

    body = {"answer": result["answer"], "sources": result["sources"], "confidence": result["confidence"]}
    if request.args.get("debug") == "1":
        body["debug"] = {"route": result["route"], "route_confidence": result["route_confidence"], "latency_ms": result["latency_ms"], "claims": result["claims"],
                         "dropped_sentences": result["dropped"], "abstained": result["abstained"]}
    return jsonify(body)


def _staff_allowed() -> bool:
    """Matching reads student records: allowed for an API key holder (when API_KEY is set the key
    was already checked) or a signed-in placement officer / developer."""
    if API_KEY:
        return True
    from flask_login import current_user
    from src.auth import has_permission
    return bool(getattr(current_user, "is_authenticated", False) and has_permission(current_user, "students.manage"))


@bp.route("/match/company/<path:name>", methods=["GET"])
def match_company(name: str):
    if not _staff_allowed():
        return _error(403, "forbidden", "Matching reads student records: send the API key or sign in as staff.")
    try:
        company, ok, rejected = matcher.eligible_students(name)
    except matcher.MatchDataMissing as e:
        return _error(503, "no_match_data", str(e))
    except KeyError:
        return _error(404, "unknown_company", "No single company matches that name.")
    return jsonify({"company": company, "eligible": [m.as_dict() for m in ok],
                    "not_eligible": [m.as_dict() for m in rejected], "weights": matcher.WEIGHTS})


@bp.route("/match/student/<student_id>", methods=["GET"])
def match_student(student_id: str):
    if not _staff_allowed():
        return _error(403, "forbidden", "Matching reads student records: send the API key or sign in as staff.")
    try:
        results = matcher.eligible_drives(student_id)
    except matcher.MatchDataMissing as e:
        return _error(503, "no_match_data", str(e))
    except KeyError:
        return _error(404, "unknown_student", "No student has that ID.")
    return jsonify({"student_id": student_id.upper(), "drives": [m.as_dict() for m in results],
                    "weights": matcher.WEIGHTS})


def _local_models() -> list[str] | None:
    """Models Ollama reports right now; None when it is unreachable (no cached fallback list)."""
    try:
        resp = get_sync_client().get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2.0)
        if resp.status_code != 200:
            return None
        return [m.get("name") for m in resp.json().get("models", []) if m.get("name")]
    except Exception:
        return None


def _db_tables() -> list[str]:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        if is_postgres_connection(conn):
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public';")
        else:
            cur.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';")
        return sorted(row[0] for row in cur.fetchall())
    finally:
        conn.close()


@bp.route("/health", methods=["GET"])
def health():
    """200 only when the answering model is loaded in Ollama and the index holds chunks; else 503."""
    models = _local_models()
    wanted = pipeline.default_model()
    model_ready = models is not None and wanted in models
    index_chunks = int(stats().get("total_chunks", 0))
    try:
        tables = _db_tables()
    except Exception:
        tables = []
    ready = model_ready and index_chunks > 0
    body = {
        "status": "ok" if ready else "unavailable",
        "model": wanted if model_ready else None,
        "embedding_model": EMBEDDING_MODEL_NAME,
        "index_chunks": index_chunks,
        "db_tables": tables,
        "uptime_s": int(time.monotonic() - _STARTED),
    }
    return jsonify(body), (200 if ready else 503)
