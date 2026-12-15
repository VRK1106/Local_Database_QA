"""Contract tests for the brief's integration API (/api/v1/ask, /api/v1/health)
and for the shared answering pipeline behind it.

Embedding, vector search, the LLM and the NLI trust layer are replaced with fakes,
so these run in seconds with no Ollama and no index.
"""

import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import app
from src import api_v1, pipeline
from src.auth import create_user, get_user_by_username, upsert_student_record

HITS = [
    {"text": "The Apex drive requires a CGPA of 7.5 and no active backlogs.", "source": "apex_circular.pdf",
     "page": 2, "chunk_index": 3, "visibility": "public", "score": 0.82},
    {"text": "Registration for the Apex drive closes on 20 January.", "source": "apex_circular.pdf",
     "page": 2, "chunk_index": 4, "visibility": "public", "score": 0.77},
]
TEXT_ID = re.compile(r"^.+#p\d+#c\d+$")
ROW_ID = re.compile(r"^[A-Za-z0-9_]+:.+$")


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    calls = {"search": [], "llm": 0}

    def fake_search(question, top_k=4, source_filters=None, visibility=None, prefer=None):
        calls["search"].append({"visibility": visibility, "top_k": top_k})
        return [dict(h) for h in HITS[:top_k]]

    def fake_llm(prompt, model_name, strict=False, **kw):
        calls["llm"] += 1
        return "The Apex drive requires a CGPA of 7.5."

    monkeypatch.setattr(pipeline, "hybrid_search", fake_search)
    monkeypatch.setattr(pipeline, "route", lambda q: ("doc", 0.9))
    monkeypatch.setattr(pipeline, "generate_ollama_answer", fake_llm)
    monkeypatch.setattr(pipeline, "verify_claims", lambda answer, ctx: {
        "score": 100, "counts": {"entailment": 1},
        "claims": [{"text": answer, "status": "entailment", "evidence_index": 0, "evidence_text": ctx[0],
                    "confidence": 0.9}]})
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["test-model"])
    monkeypatch.setattr(pipeline, "is_aggregate_query", lambda q: False)
    monkeypatch.setattr(api_v1, "API_KEY", None)
    return calls


@pytest.fixture(scope="module", autouse=True)
def student():
    upsert_student_record({"student_id": "STU901", "name": "Contract Tester", "cgpa": 8.1, "backlogs": 0,
                           "specialization": "Computer Science", "placement_status": "Not Placed"})
    if not get_user_by_username("stu901"):
        create_user(username="stu901", password="Password@123", role="student", student_id="STU901",
                    must_change_password=False)


@pytest.fixture
def client():
    return app.test_client()


def ask(client, body, **kw):
    return client.post("/api/v1/ask", json=body, **kw)


def assert_contract(body):
    assert set(body) == {"answer", "sources", "confidence"}
    assert isinstance(body["answer"], str) and body["answer"]
    assert isinstance(body["confidence"], float) and 0.0 <= body["confidence"] <= 1.0
    assert isinstance(body["sources"], list)
    for s in body["sources"]:
        assert set(s) == {"record_id", "snippet"}
        assert isinstance(s["record_id"], str) and isinstance(s["snippet"], str)


# ---------------------------------------------------------------- /ask contract

def test_ask_returns_exact_contract_with_cited_chunks(client, fakes):
    res = ask(client, {"question": "What CGPA does the Apex drive need?"})
    assert res.status_code == 200
    body = res.get_json()
    assert_contract(body)
    assert [s["record_id"] for s in body["sources"]] == ["apex_circular.pdf#p2#c3", "apex_circular.pdf#p2#c4"]
    assert all(TEXT_ID.match(s["record_id"]) for s in body["sources"])
    # 0.5 * all claims supported + 0.3 * top dense similarity 0.82 + 0.2 * router certainty 0.9
    assert body["confidence"] == round(0.5 + 0.3 * 0.82 + 0.2 * 0.9, 3)


def test_debug_fields_only_with_debug_flag(client):
    body = ask(client, {"question": "What CGPA does the Apex drive need?"}).get_json()
    assert "debug" not in body
    res = client.post("/api/v1/ask?debug=1", json={"question": "What CGPA does the Apex drive need?"})
    debug = res.get_json()["debug"]
    assert debug["route"] == "rag"
    assert isinstance(debug["latency_ms"], int)
    assert "claims" in debug


@pytest.mark.parametrize("body", [
    {"question": ""},
    {"question": "   "},
    {},
    {"question": 42},
    {"question": "x" * (api_v1.MAX_QUESTION_CHARS + 1)},
    {"question": "ok?", "user_id": 7},
])
def test_invalid_requests_get_400(client, body, fakes):
    res = ask(client, body)
    assert res.status_code == 400
    assert res.get_json()["error"]
    assert fakes["llm"] == 0


def test_non_json_body_gets_400(client):
    res = client.post("/api/v1/ask", data="question=hi", content_type="text/plain")
    assert res.status_code == 400


def test_unknown_user_id_is_rejected_not_widened(client, fakes):
    res = ask(client, {"question": "What is my CGPA?", "user_id": "NOPE999"})
    assert res.status_code == 404
    assert res.get_json()["error"] == "unknown_user"
    assert fakes["search"] == [] and fakes["llm"] == 0


def test_no_user_id_searches_public_documents_only(client, fakes):
    ask(client, {"question": "When does Apex registration close?"})
    assert fakes["search"] and all(c["visibility"] == "public" for c in fakes["search"])


def test_student_user_id_gets_own_record_with_row_record_id(client, fakes):
    res = client.post("/api/v1/ask?debug=1", json={"question": "What is my CGPA?", "user_id": "STU901"})
    body = res.get_json()
    assert res.status_code == 200
    assert body["debug"]["route"] == "registry"
    assert body["sources"][0]["record_id"] == "student_records:STU901"
    assert ROW_ID.match(body["sources"][0]["record_id"])
    assert body["confidence"] == 1.0
    assert "8.1" in body["answer"]
    assert fakes["llm"] == 0


def test_student_username_also_resolves(client):
    res = client.post("/api/v1/ask?debug=1", json={"question": "What is my CGPA?", "user_id": "stu901"})
    assert res.status_code == 200
    assert res.get_json()["sources"][0]["record_id"] == "student_records:STU901"


def test_model_down_gives_503(client, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("connection refused")
    monkeypatch.setattr(pipeline, "generate_ollama_answer", down)
    res = ask(client, {"question": "What CGPA does the Apex drive need?"})
    assert res.status_code == 503
    assert res.get_json()["error"] == "model_unavailable"


def test_api_key_enforced_only_when_configured(client, monkeypatch):
    monkeypatch.setattr(api_v1, "API_KEY", "s3cret")
    assert ask(client, {"question": "Apex CGPA?"}).status_code == 401
    assert ask(client, {"question": "Apex CGPA?"}, headers={"X-API-Key": "wrong"}).status_code == 401
    assert ask(client, {"question": "Apex CGPA?"}, headers={"X-API-Key": "s3cret"}).status_code == 200


def test_twenty_concurrent_calls_all_answer(fakes):
    def one(i):
        res = app.test_client().post("/api/v1/ask", json={"question": f"Apex drive rule {i}?"})
        return res.status_code, res.get_json()

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(one, range(20)))
    assert [code for code, _ in results] == [200] * 20
    for _, body in results:
        assert_contract(body)
        assert body["sources"]
    assert fakes["llm"] == 20


# ---------------------------------------------------------------- SQL record ids

def test_sql_rows_cite_table_and_key():
    citation = {"kind": "sql", "text": "evidence", "tables": ["students"],
                "columns": ["student_id", "cgpa"], "rows": [["STU001", 8.2], ["STU002", 7.9]]}
    assert [s["record_id"] for s in pipeline.api_sources([citation])] == ["students:STU001", "students:STU002"]


def test_sql_aggregate_cites_whole_table():
    citation = {"kind": "sql", "text": "The answer is 12.", "tables": ["students"],
                "columns": ["COUNT(*)"], "rows": [[12]]}
    assert pipeline.api_sources([citation]) == [{"record_id": "students:*", "snippet": "The answer is 12."}]


# ---------------------------------------------------------------- /health

def test_health_ok_when_model_and_index_ready(client, monkeypatch):
    monkeypatch.setattr(api_v1, "_local_models", lambda: ["test-model"])
    monkeypatch.setattr(api_v1, "stats", lambda: {"total_chunks": 42})
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.get_json()
    assert set(body) == {"status", "model", "embedding_model", "index_chunks", "db_tables", "uptime_s"}
    assert body["model"] == "test-model" and body["index_chunks"] == 42
    assert "student_records" in body["db_tables"]


@pytest.mark.parametrize("models,chunks", [(None, 42), (["other-model"], 42), (["test-model"], 0)])
def test_health_503_when_not_ready(client, monkeypatch, models, chunks):
    monkeypatch.setattr(api_v1, "_local_models", lambda: models)
    monkeypatch.setattr(api_v1, "stats", lambda: {"total_chunks": chunks})
    res = client.get("/api/v1/health")
    assert res.status_code == 503
    assert res.get_json()["status"] == "unavailable"


# ---------------------------------------------------------------- web UI stream uses the same pipeline

def _sse_events(res):
    import json
    return [json.loads(line[6:]) for line in res.get_data(as_text=True).splitlines() if line.startswith("data: ")]


def test_stream_route_student_registry_events(client):
    client.post("/login", data={"username": "stu901", "password": "Password@123"})
    events = _sse_events(client.post("/api/stream_query", json={"query": "What is my CGPA?"}))
    assert events[0]["type"] == "context" and events[0]["route"] == "registry"
    assert "8.1" in events[1]["token"]
    assert events[2] == {"type": "verification", "result": {"score": 100, "mode": "registry"}}


def test_stream_route_student_rag_hides_citation_list(client, monkeypatch):
    monkeypatch.setattr("app.generate_ollama_stream",
                        lambda prompt, model_name: iter(['data: {"token": "ok", "done": true}\n\n']))
    client.post("/login", data={"username": "stu901", "password": "Password@123"})
    events = _sse_events(client.post("/api/stream_query", json={"query": "When does Apex registration close?"}))
    assert events[0]["citations"] == []
    assert events[0]["context_texts"] == [h["text"] for h in HITS]
    assert events[1]["token"] == "ok"


# ---------------------------------------------------------------- spec and docs

def test_openapi_spec_served_and_documents_every_endpoint(client):
    import yaml
    res = client.get("/openapi.yaml")
    assert res.status_code == 200
    spec = yaml.safe_load(res.data)
    assert {"/api/v1/ask", "/api/v1/health", "/api/upload", "/api/transcribe"} <= set(spec["paths"])
    assert spec["components"]["schemas"]["AskResponse"]["required"] == ["answer", "sources", "confidence"]


def test_docs_page_serves_local_swagger_ui(client):
    res = client.get("/docs")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    for asset in ("/static/vendor/swagger-ui/swagger-ui-bundle.js", "/static/vendor/swagger-ui/swagger-ui.css"):
        assert asset in html
        assert client.get(asset).status_code == 200
    assert "/openapi.yaml" in html and "validatorUrl: null" in html
    assert not re.search(r'(src|href)="https?://', html)  # no CDN


def test_docs_page_falls_back_without_local_copy(client, monkeypatch, tmp_path):
    import app as app_module
    monkeypatch.setattr(app_module, "_SWAGGER_DIR", tmp_path)
    html = client.get("/docs").get_data(as_text=True)
    assert "swagger-ui-bundle.js" in html and "SwaggerUIBundle(" not in html
    assert "/openapi.yaml" in html
