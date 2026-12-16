"""Developer tool pages (phase 2): open to the developer, closed to everyone else, and free of
student data. A fake student with a unique name is seeded; no developer page may show it."""
import json

import pytest

from app import app
from src import config, devtools
from src.auth import (
    create_developer_account,
    create_user,
    delete_student_record,
    get_db_connection,
    get_user_by_username,
    init_auth_db,
    log_audit_event,
    upsert_student_record,
)

DEV = ("dev_admin", "DeveloperPass@1234")
OFFICER = ("admin", "admin123")
STUDENT = ("stu001", "Password@123")

FAKE_ID = "STU8Q4"
FAKE_NAME = "Thessaly Wrenfold"
FAKE_EMAIL = "thessaly.wrenfold@example.org"
FAKE_PHONE = "+91 98450 12377"
PII = (FAKE_NAME, "Thessaly", "Wrenfold", FAKE_ID, FAKE_EMAIL, "98450 12377", "9.71")

DEV_PAGES = ["/dev", "/dev/dashboard", "/dev/logs", "/dev/debug", "/dev/eval", "/dev/index",
             "/dev/config", "/dev/users"]


@pytest.fixture(scope="module", autouse=True)
def seeded(tmp_path_factory):
    init_auth_db()
    if not get_user_by_username("admin"):
        create_user("admin", "admin123", "placement")
    if not get_user_by_username("stu001"):
        create_user("stu001", "Password@123", "student", student_id="STU001")
    if not get_user_by_username("dev_admin"):
        create_developer_account("dev_admin", "DeveloperPass@1234")
    conn = get_db_connection()
    conn.execute("UPDATE users SET role = 'developer', active = 1 WHERE username = 'dev_admin'")
    conn.execute("UPDATE users SET must_change_password = 0, active = 1 WHERE username IN ('admin', 'stu001', 'dev_admin')")
    conn.commit()
    conn.close()
    upsert_student_record({"student_id": FAKE_ID, "name": FAKE_NAME, "cgpa": "9.71", "backlogs": "0",
                           "placement_status": "Placed"})
    log_audit_event(actor_user_id=1, actor_username=FAKE_ID.lower(), effective_role="student",
                    effective_student_id=FAKE_ID, action="stream_query", endpoint="/api/stream_query",
                    detail=f"Is {FAKE_NAME} ({FAKE_ID}) placed? mail {FAKE_EMAIL} call {FAKE_PHONE}. CGPA=9.71")
    log_dir = tmp_path_factory.mktemp("logs")
    (log_dir / "server.err.log").write_text(
        f"INFO started\nERROR lookup failed for {FAKE_ID} {FAKE_NAME} <{FAKE_EMAIL}>\n", encoding="utf-8")
    old_log_dir, old_eval = devtools.LOG_DIR, devtools.EVAL_RESULT_PATH
    devtools.LOG_DIR = log_dir
    devtools.EVAL_RESULT_PATH = log_dir / "dev_eval_last.json"
    yield
    devtools.LOG_DIR, devtools.EVAL_RESULT_PATH = old_log_dir, old_eval
    delete_student_record(FAKE_ID)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def login(client, who):
    client.get("/logout")
    assert client.post("/login", data={"username": who[0], "password": who[1]}, follow_redirects=True).status_code == 200
    return client


def assert_no_pii(text: str):
    for value in PII:
        assert value.lower() not in text.lower(), f"leaked {value!r}"


# -------------------------------------------------------------------------
# Mask helper
# -------------------------------------------------------------------------

class TestMaskHelper:
    def test_roll_number(self):
        assert devtools.mask_pii("Student STU001 asked", None) == "Student STU***1 asked"
        assert "1RV***1" in devtools.mask_pii("usn 1RV20CS001", None)

    def test_lowercase_username_roll(self):
        assert devtools.mask_pii("user stu002 logged in", None) == "user STU***2 logged in"

    def test_email(self):
        out = devtools.mask_pii("write to jane.doe@college.edu now", None)
        assert "jane.doe" not in out and "college.edu" not in out and "j***@***" in out

    def test_phone(self):
        out = devtools.mask_pii("call +91 98765 43210 or 9876543210", None)
        assert "98765" not in out and "9876543210" not in out and out.count("**") >= 2

    def test_names_full_and_parts(self):
        pattern = devtools.name_pattern(["Asha Verma", "Asha", "Verma"])
        out = devtools.mask_pii("Asha Verma and verma again", pattern)
        assert "Asha" not in out and "verma" not in out.lower()
        assert "A*** V***" in out

    def test_grades(self):
        out = devtools.mask_pii("CGPA=8.65, backlogs: 2, cgpa is 7.1", None)
        assert "8.65" not in out and "7.1" not in out and ": 2" not in out

    def test_leaves_ordinary_text(self):
        text = "Ticket TCK-1234 in 2026 used qwen2.5-coder at 10:31"
        assert devtools.mask_pii(text, None) == text

    def test_names_from_records(self):
        assert devtools.mask_pii(f"hello {FAKE_NAME}") == "hello T*** W***"

    def test_none_and_numbers(self):
        assert devtools.mask_pii(None) == ""
        assert devtools.mask_pii(12345, None) == "12345"


# -------------------------------------------------------------------------
# Access: developer 200, officer and student refused
# -------------------------------------------------------------------------

class TestAccess:
    @pytest.mark.parametrize("path", DEV_PAGES)
    def test_developer_gets_page_without_pii(self, client, path):
        login(client, DEV)
        res = client.get(path)
        assert res.status_code == 200, path
        assert_no_pii(res.get_data(as_text=True))

    @pytest.mark.parametrize("who", [OFFICER, STUDENT])
    @pytest.mark.parametrize("path", DEV_PAGES + ["/dev/index/reindex"])
    def test_others_refused(self, client, who, path):
        login(client, who)
        res = client.post(path) if path.endswith("reindex") else client.get(path)
        assert res.status_code in (302, 403, 405), (who[0], path, res.status_code)
        if res.status_code == 302:
            assert "/dev" not in res.headers["Location"]

    @pytest.mark.parametrize("who", [OFFICER, STUDENT])
    def test_others_refused_json(self, client, who):
        login(client, who)
        res = client.post("/dev/debug", json={"question": "x", "role": "placement"})
        assert res.status_code == 403


# -------------------------------------------------------------------------
# Page content
# -------------------------------------------------------------------------

class TestPages:
    def test_dashboard_shows_services_and_counts(self, client):
        login(client, DEV)
        page = client.get("/dev").get_data(as_text=True)
        for label in ("Ollama", "Chroma", "NLI fact-check", "Whisper voice", "Auth DB", "Process RAM", "Last Error"):
            assert label in page

    def test_logs_masked(self, client):
        login(client, DEV)
        page = client.get("/dev/logs").get_data(as_text=True)
        assert "STU***4" in page and "T*** W***" in page and "server.err.log" in page
        assert_no_pii(page)

    def test_config_masks_secrets(self, client):
        login(client, DEV)
        page = client.get("/dev/config").get_data(as_text=True)
        assert config.APP_SECRET_KEY not in page and config.ADMIN_TOKEN not in page
        assert "APP_SECRET_KEY" in page and "(set)" in page

    def test_config_masks_url_password(self, monkeypatch):
        monkeypatch.setattr(config, "DATABASE_URL", "postgresql://user:hunter2@db:5432/app")
        shown = dict(devtools.config_view())["DATABASE_URL"]
        assert "hunter2" not in shown and "user:" in shown

    def test_index_lists_shapes_not_rows(self, client):
        login(client, DEV)
        page = client.get("/dev/index").get_data(as_text=True)
        assert "Re-index all documents" in page and "Danger Zone" in page
        assert_no_pii(page)

    def test_reindex_starts_job(self, client, monkeypatch):
        started = {}
        monkeypatch.setattr(devtools, "start_job", lambda name, fn, *a: started.setdefault(name, a) is not None)
        login(client, DEV)
        client.post("/dev/index/reindex")
        assert "reindex" in started


class TestDebug:
    def test_masks_values_and_reports_steps(self, client, monkeypatch):
        from src import ollama_client
        monkeypatch.setattr(ollama_client, "generate_ollama_answer",
                            lambda prompt, model, strict=True: f"{FAKE_NAME} ({FAKE_ID}) has CGPA 9.71.")
        login(client, DEV)
        res = client.post("/dev/debug", data={"question": f"What is the CGPA of {FAKE_NAME}?", "role": "placement"})
        page = res.get_data(as_text=True)
        assert res.status_code == 200
        assert "Router pick" in page and "router_ms" in page and "prepare_ms" in page
        # The form echoes what the developer typed; everything the pipeline returned is masked.
        assert_no_pii(page.split("Route</h3>", 1)[1])

    def test_result_fields(self, monkeypatch):
        from src import ollama_client
        monkeypatch.setattr(ollama_client, "generate_ollama_answer",
                            lambda prompt, model, strict=True: "The placement policy needs 75% attendance.")
        out = devtools.debug_question("What is the attendance rule in the placement policy?", "student")
        for key in ("router", "route", "sql", "chunks", "answer", "abstained", "abstain_reason", "claims", "timings"):
            assert key in out
        assert {"router_ms", "prepare_ms", "model_ms"} <= set(out["timings"])
        for c in out["chunks"]:
            assert "dense" in c and "bm25" in c

    def test_table_rows_never_shown(self, monkeypatch):
        """Row chunks show only a masked record id; an answer built from rows is hidden."""
        from src import ollama_client, pipeline
        row_text = "students STU004: name Neha Rao; location Coimbatore; tenth percent 91.4; gender Female"
        plan = pipeline.Plan(route="rag", prompt="p", context_texts=[row_text], citations=[
            {"source": "Mock_Placement.xlsx", "page": 1, "score": 0.71, "dense": 0.71, "bm25": 3.2,
             "text": row_text, "record_id": "students:STU004"},
            {"source": "sample_public_faq.md", "page": 1, "score": 0.6, "dense": 0.6, "bm25": None,
             "text": "Attendance below 75% bars a student from drives.", "record_id": "sample_public_faq.md#p1#c0"},
        ])
        monkeypatch.setattr(pipeline, "prepare", lambda *a, **k: plan)
        monkeypatch.setattr(ollama_client, "generate_ollama_answer",
                            lambda prompt, model, strict=True: "STU004 lives in Coimbatore and scored 91.4 in 10th.")
        out = devtools.debug_question("Where does STU004 live?", "placement")
        blob = json.dumps(out)
        for value in ("Coimbatore", "91.4", "Female", "Neha"):
            assert value not in blob, value
        assert out["rows_in_evidence"] and "values hidden" in out["chunks"][0]["text"]
        assert "STU***4" in out["chunks"][0]["text"]
        assert "Attendance below 75%" in out["chunks"][1]["text"]  # prose stays readable
        assert out["answer"].startswith("[hidden")

    def test_only_demo_roles(self, client):
        login(client, DEV)
        page = client.post("/dev/debug", data={"question": "anything", "role": "developer"}).get_data(as_text=True)
        assert "demo student or the demo officer" in page
        with pytest.raises(ValueError):
            devtools.debug_question("x", "admin")


class TestEval:
    def test_run_saves_and_diffs(self, tmp_path):
        bench = json.loads((devtools.BASE_DIR / "eval" / "benchmark.json").read_text(encoding="utf-8"))
        dev_qs = [q for q in bench if q["split"] == "dev"][:4]
        gold = {q["question"]: q for q in dev_qs}

        def right(question):
            q = gold[question]
            return {"answer": q["gold_answer"] if q["type"] != "unanswerable" else "I could not find this in AMYPO's records.",
                    "sources": [{"record_id": r} for r in q["gold_record_ids"]], "claims": [], "dropped": 0}

        def wrong(question):
            return {"answer": "I could not find this in AMYPO's records.", "sources": [], "claims": [], "dropped": 0}

        path = tmp_path / "last.json"
        first = devtools.run_eval(lambda _: None, "dev", 4, answer_fn=right, result_path=path)
        assert first["diff"] is None and len(first["questions"]) == 4
        assert first["summary"]["accuracy"] == 1.0
        second = devtools.run_eval(lambda _: None, "dev", 4, answer_fn=wrong, result_path=path)
        answerable = [q["id"] for q in dev_qs if q["type"] != "unanswerable"]
        assert second["diff"]["newly_failing"] == sorted(answerable)
        assert second["diff"]["metrics"]["accuracy"] < 0
        assert devtools.last_eval(path)["at"] == second["at"]

    def test_page_starts_job(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr(devtools, "start_job", lambda name, fn, *a: calls.append((name, a)) or True)
        login(client, DEV)
        client.post("/dev/eval", data={"split": "dev", "limit": "3"})
        assert calls == [("eval", ("dev", 3))]

    def test_page_shows_last_run(self, client, tmp_path, monkeypatch):
        path = tmp_path / "shown.json"
        path.write_text(json.dumps({"at": "2026-12-16 10:00:00", "split": "dev",
                                    "summary": {"accuracy": 0.5, "P@3": 0.25, "hallucination_rate": 0.1,
                                                "abstain_rate": 0.2, "latency_p50_s": 1.5},
                                    "questions": [{"id": "D01", "type": "sql", "correct": True, "how": "number",
                                                   "route": "sql", "latency_s": 1.2}],
                                    "diff": {"previous_at": "x", "metrics": {"accuracy": 0.1},
                                             "newly_passing": ["D01"], "newly_failing": []}}), encoding="utf-8")
        monkeypatch.setattr(devtools, "EVAL_RESULT_PATH", path)
        login(client, DEV)
        page = client.get("/dev/eval").get_data(as_text=True)
        assert "Accuracy 0.50" in page and "D01" in page and "Newly passing: D01" in page


class TestJobs:
    def test_one_run_at_a_time(self):
        import threading
        gate = threading.Event()
        assert devtools.start_job("t1", lambda progress: gate.wait(5))
        assert not devtools.start_job("t1", lambda progress: None)
        gate.set()
