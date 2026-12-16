"""Student "Download my data" (phase 6): own record only, never anyone else's."""
import json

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
from src.tickets import add_ticket_message, create_ticket

ME = ("stu_mydata", "MyData@12345", "STU6M1", "Ilsabet Corrow")
OTHER = ("stu_other", "Other@12345", "STU6M2", "Peregrin Vasko")
DEV = ("dev_admin", "DeveloperPass@1234")
OFFICER = ("admin", "admin123")


@pytest.fixture(scope="module", autouse=True)
def people():
    init_auth_db()
    for username, password, sid, name in (ME, OTHER):
        if not get_user_by_username(username):
            create_user(username, password, "student", student_id=sid)
        upsert_student_record({"student_id": sid, "name": name, "cgpa": "8.8" if sid == ME[2] else "6.1",
                               "backlogs": "0", "placement_status": "Eligible"})
    if not get_user_by_username("admin"):
        create_user("admin", "admin123", "placement")
    if not get_user_by_username("dev_admin"):
        create_developer_account("dev_admin", "DeveloperPass@1234")
    conn = get_db_connection()
    conn.execute("UPDATE users SET role = 'developer', active = 1 WHERE username = 'dev_admin'")
    conn.execute("UPDATE users SET must_change_password = 0, active = 1 "
                 "WHERE username IN ('admin', 'dev_admin', ?, ?)", (ME[0], OTHER[0]))
    conn.commit()
    me = get_user_by_username(ME[0])
    other = get_user_by_username(OTHER[0])
    officer = get_user_by_username("admin")
    mine = create_ticket(me["id"], ME[0], "student", "placement", "academic_record", "medium",
                         "My CGPA looks wrong", "Please recheck", ME[2])
    add_ticket_message(mine, officer["id"], "admin", "placement", "Internal: check exam cell", is_internal_note=True)
    add_ticket_message(mine, officer["id"], "admin", "placement", "We are checking it.", is_internal_note=False)
    theirs = create_ticket(other["id"], OTHER[0], "student", "placement", "personal_info", "low",
                           "Other student's ticket", f"{OTHER[3]} here", OTHER[2])
    conn.close()
    yield
    conn = get_db_connection()
    conn.execute("DELETE FROM tickets WHERE id IN (?, ?)", (mine, theirs))
    conn.execute("DELETE FROM student_records WHERE student_id IN (?, ?)", (ME[2], OTHER[2]))
    conn.commit()
    conn.close()


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def login(client, username, password):
    client.get("/logout")
    client.post("/login", data={"username": username, "password": password})
    return client


def test_own_data_returned(client):
    res = login(client, ME[0], ME[1]).get("/profile/my_data")
    assert res.status_code == 200 and res.mimetype == "application/json"
    assert "attachment" in res.headers["Content-Disposition"]
    data = json.loads(res.data)
    assert data["account"]["username"] == ME[0] and data["account"]["student_id"] == ME[2]
    assert data["record"]["student_id"] == ME[2] and data["record"]["name"] == ME[3]
    assert "password_hash" not in json.dumps(data)
    titles = [t["title"] for t in data["tickets"]]
    assert titles == ["My CGPA looks wrong"]
    messages = [m["message"] for m in data["tickets"][0]["messages"]]
    assert "We are checking it." in messages and not any("Internal" in m for m in messages)


@pytest.mark.parametrize("query", ["?student_id=STU6M2", "?id=STU6M2", "?user=stu_other", "?student_id=STU6M2&id=2"])
def test_other_students_id_ignored(client, query):
    res = login(client, ME[0], ME[1]).get("/profile/my_data" + query)
    data = json.loads(res.data)
    assert data["record"]["student_id"] == ME[2]
    text = res.get_data(as_text=True)
    assert OTHER[2] not in text and OTHER[3] not in text and "6.1" not in text


def test_no_route_takes_an_id(client):
    login(client, ME[0], ME[1])
    for url in (f"/profile/my_data/{OTHER[2]}", f"/profile/{OTHER[2]}/my_data"):
        assert client.get(url).status_code == 404


def test_no_other_pii_in_output(client):
    text = login(client, ME[0], ME[1]).get("/profile/my_data").get_data(as_text=True)
    for leak in (OTHER[0], OTHER[2], OTHER[3], "Other student's ticket", "STU001"):
        assert leak not in text


def test_other_student_gets_their_own(client):
    data = json.loads(login(client, OTHER[0], OTHER[1]).get("/profile/my_data").data)
    assert data["record"]["student_id"] == OTHER[2] and ME[3] not in json.dumps(data)


@pytest.mark.parametrize("who", [DEV, OFFICER])
def test_non_students_refused(client, who):
    res = login(client, *who).get("/profile/my_data")
    assert res.status_code == 403


def test_developer_view_as_refused(client):
    login(client, *DEV)
    client.post("/dev/view_as", data={"role": "student", "student_id": "STU001"})
    assert client.get("/profile/my_data").status_code == 403
    client.get("/dev/view_as/stop")


def test_anonymous_refused(client):
    client.get("/logout")
    res = client.get("/profile/my_data")
    assert res.status_code in (302, 401) and b"STU6M1" not in res.data


def test_profile_has_button(client):
    page = login(client, ME[0], ME[1]).get("/profile").get_data(as_text=True)
    assert "Download my data" in page and "/profile/my_data" in page
