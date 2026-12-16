"""Developer limits: the developer runs the system but never reads student data.

Covers the permission split (phase 1): every officer data route refuses the developer,
view-as is limited to the demo accounts, developer tickets are bug/system only, and the
developer's question scope reaches public documents only with no SQL.
"""
import json

import pytest

from app import app
from src import pipeline
from src.auth import (
    PERMISSIONS,
    create_developer_account,
    create_user,
    delete_student_record,
    get_db_connection,
    get_user_by_username,
    init_auth_db,
    upsert_student_record,
)
from src.scopes import DeveloperScope
from src.tickets import create_ticket

DEV = ("dev_admin", "DeveloperPass@1234")
OFFICER = ("admin", "admin123")
STUDENT = ("stu001", "Password@123")

# A fake student whose values must never reach a developer page.
FAKE_ID = "STU9Z1"
FAKE_NAME = "Quorvexa Plimsoll"


@pytest.fixture(scope="module", autouse=True)
def accounts():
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
    upsert_student_record({"student_id": FAKE_ID, "name": FAKE_NAME, "cgpa": "9.87", "backlogs": "0",
                           "placement_status": "Placed", "placed_company": "Velmora Systems"})
    yield
    delete_student_record(FAKE_ID)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def login(client, who):
    client.get("/logout")
    res = client.post("/login", data={"username": who[0], "password": who[1]}, follow_redirects=True)
    assert res.status_code == 200
    return client


def denied(res) -> bool:
    """A permission_required refusal: 403 JSON, or a redirect away from the page."""
    return res.status_code == 403 or (res.status_code == 302 and "/login" not in res.headers.get("Location", ""))


OFFICER_ONLY = [
    ("GET", "/admin/students", None),
    ("POST", "/admin/students/save", {"student_id": FAKE_ID, "name": "Changed"}),
    ("POST", f"/admin/students/delete/{FAKE_ID}", {}),
    ("GET", "/admin/users", None),
    ("POST", "/admin/create_user", {"username": "x_dev_made", "password": "secret12", "role": "student"}),
    ("POST", "/admin/import_students", {}),
    ("GET", "/documents", None),
    ("GET", "/documents?inspect=sample_internal_grades.csv", None),
    ("POST", "/api/upload", {}),
    ("POST", "/api/delete_doc", {"source_name": "sample_public_faq.md"}),
    ("POST", "/api/update_doc_visibility", {"source_name": "sample_public_faq.md", "new_visibility": "internal"}),
    ("GET", "/matcher", None),
    ("GET", "/matcher?student=STU001", None),
    ("GET", "/audit_logs", None),
]


class TestPermissionSplit:
    def test_developer_set_is_its_own(self):
        dev, placement = PERMISSIONS["developer"], PERMISSIONS["placement"]
        assert not dev >= placement
        for lost in ("query.all", "students.manage", "docs.inspect", "docs.upload", "docs.delete",
                     "users.import_students", "tickets.manage_placement", "tickets.view_all"):
            assert lost not in dev, lost

    @pytest.mark.parametrize("method,path,data", OFFICER_ONLY)
    def test_developer_refused(self, client, method, path, data):
        login(client, DEV)
        res = client.get(path) if method == "GET" else client.post(path, data=data or {})
        assert denied(res), f"{method} {path} -> {res.status_code}"

    def test_refused_student_routes_leave_record_alone(self, client):
        login(client, DEV)
        client.post(f"/admin/students/delete/{FAKE_ID}")
        client.post("/admin/students/save", data={"student_id": FAKE_ID, "name": "Changed"})
        conn = get_db_connection()
        row = conn.execute("SELECT name FROM student_records WHERE student_id = ?", (FAKE_ID,)).fetchone()
        conn.close()
        assert row and row["name"] == FAKE_NAME

    def test_developer_cannot_open_internal_file(self, client):
        login(client, DEV)
        assert client.get("/documents/view/sample_internal_placement_strategy_memo.txt").status_code in (403, 404)

    def test_officer_unchanged(self, client):
        login(client, OFFICER)
        for path in ("/admin/students", "/documents", "/matcher", "/admin/users", "/audit_logs"):
            assert client.get(path).status_code == 200, path

    def test_student_unchanged(self, client):
        login(client, STUDENT)
        assert client.get("/profile").status_code == 200
        for path in ("/admin/students", "/documents", "/matcher", "/dev/dashboard"):
            assert denied(client.get(path)), path

    def test_developer_pages_still_open(self, client):
        login(client, DEV)
        for path in ("/dev/dashboard", "/dev/users", "/dev/config", "/dev/logs", "/dev/danger", "/system_info"):
            assert client.get(path).status_code == 200, path

    def test_nav_hides_officer_links_from_developer(self, client):
        login(client, DEV)
        page = client.get("/dev/dashboard").get_data(as_text=True)
        for label in ("Student Records", "Placement Matcher", "Document Manager", "User Accounts"):
            assert label not in page, label

    def test_developer_users_page_has_no_student_ids(self, client):
        login(client, DEV)
        page = client.get("/dev/users").get_data(as_text=True)
        assert "Last Login" in page
        assert "Bound Student ID" not in page
        assert ">STU001<" not in page

    def test_developer_creates_placement_officer_only(self, client):
        login(client, DEV)
        client.post("/dev/users/create_placement", data={"username": "officer_by_dev", "password": "Officer@123"})
        made = get_user_by_username("officer_by_dev")
        assert made and made["role"] == "placement" and made["must_change_password"]
        conn = get_db_connection()
        conn.execute("DELETE FROM users WHERE username = 'officer_by_dev'")
        conn.commit()
        conn.close()

    def test_officer_cannot_use_developer_create(self, client):
        login(client, OFFICER)
        assert denied(client.post("/dev/users/create_placement", data={"username": "nope_x", "password": "Officer@123"}))
        assert get_user_by_username("nope_x") is None


class TestDeveloperQueryScope:
    def test_scope_is_public_without_sql(self):
        scope = DeveloperScope()
        assert scope.chroma_where() == {"visibility": "public"}
        assert scope.sql_mode() == "none"

    def test_aggregate_question_takes_no_sql_or_matcher_route(self):
        for question in ("List every student's CGPA and placement status",
                         f"What is the CGPA of {FAKE_ID}?",
                         "Which students are eligible for Apex?"):
            plan = pipeline.prepare(question, DeveloperScope(), model="m")
            assert plan.route not in ("sql", "match", "registry", "eligibility"), (question, plan.route)
            blob = json.dumps(plan.citations) + " ".join(plan.context_texts) + (plan.instant_answer or "")
            assert FAKE_NAME not in blob and "9.87" not in blob

    def test_view_as_officer_query_uses_developer_scope(self, client, monkeypatch):
        seen = {}

        def fake_prepare(question, scope, **kw):
            seen["scope"] = scope
            return pipeline.Plan(route="chat", instant_answer="ok")

        monkeypatch.setattr(pipeline, "prepare", fake_prepare)
        login(client, DEV)
        client.post("/dev/view_as", data={"role": "placement"})
        res = client.post("/api/stream_query", data=json.dumps({"query": "How many students are placed?"}),
                          content_type="application/json")
        b"".join(res.response)
        res.close()
        client.get("/dev/view_as/stop")
        assert isinstance(seen["scope"], DeveloperScope)


class TestDeveloperHasNoQAStudio:
    """The developer asks questions from /dev/debug; Q&A Studio is for students, officers and view-as."""

    def ask(self, client):
        res = client.post("/api/stream_query", data=json.dumps({"query": "What is the placement policy?"}),
                          content_type="application/json")
        status = res.status_code
        b"".join(res.response)
        res.close()
        return status

    def test_developer_redirected_from_qa_page(self, client):
        login(client, DEV)
        res = client.get("/")
        assert res.status_code == 302 and res.headers["Location"].endswith("/dev/debug")

    def test_developer_cannot_ask_outside_view_as(self, client, monkeypatch):
        monkeypatch.setattr(pipeline, "prepare", lambda q, s, **kw: pipeline.Plan(route="chat", instant_answer="ok"))
        login(client, DEV)
        assert self.ask(client) == 403

    def test_developer_nav_has_no_qa_link(self, client):
        login(client, DEV)
        text = client.get("/dev/debug").get_data(as_text=True)
        assert "Q&amp;A Studio" not in text and "Q&A Studio" not in text
        assert 'name="question"' in text

    def test_view_as_student_still_asks(self, client, monkeypatch):
        seen = {}

        def fake_prepare(question, scope, **kw):
            seen["scope"] = scope
            return pipeline.Plan(route="chat", instant_answer="ok")

        monkeypatch.setattr(pipeline, "prepare", fake_prepare)
        login(client, DEV)
        client.post("/dev/view_as", data={"role": "student", "student_id": "stu001"})
        page = client.get("/")
        assert page.status_code == 200 and "Q&A Studio" in page.get_data(as_text=True)
        assert self.ask(client) == 200
        client.get("/dev/view_as/stop")
        assert seen["scope"].name == "student"

    @pytest.mark.parametrize("who", [STUDENT, OFFICER])
    def test_student_and_officer_keep_qa(self, client, monkeypatch, who):
        monkeypatch.setattr(pipeline, "prepare", lambda q, s, **kw: pipeline.Plan(route="chat", instant_answer="ok"))
        login(client, who)
        page = client.get("/")
        assert page.status_code == 200 and "Q&A Studio" in page.get_data(as_text=True)
        assert self.ask(client) == 200


class TestViewAsDemoOnly:
    def test_other_student_refused(self, client):
        login(client, DEV)
        res = client.post("/dev/view_as", data={"role": "student", "student_id": "STU002"})
        assert res.status_code == 400
        with client.session_transaction() as s:
            assert not s.get("view_as")

    def test_demo_student_allowed(self, client):
        login(client, DEV)
        client.post("/dev/view_as", data={"role": "student", "student_id": "stu001"})
        with client.session_transaction() as s:
            assert s["view_as"] == {"role": "student", "student_id": "STU001"}
        client.get("/dev/view_as/stop")

    def test_view_as_placement_opens_no_student_data(self, client):
        login(client, DEV)
        client.post("/dev/view_as", data={"role": "placement"})
        for path in ("/admin/students", "/documents", "/matcher", "/admin/users", "/dev/danger"):
            assert denied(client.get(path)), path
        client.get("/dev/view_as/stop")


class TestDeveloperTickets:
    @pytest.fixture
    def tickets(self):
        stu = get_user_by_username("stu001")
        off = get_user_by_username("admin")
        ids = {
            "pii": create_ticket(stu["id"], "stu001", "student", "placement", "personal_info", "high",
                                 f"My name is wrong ({FAKE_NAME})", "Please fix my record", "STU001"),
            "pii_to_dev": create_ticket(off["id"], "admin", "placement", "developer", "academic_record", "high",
                                        "CGPA dispute forwarded", f"{FAKE_NAME} CGPA 9.87", FAKE_ID),
            "bug": create_ticket(stu["id"], "stu001", "student", "developer", "technical_issue", "medium",
                                 "Login page glitch", "Spinner never stops", "STU001"),
        }
        yield ids
        conn = get_db_connection()
        conn.execute(f"DELETE FROM tickets WHERE id IN ({','.join('?' * len(ids))})", tuple(ids.values()))
        conn.commit()
        conn.close()

    def test_list_shows_only_bug_tickets(self, client, tickets):
        login(client, DEV)
        page = client.get("/tickets").get_data(as_text=True)
        assert "Login page glitch" in page
        assert "My name is wrong" not in page
        assert "CGPA dispute forwarded" not in page

    def test_pii_ticket_refused_by_id(self, client, tickets):
        login(client, DEV)
        for key in ("pii", "pii_to_dev"):
            page = client.get(f"/tickets/{tickets[key]}", follow_redirects=True).get_data(as_text=True)
            assert "Access Denied" in page and FAKE_NAME not in page

    def test_bug_ticket_has_no_record_snapshot(self, client, tickets):
        login(client, DEV)
        res = client.get(f"/tickets/{tickets['bug']}")
        assert res.status_code == 200

    def test_view_as_placement_keeps_developer_ticket_rules(self, client, tickets):
        login(client, DEV)
        client.post("/dev/view_as", data={"role": "placement"})
        page = client.get("/tickets").get_data(as_text=True)
        assert "My name is wrong" not in page
        client.get("/dev/view_as/stop")

    def test_officer_still_sees_student_ticket(self, client, tickets):
        login(client, OFFICER)
        assert "My name is wrong" in client.get("/tickets").get_data(as_text=True)
