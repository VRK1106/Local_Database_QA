"""A student who spots a wrong value in their profile raises a ticket from the profile page."""

import pytest

from app import app
from src.tickets import CATEGORIES_STUDENT


@pytest.fixture
def student():
    from src.auth import get_db_connection, init_auth_db
    init_auth_db()
    conn = get_db_connection()  # the seeded student starts with a forced password change
    conn.execute("UPDATE users SET must_change_password = 0 WHERE username = 'stu001'")
    conn.commit()
    conn.close()
    client = app.test_client()
    client.post("/login", data={"username": "stu001", "password": "Password@123"})
    return client


def test_personal_info_is_a_student_ticket_category():
    assert ("personal_info", "Personal Information Discrepancy") in CATEGORIES_STUDENT


def test_profile_offers_a_discrepancy_ticket(student):
    page = student.get("/profile").get_data(as_text=True)
    assert 'action="/tickets/create"' in page
    assert 'name="category" value="personal_info"' in page
    assert "Raise a ticket" in page


def test_profile_ticket_goes_to_the_placement_office(student):
    res = student.post("/tickets/create", data={
        "category": "personal_info", "priority": "medium",
        "title": "Personal information discrepancy: cgpa",
        "description": "Shown 8.2, grade card says 8.4."})
    assert res.status_code == 302 and "/tickets/" in res.headers["Location"]
    page = student.get(res.headers["Location"]).get_data(as_text=True)
    assert "Personal information discrepancy: cgpa" in page and "Shown 8.2, grade card says 8.4." in page


def test_field_picker_lists_only_disputable_fields_once():
    from src.tickets import disputable_fields
    record = {"id": 1, "student_id": "STU001", "updated_at": "2026-09-29 04:23:18", "name": "Aarav Patel",
              "cgpa": 8.2, "CGPA": 8.2, "specialization": "Computer Science", "Branch": "CSE",
              "backlogs": 0, "placed_company": None, "tenth_percent": 88.5}
    fields = disputable_fields(record)
    labels = [label for label, _ in fields]
    assert len(labels) == len(set(labels))
    assert not {"id", "student id", "updated at", "Student ID"} & set(labels)
    shown = dict(fields)
    assert shown["CGPA"] == "8.2" and shown["Branch / Specialization"] == "Computer Science"
    assert shown["10th %"] == "88.5" and shown["Placed company"] == "Not set" and shown["Backlogs"] == "0"


def test_profile_picker_starts_with_a_prompt_and_hides_system_fields(student):
    page = student.get("/profile").get_data(as_text=True)
    picker = page[page.index('id="discrepancy-field"'):page.index("</select>", page.index('id="discrepancy-field"'))]
    assert "Choose a field" in picker and "Other" in picker
    assert "updated at" not in picker and "student id" not in picker.lower() and "(shown:" not in picker
