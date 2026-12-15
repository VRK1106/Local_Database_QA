"""Phase 3: hybrid retrieval (BM25 + dense, RRF), entity linking, the query router and the
routing / SQL retry rules in the pipeline. No LLM or index needed: those are faked."""

import pytest

from src import pipeline, records, retrieval, router, structured_query
from src.scopes import PlacementScope, PublicScope

CHUNKS = [
    {"text": "mock_placement STU003: student id STU003; name Rohan Gupta; cgpa 7.5", "source": "Mock_Placement.xlsx",
     "page": 1, "chunk_index": 1, "visibility": "internal", "record_id": "mock_placement:STU003", "kind": "record"},
    {"text": "grades STU003|AMY102: student id STU003; course code AMY102; grade A", "source": "g.csv",
     "page": 1, "chunk_index": 2, "visibility": "internal", "record_id": "grades:STU003|AMY102", "kind": "record"},
    {"text": "courses AMY102: course code AMY102; course name Data Structures and Algorithms; credits 4",
     "source": "sample_public_courses.csv", "page": 1, "chunk_index": 1, "visibility": "public",
     "record_id": "courses:AMY102", "kind": "record"},
    {"text": "Formal business attire is expected for all interviews.", "source": "sample_public_faq.md",
     "page": 1, "chunk_index": 0, "visibility": "public", "record_id": None, "kind": None},
]


@pytest.fixture
def corpus(monkeypatch):
    monkeypatch.setattr(retrieval, "all_chunks", lambda: [dict(c) for c in CHUNKS])
    monkeypatch.setattr(retrieval, "index_version", lambda: ("test", len(CHUNKS)))
    monkeypatch.setattr(retrieval, "embed_query", lambda q: [0.0])
    retrieval._cache["version"] = None
    yield
    retrieval._cache["version"] = None


def test_tokenize_folds_plurals_but_keeps_codes():
    assert retrieval.tokenize("Which skills does STU002 have in AMY101?") == ["skill", "stu002", "amy101"]


def test_bm25_ranks_exact_tokens_first():
    bm = retrieval.BM25([["apex", "drive"], ["nimbus", "drive"], ["policy"]])
    assert [i for i, _ in bm.scores(["nimbus"], [0, 1, 2])] == [1]


def test_entity_linker_maps_names_and_course_titles_to_keys(corpus):
    links = retrieval.link_entities("What grade did Rohan Gupta's get in Data Structures?")
    assert ("rohan gupta", "STU003") in links
    assert ("data structures and algorithms", "AMY102") in links
    assert retrieval.expand_query("What grade did Rohan Gupta get in Data Structures?") == \
        "What grade did get in AMY102 STU003"


def test_hybrid_finds_keyword_only_hit_and_respects_visibility(corpus, monkeypatch):
    monkeypatch.setattr(retrieval, "search", lambda **kw: [])  # dense finds nothing
    hits = retrieval.hybrid_search("What grade did Rohan Gupta get in Data Structures?", top_k=3)
    assert hits[0]["record_id"] == "grades:STU003|AMY102"
    public = retrieval.hybrid_search("What grade did Rohan Gupta get in Data Structures?", top_k=3,
                                     visibility="public")
    assert all(h["visibility"] == "public" for h in public)


def test_rrf_merges_dense_and_keyword_rankings(corpus, monkeypatch):
    faq = {k: CHUNKS[3][k] for k in ("text", "source", "page", "chunk_index", "visibility", "record_id")}
    monkeypatch.setattr(retrieval, "search", lambda **kw: [{**faq, "score": 0.7}])
    hits = retrieval.hybrid_search("dress code interviews attire", top_k=2)
    assert hits[0]["source"] == "sample_public_faq.md" and hits[0]["score"] == 0.7  # in both lists
    assert hits[0]["rrf"] > 1 / (retrieval.RRF_K + 1)


# ---------------------------------------------------------------- router

def test_router_held_out_accuracy_is_at_least_95_percent():
    model = router.train(router.load_questions("train"))
    test = router.load_questions("test")
    predicted = model.predict([router.normalize(q) for q, _ in test])
    accuracy = sum(p == g for p, (_, g) in zip(predicted, test)) / len(test)
    assert len(test) == 60 and accuracy >= 0.95


@pytest.mark.parametrize("question,label", [
    ("Who won the cricket world cup?", "out_of_scope"),
    ("How many students have a CGPA above 8?", "sql"),
    ("What is the dress code for interviews?", "doc"),
])
def test_router_labels(question, label):
    assert router.route(question)[0] == label


# ---------------------------------------------------------------- pipeline routing

@pytest.fixture
def quiet_pipeline(monkeypatch):
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(pipeline, "hybrid_search", lambda q, **kw: [
        {"text": "Formal business attire.", "source": "sample_public_faq.md", "page": 1, "chunk_index": 0,
         "score": 0.5, "record_id": None}])


def test_out_of_scope_abstains_without_search_or_model(quiet_pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, "route", lambda q: ("out_of_scope", 0.9))
    monkeypatch.setattr(pipeline, "generate_ollama_answer", lambda *a, **k: pytest.fail("model called"))
    result = pipeline.answer("Who won the cricket world cup?", scope=PublicScope())
    assert result["answer"] == pipeline.NOT_FOUND and result["confidence"] == 0.0 and result["sources"] == []


def test_sql_with_no_rows_falls_back_to_documents(quiet_pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, "route", lambda q: ("sql", 0.9))
    monkeypatch.setattr(pipeline, "execute_universal_structured_query", lambda **kw: (
        "prompt", "SELECT 1", [], [{"kind": "sql", "text": "none", "rows": [], "tables": ["t"], "columns": []}]))
    plan = pipeline.prepare("How many students wear formal attire?", PlacementScope(), model="m")
    assert plan.route == "rag"


def test_low_confidence_falls_back_to_aggregate_rule(quiet_pipeline, monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "route", lambda q: ("doc", 0.4))
    monkeypatch.setattr(pipeline, "execute_universal_structured_query",
                        lambda **kw: calls.append(kw) or (None, None, None, []))
    pipeline.prepare("How many companies visit?", PlacementScope(), model="m")
    assert calls  # unsure router + aggregate wording: SQL is tried first


# ---------------------------------------------------------------- text-to-SQL retry

def test_sql_retry_fixes_a_failed_query(tmp_path, monkeypatch):
    f = tmp_path / "sample_public_courses.csv"
    f.write_text("course_code,credits\nA1,4\nA2,2\n", encoding="utf-8")
    db = tmp_path / "r.db"
    records.store_file(f, "h", db)
    monkeypatch.setattr(records, "RECORDS_DB_PATH", db)
    answers = iter(["SELECT SUM(credit) FROM courses", "SELECT SUM(credits) FROM courses"])
    prompts = []
    monkeypatch.setattr(structured_query, "generate_ollama_answer",
                        lambda prompt, model: prompts.append(prompt) or next(answers))
    _, sql, rows, citations = structured_query.execute_universal_structured_query(
        "Total credits?", tmp_path, None, "m")
    assert sql == "SELECT SUM(credits) FROM courses" and rows == [(6,)]
    assert "no such column: credit" in prompts[1]
    assert "Examples of the expected style" in prompts[0]
