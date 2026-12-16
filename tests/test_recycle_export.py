"""Officer exports and the recycle bin (phase 5).

Soft-deleted students and documents must vanish from every store a question can reach
(auth.db, records.db SQL, the matcher, hybrid search) and come back on restore. Time is
passed in, so the 30-day purge is tested without waiting.
"""
import csv
import datetime as dt
import io

import pytest

import app as app_module
from src import matcher, records, recycle
from src.auth import (
    create_developer_account,
    create_user,
    delete_student_record,
    get_all_student_records,
    get_db_connection,
    get_deleted_student_records,
    get_student_record_by_id,
    get_user_by_username,
    init_auth_db,
    restore_student_record,
    upsert_student_record,
)
from src.ingest import index_file, sync_documents
from src.retrieval import hybrid_search
from src.structured_query import get_student_record
from src.vectorstore import stats

DEV = ("dev_admin", "DeveloperPass@1234")
OFFICER = ("admin", "admin123")
STUDENT = ("stu001", "Password@123")

FAKE_ID = "STU7K3"
FAKE_NAME = "Orlaith Quenby"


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


@pytest.fixture
def fake_student():
    upsert_student_record({"student_id": FAKE_ID, "name": FAKE_NAME, "cgpa": "8.42", "backlogs": "1",
                           "placement_status": "Eligible"})
    yield FAKE_ID
    conn = get_db_connection()
    conn.execute("DELETE FROM student_records WHERE student_id = ?", (FAKE_ID,))
    conn.commit()
    conn.close()


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as c:
        yield c


def login(client, who):
    client.get("/logout")
    client.post("/login", data={"username": who[0], "password": who[1]})
    return client


# -------------------------------------------------------------------------
# Exports
# -------------------------------------------------------------------------

class TestExport:
    def test_students_csv(self, client, fake_student):
        res = login(client, OFFICER).get("/admin/students/export?format=csv")
        assert res.status_code == 200 and res.mimetype == "text/csv"
        assert "attachment" in res.headers["Content-Disposition"]
        rows = list(csv.DictReader(io.StringIO(res.get_data(as_text=True).lstrip("﻿"))))
        mine = [r for r in rows if r["student_id"] == FAKE_ID]
        assert mine and mine[0]["name"] == FAKE_NAME and mine[0]["cgpa"] == "8.42"
        assert len(rows) == len(get_all_student_records())

    def test_students_xlsx(self, client, fake_student):
        from openpyxl import load_workbook
        res = login(client, OFFICER).get("/admin/students/export?format=xlsx")
        assert res.status_code == 200 and res.mimetype.endswith("spreadsheetml.sheet")
        ws = load_workbook(io.BytesIO(res.data)).active
        header = [c.value for c in ws[1]]
        assert header[:2] == ["student_id", "name"]
        assert any(row[0] == FAKE_ID and row[1] == FAKE_NAME for row in ws.iter_rows(min_row=2, values_only=True))

    def test_formula_cells_escaped(self, client):
        upsert_student_record({"student_id": "STU7K4", "name": "=HYPERLINK(\"http://x\",\"y\")", "cgpa": "7"})
        try:
            text = login(client, OFFICER).get("/admin/students/export").get_data(as_text=True)
            assert "'=HYPERLINK" in text
        finally:
            conn = get_db_connection()
            conn.execute("DELETE FROM student_records WHERE student_id = 'STU7K4'")
            conn.commit()
            conn.close()

    def test_documents_csv_and_xlsx(self, client):
        login(client, OFFICER)
        text = client.get("/documents/export").get_data(as_text=True)
        rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
        assert {r["name"] for r in rows} == {d["name"] for d in stats()["source_details"]}
        assert set(rows[0]) == {"name", "visibility", "chunks", "pages", "size_kb"}
        assert client.get("/documents/export?format=xlsx").data[:2] == b"PK"

    def test_export_audited(self, client, fake_student):
        login(client, OFFICER).get("/admin/students/export")
        conn = get_db_connection()
        row = conn.execute("SELECT action, status FROM audit_logs WHERE action = 'students.export' ORDER BY id DESC").fetchone()
        conn.close()
        assert row and row["status"] == "success"

    @pytest.mark.parametrize("who", [DEV, STUDENT])
    def test_others_refused(self, client, who, fake_student):
        login(client, who)
        for url in ("/admin/students/export", "/admin/students/export?format=xlsx", "/documents/export",
                    "/admin/recycle_bin"):
            res = client.get(url)
            assert res.status_code in (302, 403), (who[0], url)
            assert FAKE_NAME.encode() not in res.data
        for url in (f"/admin/recycle_bin/student/{FAKE_ID}/restore", "/admin/recycle_bin/document/restore"):
            assert client.post(url, data={"trash_file": "x"}).status_code in (302, 403)


# -------------------------------------------------------------------------
# Student soft delete
# -------------------------------------------------------------------------

class TestStudentRecycle:
    def test_delete_hides_and_undo_restores(self, client, fake_student):
        login(client, OFFICER)
        client.post(f"/admin/students/delete/{FAKE_ID}")
        assert get_student_record_by_id(FAKE_ID) is None
        assert FAKE_ID not in {r["student_id"] for r in get_all_student_records()}
        assert FAKE_NAME not in client.get("/admin/students").get_data(as_text=True)
        assert FAKE_ID not in client.get("/admin/students/export").get_data(as_text=True)
        bin_page = client.get("/admin/recycle_bin").get_data(as_text=True)
        assert FAKE_NAME in bin_page and ">30<" in bin_page
        # the row is still there, only marked
        assert any(r["student_id"] == FAKE_ID for r in get_all_student_records(include_deleted=True))

        client.post(f"/admin/recycle_bin/student/{FAKE_ID}/restore")
        assert get_student_record_by_id(FAKE_ID)["name"] == FAKE_NAME
        assert FAKE_NAME in client.get("/admin/students").get_data(as_text=True)
        assert FAKE_ID not in {r["student_id"] for r in get_deleted_student_records()}

    def test_saving_again_brings_it_back(self, fake_student):
        delete_student_record(FAKE_ID)
        upsert_student_record({"student_id": FAKE_ID, "name": FAKE_NAME, "cgpa": "8.5"})
        assert get_student_record_by_id(FAKE_ID) is not None


@pytest.fixture
def roster_student():
    """A student present in both auth.db and a records.db roster table."""
    entry = next((e for e in records.catalog()
                  if {"student_id", "cgpa"} <= {c["name"] for c in e["columns"]}), None)
    if not entry:
        pytest.skip("no roster table loaded")
    conn = records.query_connection({entry["table"]})
    sid = str(conn.execute(f'SELECT student_id FROM "{entry["table"]}" ORDER BY student_id DESC LIMIT 1').fetchone()[0]).upper()
    conn.close()
    had_record = get_student_record_by_id(sid) is not None
    if not had_record:
        upsert_student_record({"student_id": sid, "name": "Roster Person", "cgpa": "7"})
    delete_student_record(sid)
    yield entry["table"], sid
    restore_student_record(sid)
    if not had_record:
        conn = get_db_connection()
        conn.execute("DELETE FROM student_records WHERE student_id = ?", (sid,))
        conn.commit()
        conn.close()


class TestHiddenEverywhere:
    def test_records_sql_skips_deleted(self, roster_student):
        table, sid = roster_student
        conn = records.query_connection({table})
        try:
            ids = {str(r[0]).upper() for r in conn.execute(f'SELECT student_id FROM "{table}"')}
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE UPPER(student_id) = ?', (sid,)).fetchone()[0]
        finally:
            conn.close()
        assert sid not in ids and count == 0

    def test_record_lookup_fallback_skips_deleted(self, roster_student):
        _, sid = roster_student
        assert get_student_record(sid, app_module.DOCUMENTS_DIR) is None

    def test_matcher_skips_deleted(self, roster_student):
        _, sid = roster_student
        try:
            data = matcher.Data()
        except matcher.MatchDataMissing:
            pytest.skip("no match data")
        assert sid not in data.students

    def test_search_skips_deleted_rows(self, roster_student):
        _, sid = roster_student
        hits = hybrid_search(f"student {sid} cgpa backlogs", top_k=12)
        for h in hits:
            rid = h.get("record_id") or ""
            if ":" in rid:
                assert sid not in rid.upper() and sid not in (h.get("text") or "").upper()

    def test_restore_shows_again(self, roster_student):
        table, sid = roster_student
        restore_student_record(sid)
        conn = records.query_connection({table})
        try:
            assert conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE UPPER(student_id) = ?', (sid,)).fetchone()[0] >= 1
        finally:
            conn.close()
        assert any(sid in ((h.get("record_id") or "") + (h.get("text") or "")).upper()
                   for h in hybrid_search(f"student {sid} cgpa backlogs", top_k=12))


# -------------------------------------------------------------------------
# Document soft delete
# -------------------------------------------------------------------------

UNIQUE = "zorblaxian"


@pytest.fixture
def doc_dir(tmp_path, monkeypatch):
    docs = tmp_path / "documents"
    docs.mkdir()
    path = docs / "recycle_probe.txt"
    path.write_text(f"The {UNIQUE} rule: every {UNIQUE} applicant must bring two forms. " * 3, encoding="utf-8")
    assert index_file(path, "internal") > 0
    monkeypatch.setattr(app_module, "DOCUMENTS_DIR", docs)
    yield docs
    from src.vectorstore import delete_source_chunks
    delete_source_chunks("recycle_probe.txt")
    conn = get_db_connection()
    conn.execute("DELETE FROM deleted_documents WHERE name = 'recycle_probe.txt'")
    conn.commit()
    conn.close()


def _indexed(name):
    from src.vectorstore import invalidate_stats_cache
    invalidate_stats_cache()
    return name in {d["name"] for d in stats()["source_details"]}


def _found():
    return any(UNIQUE in (h.get("text") or "") for h in hybrid_search(f"{UNIQUE} rule applicant", top_k=10))


class TestDocumentRecycle:
    def test_delete_hides_and_restore_brings_back(self, client, doc_dir):
        assert _indexed("recycle_probe.txt") and _found()
        login(client, OFFICER).post("/api/delete_doc", data={"source_name": "recycle_probe.txt"})
        assert not (doc_dir / "recycle_probe.txt").exists()
        assert len(list((doc_dir / ".trash").iterdir())) == 1
        assert not _indexed("recycle_probe.txt") and not _found()
        # a sync of the folder does not pick it up from the bin
        sync_documents(doc_dir, log=lambda m: None)
        assert not _indexed("recycle_probe.txt")

        page = client.get("/admin/recycle_bin").get_data(as_text=True)
        assert "recycle_probe.txt" in page
        trash_file = recycle.deleted_documents()[0]["trash_file"]
        client.post("/admin/recycle_bin/document/restore", data={"trash_file": trash_file})
        assert (doc_dir / "recycle_probe.txt").is_file()
        assert _indexed("recycle_probe.txt") and _found()
        assert not any(d["name"] == "recycle_probe.txt" for d in recycle.deleted_documents())

    def test_restore_refuses_when_name_taken(self, doc_dir):
        recycle.delete_document("recycle_probe.txt", "admin", documents_dir=doc_dir)
        (doc_dir / "recycle_probe.txt").write_text("new upload", encoding="utf-8")
        trash_file = next(d["trash_file"] for d in recycle.deleted_documents() if d["name"] == "recycle_probe.txt")
        with pytest.raises(recycle.RecycleError):
            recycle.restore_document(trash_file, documents_dir=doc_dir)
        assert (doc_dir / ".trash" / trash_file).is_file()

    def test_bad_names_refused(self, doc_dir):
        for bad in ("../auth.db", ".trash", ""):
            with pytest.raises(recycle.RecycleError):
                recycle.delete_document(bad, "admin", documents_dir=doc_dir)


# -------------------------------------------------------------------------
# Purge after 30 days
# -------------------------------------------------------------------------

class TestPurge:
    def test_purges_only_older_than_30_days(self, doc_dir, fake_student):
        now = dt.datetime(2026, 12, 16, 12, 0)
        upsert_student_record({"student_id": "STU7K5", "name": "Recent Delete", "cgpa": "7"})
        delete_student_record(FAKE_ID, now=now - dt.timedelta(days=31))
        delete_student_record("STU7K5", now=now - dt.timedelta(days=5))
        recycle.delete_document("recycle_probe.txt", "admin", documents_dir=doc_dir, now=now - dt.timedelta(days=31))
        trash_file = next(d["trash_file"] for d in recycle.deleted_documents() if d["name"] == "recycle_probe.txt")
        try:
            out = recycle.purge_expired(now=now, documents_dir=doc_dir)
            assert out["students"] >= 1 and out["documents"] >= 1
            remaining = {r["student_id"] for r in get_all_student_records(include_deleted=True)}
            assert FAKE_ID not in remaining and "STU7K5" in remaining
            assert not (doc_dir / ".trash" / trash_file).exists()
            assert not any(d["trash_file"] == trash_file for d in recycle.deleted_documents())
        finally:
            conn = get_db_connection()
            conn.execute("DELETE FROM student_records WHERE student_id = 'STU7K5'")
            conn.commit()
            conn.close()

    def test_days_left(self):
        now = dt.datetime(2026, 12, 16, 12, 0)
        assert recycle.days_left("2026-12-06 12:00:00", now) == 20
        assert recycle.days_left("2026-10-01 00:00:00", now) == 0
