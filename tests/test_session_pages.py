"""Signed-in pages must not be kept by the browser: after logout, Back has to reach /login,
not a stale copy of the page that then fails with 'session expired'."""

import pytest

from app import app


@pytest.fixture
def student():
    client = app.test_client()
    res = client.post("/login", data={"username": "stu001", "password": "Password@123"})
    assert res.status_code == 302
    return client


def test_signed_in_pages_are_not_cached(student):
    res = student.get("/")
    assert res.status_code == 200
    assert "no-store" in res.headers["Cache-Control"]
    assert res.headers.get("Pragma") == "no-cache" and res.headers.get("Expires") == "0"


def test_after_logout_the_page_sends_you_to_login(student):
    student.get("/logout")
    res = student.get("/")
    assert res.status_code == 302 and "/login" in res.headers["Location"]
    assert "no-store" in res.headers["Cache-Control"]


def test_static_files_stay_cacheable(student):
    res = student.get("/static/js/safe_html.js")
    assert "no-store" not in res.headers.get("Cache-Control", "")


def test_base_page_reloads_when_restored_from_back_forward_cache(student):
    assert "event.persisted" in student.get("/").get_data(as_text=True)
