"""Phase 5: placement matcher. The engine's eligibility for 5 companies x 30 students must equal
tests/fixtures/match_expected.csv, which tests/fixtures/make_match_expected.py builds from the
raw files with pandas and hand-written branch names (no shared code with src/matcher.py)."""

import csv
from pathlib import Path

import pytest

from src import api_v1, matcher, pipeline, records
from src.ingest import file_hash
from src.scopes import PlacementScope, PublicScope, StudentScope

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "documents"
EXPECTED = Path(__file__).resolve().parent / "fixtures" / "match_expected.csv"
FILES = ["Mock_Placement.xlsx", "sample_public_company_drives_2026.csv", "sample_internal_student_skills.csv",
         "sample_public_modules.csv", "sample_public_courses.csv"]


@pytest.fixture
def data(tmp_path, monkeypatch):
    db = tmp_path / "records.db"
    for name in FILES:
        records.store_file(DOCS / name, file_hash(DOCS / name), db)
    monkeypatch.setattr(records, "RECORDS_DB_PATH", db)
    return matcher.Data()


def expected_rows():
    with open(EXPECTED, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_eligibility_equals_hand_checked_table(data):
    rows = expected_rows()
    assert len(rows) == 150
    for row in rows:
        m = matcher.evaluate(data, row["student_id"], row["company"])
        failed = {r.name for r in m.rules if not r.passed}
        assert (m.eligible, failed) == (row["eligible"] == "yes", set(filter(None, row["failed_rules"].split(";")))), row


def test_ranking_shows_its_parts_and_is_best_first(data):
    name, ok, rejected = matcher.eligible_students("Apex", data)
    assert name == "Apex Global Technologies"
    yes = {r["student_id"] for r in expected_rows() if r["company"] == name and r["eligible"] == "yes"}
    assert {m.student_id for m in ok} == yes and len(ok) + len(rejected) == 30
    assert [m.score for m in ok] == sorted((m.score for m in ok), reverse=True)
    for m in ok:
        assert m.score == pytest.approx(sum(m.parts.values()), abs=0.002)
        assert set(m.parts) == {"cgpa", "skills", "internships"}


def test_skill_gaps_map_to_modules(data):
    m = matcher.evaluate(data, "STU003", "Orion Systems")
    assert "Arduino" in m.skills_missing
    assert m.gap_modules["Arduino"] == ["M303-1 Microcontrollers"]
    assert "company_drives_2026:Orion Systems" in m.record_ids and "mock_placement:STU003" in m.record_ids


def test_eligible_drives_lists_eligible_first(data):
    drives = matcher.eligible_drives("STU012", data)
    eligible = [m.company for m in drives if m.eligible]
    assert set(eligible) == {"BlueRiver Software", "Cobalt Consulting", "Terra Infra Projects"}
    assert all(m.eligible for m in drives[:len(eligible)])


def test_worded_answers(data):
    text, matches = matcher.answer_question("Is STU009 eligible for the Apex Global Technologies drive?")
    assert "not eligible" in text and "CGPA 6.9 vs minimum 7.5 (fail)" in text
    text, matches = matcher.answer_question("Which students are eligible for Terra Infra Projects?")
    assert {m.student_id for m in matches} == {"STU006", "STU012", "STU017", "STU022", "STU028"}
    text, _ = matcher.answer_question("Which drives can Riya Bhatia apply to?")
    assert text.startswith("Riya Bhatia (STU012) is eligible for 3 drive(s)")
    # a student only ever gets their own record, whoever the question names
    text, _ = matcher.answer_question("Is STU002 eligible for Apex?", own_student_id="STU009")
    assert "STU009" in text and "STU002" not in text


def test_pipeline_match_route_cites_records(data, monkeypatch):
    monkeypatch.setattr(pipeline, "route", lambda q: ("match", 0.9))
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(pipeline, "generate_ollama_answer", lambda *a, **k: pytest.fail("model called"))
    result = pipeline.answer("Is STU001 eligible for the Apex drive?", scope=PlacementScope())
    assert result["route"] == "match" and result["confidence"] == 1.0
    ids = [s["record_id"] for s in result["sources"]]
    assert "company_drives_2026:Apex Global Technologies" in ids and "mock_placement:STU001" in ids


def test_public_scope_does_not_use_the_matcher(data, monkeypatch):
    monkeypatch.setattr(pipeline, "route", lambda q: ("match", 0.9))
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(pipeline, "hybrid_search", lambda q, **kw: [])
    plan = pipeline.prepare("Which students are eligible for Apex?", PublicScope(), model="m")
    assert plan.route != "match"


def test_student_scope_matches_only_self(data, monkeypatch):
    monkeypatch.setattr(pipeline, "route", lambda q: ("match", 0.9))
    monkeypatch.setattr(pipeline, "is_student_restricted_query", lambda q, sid: False)
    plan = pipeline.prepare("Am I eligible for the Vertex drive?", StudentScope("STU007"), model="m")
    assert plan.route == "match" and "STU007" in plan.instant_answer and "eligible for the Vertex Fintech" in plan.instant_answer


@pytest.mark.parametrize("label", [("doc", 0.9), ("record_lookup", 0.95), ("match", 0.5)])
def test_student_own_eligibility_always_uses_the_matcher(data, monkeypatch, label):
    """'Am I eligible for placement?' from a student is answered by the rules, never by free model
    text, whatever the router thinks; every drive is listed with the rule that decides it."""
    monkeypatch.setattr(pipeline, "route", lambda q: label)
    monkeypatch.setattr(pipeline, "is_student_restricted_query", lambda q, sid: False)
    plan = pipeline.prepare("Am I eligible for placement?", StudentScope("STU009"), model="m")
    assert plan.route == "match" and plan.registry_verified
    text = plan.instant_answer
    assert "Riya" not in text and "STU009" in text
    assert "CGPA 6.9 vs minimum 7.5 (fail)" in text  # why Apex is out
    assert text.count("\n- ") >= len(matcher.eligible_drives("STU009", data))  # one bullet per drive


# ---------------------------------------------------------------- endpoints

@pytest.fixture
def client():
    from app import app
    return app.test_client()


def test_match_endpoints_need_staff(client, data, monkeypatch):
    monkeypatch.setattr(api_v1, "API_KEY", None)
    assert client.get("/api/v1/match/company/Apex").status_code == 403
    assert client.get("/api/v1/match/student/STU001").status_code == 403


def test_match_endpoints_with_api_key(client, data, monkeypatch):
    monkeypatch.setattr(api_v1, "API_KEY", "k")
    res = client.get("/api/v1/match/company/Helix Robotics", headers={"X-API-Key": "k"})
    body = res.get_json()
    assert res.status_code == 200 and body["company"] == "Helix Robotics"
    assert {m["student_id"] for m in body["eligible"]} == \
        {r["student_id"] for r in expected_rows() if r["company"] == "Helix Robotics" and r["eligible"] == "yes"}
    assert body["eligible"][0]["rules"][0]["rule"] == "cgpa"
    res = client.get("/api/v1/match/student/stu005", headers={"X-API-Key": "k"})
    assert res.status_code == 200 and res.get_json()["drives"][0]["eligible"]
    assert client.get("/api/v1/match/student/NOPE1", headers={"X-API-Key": "k"}).status_code == 404
    assert client.get("/api/v1/match/company/Nowhere Ltd", headers={"X-API-Key": "k"}).status_code == 404


def test_matcher_page_for_staff_only(client, data):
    from src.auth import create_user, get_user_by_username
    if not get_user_by_username("po_matcher"):
        create_user(username="po_matcher", password="Password@123", role="placement", must_change_password=False)
    assert client.get("/matcher").status_code in (302, 401)
    client.post("/login", data={"username": "po_matcher", "password": "Password@123"})
    page = client.get("/matcher?company=Terra Infra Projects").get_data(as_text=True)
    assert "Terra Infra Projects" in page and "STU022" in page and "Skill gaps" in page


def test_matcher_only_takes_eligibility_questions(data, monkeypatch):
    monkeypatch.setattr(pipeline, "route", lambda q: ("match", 0.9))
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(pipeline, "hybrid_search", lambda q, **kw: [])
    plan = pipeline.prepare("What are the selection stages for Apex Global Technologies?", PlacementScope(), model="m")
    assert plan.route == "rag"
    monkeypatch.setattr(pipeline, "route", lambda q: ("record_lookup", 0.45))  # unsure router, eligibility wording
    plan = pipeline.prepare("Is STU015 eligible for the Zenith Cloud Labs drive?", PlacementScope(), model="m")
    assert plan.route == "match" and "not eligible" in plan.instant_answer


def test_student_eligibility_without_match_data_never_gets_model_text(monkeypatch):
    """No drive or student data for the matcher: say so and point to a ticket, no model verdict."""
    monkeypatch.setattr(pipeline, "route", lambda q: ("match", 0.9))
    monkeypatch.setattr(pipeline, "is_student_restricted_query", lambda q, sid: False)
    monkeypatch.setattr(pipeline.matcher, "answer_question", lambda q, sid=None: None)
    monkeypatch.setattr(pipeline, "list_ollama_models", lambda: ["m"])
    monkeypatch.setattr(pipeline, "generate_ollama_answer", lambda *a, **k: pytest.fail("model called"))
    result = pipeline.answer("Am I eligible for placement?", scope=StudentScope("STU001"), model="m")
    assert result["abstained"] and result["route"] == "no_data"
    assert "ticket" in result["answer"].lower()
