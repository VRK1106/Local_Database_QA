"""A question pinned to a year the data never mentions ("How many students were placed in 2019?",
benchmark Q091) must abstain. Counting zero rows for 2019 would wrongly answer "no students"."""

from pathlib import Path

import pytest

from src import pipeline, records, structured_query
from src.ingest import file_hash
from src.ollama_client import NOT_FOUND
from src.scopes import PlacementScope

DOCS = Path(__file__).resolve().parent.parent / "documents"
SQL = "SELECT COUNT(*) FROM mock_placement WHERE LOWER(placement_status) = 'placed'"
CHUNK = {"text": "Placement drives for 2026 open in January.", "source": "sample_public_placement_circular_2026.txt",
         "page": 1, "score": 0.8, "chunk_index": 0}


@pytest.fixture
def placement_db(tmp_path, monkeypatch):
    db = tmp_path / "records.db"
    records.store_file(DOCS / "Mock_Placement.xlsx", file_hash(DOCS / "Mock_Placement.xlsx"), db)
    monkeypatch.setattr(records, "RECORDS_DB_PATH", db)
    monkeypatch.setattr(pipeline, "route", lambda q: ("sql", 0.99))
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(structured_query, "generate_ollama_answer", lambda *a, **k: SQL)
    monkeypatch.setattr(pipeline, "hybrid_search", lambda q, **kw: [CHUNK])
    return db


def test_years_in_text():
    assert structured_query.years_in("placed in 2019 or 2025-2026?") == ["2019", "2025", "2026"]
    assert structured_query.years_in("CGPA above 8.5 for 30 students") == []


def test_year_absent_from_records_and_documents_abstains(placement_db, monkeypatch):
    monkeypatch.setattr(pipeline, "generate_ollama_answer", lambda *a, **k: pytest.fail("model called"))
    result = pipeline.answer("How many students were placed in 2019?", scope=PlacementScope(), model="m")
    assert result["abstained"] and result["answer"] == NOT_FOUND and result["confidence"] == 0.0


def test_question_without_a_year_still_counts(placement_db, monkeypatch):
    rows = records.query_connection({"mock_placement"}).execute(SQL).fetchall()
    monkeypatch.setattr(pipeline, "generate_ollama_answer", lambda *a, **k: f"{rows[0][0]} students were placed.")
    result = pipeline.answer("How many students were placed?", scope=PlacementScope(), model="m")
    assert result["route"] == "sql" and not result["abstained"]


def test_year_found_in_documents_is_answered_from_them(placement_db, monkeypatch):
    monkeypatch.setattr(pipeline, "verify_claims", lambda t, e: {
        "claims": [{"text": t, "status": "entailment"}], "counts": {"entailment": 1}})
    monkeypatch.setattr(pipeline, "generate_ollama_answer", lambda *a, **k: "Drives for 2026 open in January [1].")
    result = pipeline.answer("When do the 2026 placement drives open?", scope=PlacementScope(), model="m")
    assert result["route"] == "rag" and not result["abstained"]
