"""A student who spots a wrong value in their profile raises a ticket from the profile page."""

import pytest

from app import app
from src.tickets import CATEGORIES_STUDENT


@pytest.fixture
def student():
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
