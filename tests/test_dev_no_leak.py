"""Sweep: as the developer, follow every nav link and /dev page and look for student data.

A seeded fake student (account, record, ticket) and an internal document's text must not
appear anywhere the developer can reach. /dev/users lists staff accounts only.
"""
import re

import pytest

from app import app
from src.auth import (
    create_developer_account,
    create_user,
    get_db_connection,
    get_user_by_username,
    init_auth_db,
    upsert_student_record,
)
from src.tickets import create_ticket

DEV = ("dev_admin", "DeveloperPass@1234")
STU_USER = "stu5l9"
STU_ID = "STU5L9"
STU_NAME = "Marisol Thackeray"
LEAKS = (STU_USER, STU_ID, STU_NAME, "Thackeray", "9.13", "My leaked complaint")
# A line from an internal document (sample_internal_placement_strategy_memo.txt)
INTERNAL_DOC = "sample_internal_placement_strategy_memo.txt"


@pytest.fixture(scope="module", autouse=True)
def seeded():
    init_auth_db()
    if not get_user_by_username(STU_USER):
        create_user(STU_USER, "Leak@12345", "student", student_id=STU_ID)
    if not get_user_by_username("dev_admin"):
        create_developer_account("dev_admin", "DeveloperPass@1234")
    if not get_user_by_username("admin"):
        create_user("admin", "admin123", "placement")
    conn = get_db_connection()
    conn.execute("UPDATE users SET role = 'developer', active = 1, must_change_password = 0 WHERE username = 'dev_admin'")
    conn.commit()
    stu = get_user_by_username(STU_USER)
    upsert_student_record({"student_id": STU_ID, "name": STU_NAME, "cgpa": "9.13", "placement_status": "Placed"})
    ticket = create_ticket(stu["id"], STU_USER, "student", "placement", "personal_info", "high",
                           "My leaked complaint", f"{STU_NAME} needs a fix", STU_ID)
    conn.close()
    yield
    conn = get_db_connection()
    conn.execute("DELETE FROM tickets WHERE id = ?", (ticket,))
    conn.execute("DELETE FROM student_records WHERE student_id = ?", (STU_ID,))
    conn.execute("DELETE FROM users WHERE username = ?", (STU_USER,))
    conn.commit()
    conn.close()


@pytest.fixture
def dev():
    app.config["TESTING"] = True
    with app.test_client() as c:
        c.post("/login", data={"username": DEV[0], "password": DEV[1]})
        yield c


def internal_doc_lines():
    from src.config import DOCUMENTS_DIR
    path = DOCUMENTS_DIR / INTERNAL_DOC
    if not path.exists():
        return []
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if len(l.strip()) > 40][:5]


def reachable_pages(client):
    """Every same-site GET link on the dashboard and its nav, plus the /dev pages."""
    page = client.get("/dev").get_data(as_text=True)
    links = set(re.findall(r'href="(/[^"#?]*)', page))
    links |= {"/dev", "/dev/users", "/dev/index", "/dev/logs", "/dev/debug", "/dev/eval", "/dev/config",
              "/dev/backups", "/dev/danger", "/system_info", "/tickets", "/profile", "/", "/settings"}
    return sorted(l for l in links if not l.startswith(("/static", "/logout", "/dev/view_as")))


def test_no_student_data_on_any_reachable_page(dev):
    doc_lines = internal_doc_lines()
    for path in reachable_pages(dev):
        res = dev.get(path)
        if res.status_code != 200:
            continue
        text = res.get_data(as_text=True)
        for leak in LEAKS:
            assert leak.lower() not in text.lower(), f"{path} shows {leak!r}"
        for line in doc_lines:
            assert line not in text, f"{path} shows internal document text"


def test_users_page_lists_staff_only(dev):
    text = dev.get("/dev/users").get_data(as_text=True)
    assert "dev_admin" in text and "admin" in text
    assert STU_USER not in text and "stu001" not in text
    assert "Student accounts:" in text


def test_developer_cannot_change_student_accounts(dev):
    stu = get_user_by_username(STU_USER)
    dev.post("/dev/update_user_role", data={"user_id": stu["id"], "new_role": "developer"})
    dev.post("/dev/toggle_user_status", data={"user_id": stu["id"], "active": "0"})
    after = get_user_by_username(STU_USER)
    assert after["role"] == "student" and after["active"] == 1


def test_developer_cannot_demote_staff_to_student(dev):
    off = get_user_by_username("admin")
    dev.post("/dev/update_user_role", data={"user_id": off["id"], "new_role": "student"})
    assert get_user_by_username("admin")["role"] == "placement"


def test_index_page_lists_file_names_not_text(dev):
    text = dev.get("/dev/index").get_data(as_text=True)
    for line in internal_doc_lines():
        assert line not in text
