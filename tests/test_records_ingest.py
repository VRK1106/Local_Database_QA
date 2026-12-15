"""Phase 2: loading any CSV / Excel / SQLite table into the records DB, the catalog,
record cards, and the one ingest sync (idempotent, keeps visibility).

The vector store and embedder are replaced with in-memory fakes, so nothing here touches
the shared test index or the documents/ folder.
"""

import sqlite3

import pandas as pd
import pytest

from src import ingest, records
from src.records import detect_header_row, detect_primary_key, frame_from_rows


# ---------------------------------------------------------------- header detection

def test_header_found_under_title_line_in_csv(tmp_path):
    f = tmp_path / "courses.csv"
    f.write_text("AMYPO Course Catalogue 2025-26\n\nCourse_Code,Course_Name,Credits\nAMY101,Python,4\nAMY102,DSA,4\n",
                 encoding="utf-8")
    (name, frame, _), = records.read_tables(f)
    assert name == "courses"
    assert list(frame.columns) == ["course_code", "course_name", "credits"]
    assert frame["course_code"].tolist() == ["AMY101", "AMY102"]


def test_header_found_under_excel_summary_block(tmp_path):
    rows = [
        ["Placement Tracker Summary", None, None, None],
        ["Total Students", "Placement Rate", "Average Salary", None],
        [30, 0, 0, None],
        [None, None, None, None],
        ["Student ID", "Name", "CGPA", "Backlogs"],
        ["STU001", "Aarav Patel", 8.2, 0],
        ["STU002", "Priya Sharma", 9.1, 0],
    ]
    f = tmp_path / "sample_internal_roster.xlsx"
    pd.DataFrame(rows).to_excel(f, header=False, index=False)
    (name, frame, _), = records.read_tables(f)
    assert name == "roster"  # visibility prefix is not part of the table name
    assert list(frame.columns) == ["student_id", "name", "cgpa", "backlogs"]
    assert len(frame) == 2


def test_header_row_is_first_full_width_label_row():
    rows = [["Report"], ["", ""], ["id", "score", "grade"], ["1", "90", "O"], ["2", "80", "A+"]]
    assert detect_header_row(rows) == 2


# ---------------------------------------------------------------- primary keys and types

def frame(rows, cols):
    return pd.DataFrame(rows, columns=cols, dtype=object)


def test_pk_single_id_column():
    assert detect_primary_key(frame([["S1", "a"], ["S2", "b"]], ["student_id", "name"])) == ["student_id"]


def test_pk_composite_id_pair():
    f = frame([["S1", "C1", "90"], ["S1", "C2", "80"], ["S2", "C1", "70"]], ["student_id", "course_code", "total"])
    assert detect_primary_key(f) == ["student_id", "course_code"]


def test_pk_id_plus_other_column():
    f = frame([["S1", "Python", "4"], ["S1", "SQL", "3"], ["S2", "Python", "2"]], ["student_id", "skill", "level"])
    assert detect_primary_key(f) == ["student_id", "skill"]


def test_pk_first_unique_text_column_when_no_id():
    f = frame([["Apex", "12"], ["Nimbus", "8"]], ["company", "ctc"])
    assert detect_primary_key(f) == ["company"]


def test_pk_none_means_row_numbers():
    f = frame([["1", "x"], ["1", "x"]], ["a", "b"])
    assert detect_primary_key(f) == []
    assert records.row_key({"a": "1", "b": "x"}, [], 4) == "5"


def test_key_columns_stay_text_and_types_are_detected(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("emp_id,score,ratio,note\n007,10,0.5,ok\n008,12,1.25,fine\n", encoding="utf-8")
    db = tmp_path / "r.db"
    (entry,) = records.store_file(f, "h1", db)
    types = {c["name"]: c["type"] for c in entry["columns"]}
    assert entry["primary_key"] == ["emp_id"]
    assert types == {"emp_id": "TEXT", "score": "INTEGER", "ratio": "REAL", "note": "TEXT"}
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT emp_id FROM t ORDER BY emp_id").fetchall() == [("007",), ("008",)]
    conn.close()


def test_sqlite_file_uses_declared_primary_key(tmp_path):
    src = tmp_path / "college.db"
    conn = sqlite3.connect(src)
    conn.execute("CREATE TABLE enrol (roll TEXT, course TEXT, mark INTEGER, PRIMARY KEY (roll, course))")
    conn.execute("CREATE TABLE staff (name TEXT, dept TEXT)")
    conn.executemany("INSERT INTO enrol VALUES (?, ?, ?)", [("R1", "C1", 90), ("R1", "C2", 70)])
    conn.execute("INSERT INTO staff VALUES ('Asha', 'CSE')")
    conn.commit()
    conn.close()
    entries = {e["table"]: e for e in records.store_file(src, "h", tmp_path / "r.db")}
    assert set(entries) == {"enrol", "staff"}
    assert entries["enrol"]["primary_key"] == ["roll", "course"]


# ---------------------------------------------------------------- catalog and record ids

def test_catalog_has_samples_rowcount_and_feeds_the_prompt(tmp_path):
    f = tmp_path / "sample_public_courses.csv"
    f.write_text("course_code,credits\n" + "".join(f"C{i},{i}\n" for i in range(10)), encoding="utf-8")
    db = tmp_path / "r.db"
    records.store_file(f, "h", db)
    (entry,) = records.catalog(db_path=db)
    assert entry["table"] == "courses" and entry["row_count"] == 10 and entry["primary_key"] == ["course_code"]
    assert all(len(c["samples"]) == 3 for c in entry["columns"])
    prompt = records.schema_prompt([entry])
    assert "Table 'courses'" in prompt and "10 rows" in prompt and "primary key: course_code" in prompt
    assert "credits INTEGER" in prompt
    assert records.catalog({"other.csv"}, db_path=db) == []


def test_record_ids_for_rows_and_composite_keys():
    assert records.make_record_id(table="students", key="STU001") == "students:STU001"
    key = records.row_key({"student_id": "STU001", "course_code": "AMY101"}, ["student_id", "course_code"], 0)
    assert records.make_record_id(table="grades", key=key) == "grades:STU001|AMY101"
    assert records.make_record_id(file="policy.pdf", page=3, chunk=12) == "policy.pdf#p3#c12"


def test_store_replaces_a_files_tables_on_change(tmp_path):
    f = tmp_path / "t.csv"
    db = tmp_path / "r.db"
    f.write_text("id,v\n1,a\n", encoding="utf-8")
    records.store_file(f, "h1", db)
    f.write_text("id,v\n1,a\n2,b\n", encoding="utf-8")
    records.store_file(f, "h2", db)
    assert [(e["table"], e["row_count"]) for e in records.catalog(db_path=db)] == [("t", 2)]
    assert records.stored_hashes(db) == {"t.csv": "h2"}


# ---------------------------------------------------------------- read-only, scoped SQL

def test_query_connection_reads_only_allowed_tables(tmp_path):
    db = tmp_path / "r.db"
    for name, body in (("sample_public_courses.csv", "code,n\nA,1\n"), ("sample_internal_grades.csv", "sid,g\nS1,O\n")):
        (tmp_path / name).write_text(body, encoding="utf-8")
        records.store_file(tmp_path / name, "h", db)
    conn = records.query_connection({"courses"}, db)
    assert conn.execute("SELECT COUNT(*) FROM courses").fetchone() == (1,)
    for sql in ("SELECT * FROM grades", "SELECT c.code FROM courses c JOIN grades g ON 1=1",
                "SELECT name FROM sqlite_master", "DELETE FROM courses"):
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(sql).fetchall()
    conn.close()


def test_public_sql_route_cannot_read_internal_tables(tmp_path, monkeypatch):
    from src import structured_query
    db = tmp_path / "r.db"
    for name, body in (("sample_public_courses.csv", "code,n\nA,1\n"), ("sample_internal_grades.csv", "sid,g\nS1,O\n")):
        (tmp_path / name).write_text(body, encoding="utf-8")
        records.store_file(tmp_path / name, "h", db)
    monkeypatch.setattr(records, "RECORDS_DB_PATH", db)
    seen_prompts = []

    def model(prompt, model_name, **kw):
        seen_prompts.append(prompt)
        return "SELECT g FROM grades"  # the model guesses an internal table
    monkeypatch.setattr(structured_query, "generate_ollama_answer", model)
    result = structured_query.execute_universal_structured_query(
        "How many grades are O?", tmp_path, ["sample_public_courses.csv"], "m")
    assert result == (None, None, None, [])
    assert "Table 'grades'" not in seen_prompts[0] and "Table 'courses'" in seen_prompts[0]


# ---------------------------------------------------------------- record cards

def test_record_card_names_table_key_and_fields():
    card = records.record_card("students", "STU001", {"student_id": "STU001", "name": "Aarav Patel",
                                                      "cgpa": "8.2", "placed_company": None})
    assert card == "students STU001: student id STU001; name Aarav Patel; cgpa 8.2"


def test_question_answer_tables_read_as_faq():
    card = records.record_card("logged_queries", "Q-1", {"query_id": "Q-1", "question": "Min attendance?",
                                                         "accepted_answer": "80%"})
    assert card == "Previously asked question (logged_queries Q-1): Min attendance?\nAccepted answer: 80%"


# ---------------------------------------------------------------- the ingest sync

class FakeIndex:
    """In-memory stand-in for the vector store functions sync_documents uses."""

    def __init__(self):
        self.chunks = {}

    def add_chunks(self, chunks, embeddings, file_hash):
        for c in chunks:
            self.chunks[c["id"]] = {**c["metadata"], "file_hash": file_hash, "text": c["text"]}
        return len(chunks)

    def delete_source_chunks(self, source):
        ids = [i for i, m in self.chunks.items() if m["source"] == source]
        vis = self.chunks[ids[0]]["visibility"] if ids else None
        for i in ids:
            del self.chunks[i]
        return vis

    def ingested_hashes(self, min_chunker_version=None):
        return {m["file_hash"] for m in self.chunks.values()
                if min_chunker_version is None or m["chunker_version"] >= min_chunker_version}

    def stats(self):
        vis = {}
        for m in self.chunks.values():
            vis[m["source"]] = m["visibility"]
        return {"total_chunks": len(self.chunks),
                "source_details": [{"name": s, "visibility": v} for s, v in vis.items()]}

    def by_source(self, source):
        return [m for m in self.chunks.values() if m["source"] == source]


@pytest.fixture
def index(monkeypatch, tmp_path):
    import src.embeddings
    import src.vectorstore
    fake = FakeIndex()
    for name in ("add_chunks", "delete_source_chunks", "ingested_hashes", "stats"):
        monkeypatch.setattr(src.vectorstore, name, getattr(fake, name))
    monkeypatch.setattr(src.embeddings, "embed_documents", lambda texts: [[0.0] * 4 for _ in texts])
    monkeypatch.setattr(records, "RECORDS_DB_PATH", tmp_path / "records.db")
    monkeypatch.setattr(ingest, "ticket_faq_chunks", lambda: ([], "no-tickets"))
    return fake


@pytest.fixture
def docs(tmp_path):
    d = tmp_path / "documents"
    d.mkdir()
    (d / "sample_public_courses.csv").write_text("Course_Code,Course_Name\nAMY101,Python\nAMY102,DSA\n", encoding="utf-8")
    (d / "sample_internal_grades.csv").write_text(
        "Student_ID,Course_Code,Grade\nSTU001,AMY101,O\nSTU001,AMY102,A\nSTU002,AMY101,B\n", encoding="utf-8")
    (d / "sample_public_faq.md").write_text("# FAQ\n\n## Dress code?\nFormal business attire.\n", encoding="utf-8")
    return d


def quiet(_msg):
    pass


def test_sync_indexes_record_cards_with_record_ids(index, docs):
    summary = ingest.sync_documents(docs, log=quiet)
    assert summary["indexed"] == 3 and summary["failed"] == 0
    cards = {m["record_id"]: m for m in index.by_source("sample_internal_grades.csv")}
    assert set(cards) == {"grades:*", "grades:STU001|AMY101", "grades:STU001|AMY102", "grades:STU002|AMY101"}
    assert all(m["visibility"] == "internal" for m in cards.values())
    assert {m["visibility"] for m in index.by_source("sample_public_courses.csv")} == {"public"}
    assert "courses AMY101: course code AMY101; course name Python" in \
        [m["text"] for m in index.by_source("sample_public_courses.csv")]
    assert {e["table"] for e in records.catalog()} == {"courses", "grades"}


def test_sync_rerun_is_a_no_op(index, docs, monkeypatch):
    ingest.sync_documents(docs, log=quiet)
    calls = []
    monkeypatch.setattr(ingest, "index_file", lambda *a, **k: calls.append(a) or 0)
    summary = ingest.sync_documents(docs, log=quiet)
    assert calls == [] and summary["indexed"] == 0 and summary["skipped"] == 3


def test_sync_reloads_tables_when_only_the_records_db_is_missing(index, docs, tmp_path):
    ingest.sync_documents(docs, log=quiet)
    records.drop_all()
    summary = ingest.sync_documents(docs, log=quiet)
    assert summary["indexed"] == 2  # the two tables; the markdown file is unchanged
    assert {e["table"] for e in records.catalog()} == {"courses", "grades"}


def test_sync_reindexes_changed_file_and_removes_deleted_one(index, docs):
    ingest.sync_documents(docs, log=quiet)
    (docs / "sample_public_courses.csv").write_text("Course_Code,Course_Name\nAMY101,Python\n", encoding="utf-8")
    (docs / "sample_internal_grades.csv").unlink()
    summary = ingest.sync_documents(docs, log=quiet)
    assert summary["indexed"] == 1 and summary["removed"] == 1
    assert index.by_source("sample_internal_grades.csv") == []
    assert {e["table"] for e in records.catalog()} == {"courses"}
    assert len([m for m in index.by_source("sample_public_courses.csv") if m.get("kind") == "record"]) == 1


def test_rebuild_keeps_visibility_an_officer_set(index, docs):
    ingest.sync_documents(docs, log=quiet)
    for m in index.chunks.values():
        if m["source"] == "sample_internal_grades.csv":
            m["visibility"] = "public"  # officer made it public in the UI
    ingest.sync_documents(docs, rebuild=True, log=quiet)
    assert {m["visibility"] for m in index.by_source("sample_internal_grades.csv")} == {"public"}
    assert len(index.chunks) == sum(len(index.by_source(s)) for s in
                                    ("sample_public_courses.csv", "sample_internal_grades.csv", "sample_public_faq.md"))


@pytest.mark.parametrize("name,good", [
    ("sample_public_courses.csv", "Course_Code,Course_Name\nAMY101,Python\n"),
    ("sample_public_notes.md", "# Notes\n\nMock interviews run every Saturday at 10:00.\n"),
])
def test_unreadable_new_version_leaves_old_one_indexed(index, tmp_path, name, good):
    first = tmp_path / "first" / name
    first.parent.mkdir()
    first.write_text(good, encoding="utf-8")
    assert ingest.index_file(first, "public") > 0
    before = dict(index.chunks)
    tables_before = records.catalog()

    broken = tmp_path / "upload" / name
    broken.parent.mkdir()
    broken.write_text("", encoding="utf-8")
    assert ingest.index_file(broken, "public", source=name) == 0
    assert index.chunks == before
    assert records.catalog() == tables_before


def test_ticket_faq_cannot_be_made_public():
    from app import app
    from src.auth import create_user, get_user_by_username
    if not get_user_by_username("po_vis_test"):
        create_user(username="po_vis_test", password="Password@123", role="placement", must_change_password=False)
    client = app.test_client()
    client.post("/login", data={"username": "po_vis_test", "password": "Password@123"})
    import src.vectorstore as vs
    calls = []
    original = vs.update_source_visibility
    try:
        import app as app_module
        app_module.update_source_visibility = lambda *a: calls.append(a)
        res = client.post("/api/update_doc_visibility",
                          data={"source_name": "support_tickets", "new_visibility": "public"})
    finally:
        app_module.update_source_visibility = original
    assert res.status_code == 302 and calls == []
