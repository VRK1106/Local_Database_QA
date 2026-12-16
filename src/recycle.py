"""Recycle bin: deleted documents and student records can be restored for 30 days.

A deleted document leaves the index and the records DB at once (so no query or search sees
it) and its file moves to documents/.trash/, which indexing never reads. Student records are
soft-deleted in auth.db (src/auth.py); records.query_connection() and hybrid_search() hide
them. purge_expired() removes what has been in the bin longer than RECYCLE_DAYS.
"""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

from src.auth import RECYCLE_DAYS, get_db_connection, purge_deleted_student_records
from src.config import DOCUMENTS_DIR

TRASH_DIR_NAME = ".trash"
_FMT = "%Y-%m-%d %H:%M:%S"


class RecycleError(RuntimeError):
    pass


def _now(now: dt.datetime | None) -> dt.datetime:
    return now or dt.datetime.utcnow()


def _ensure_table(conn) -> None:
    conn.cursor().execute("""
        CREATE TABLE IF NOT EXISTS deleted_documents (
            trash_file TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            visibility TEXT,
            deleted_at TEXT NOT NULL,
            deleted_by TEXT
        );
    """)
    conn.commit()


def trash_dir(documents_dir: Path | None = None) -> Path:
    return Path(documents_dir or DOCUMENTS_DIR) / TRASH_DIR_NAME


def delete_document(name: str, who: str, *, documents_dir: Path | None = None,
                    now: dt.datetime | None = None) -> bool:
    """Take a document out of the index and records DB and move its file to the bin."""
    from src import records
    from src.vectorstore import delete_source_chunks, invalidate_stats_cache
    documents_dir = Path(documents_dir or DOCUMENTS_DIR)
    if not name or Path(name).name != name or name.startswith("."):
        raise RecycleError("Not a document name.")
    path = documents_dir / name
    when = _now(now)
    visibility = delete_source_chunks(name)
    records.drop_source(name)
    invalidate_stats_cache()
    if not path.is_file():
        return visibility is not None  # index-only source (e.g. ticket FAQ): nothing to keep
    bin_dir = trash_dir(documents_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)
    trash_file = f"{when:%Y%m%d%H%M%S%f}__{name}"
    shutil.move(str(path), bin_dir / trash_file)
    conn = get_db_connection()
    try:
        _ensure_table(conn)
        conn.cursor().execute(
            "INSERT INTO deleted_documents (trash_file, name, visibility, deleted_at, deleted_by) VALUES (?, ?, ?, ?, ?)",
            (trash_file, name, visibility or "internal", when.strftime(_FMT), who))
        conn.commit()
    finally:
        conn.close()
    return True


def deleted_documents() -> list[dict]:
    conn = get_db_connection()
    try:
        _ensure_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT trash_file, name, visibility, deleted_at, deleted_by FROM deleted_documents "
                    "ORDER BY deleted_at DESC")
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def restore_document(trash_file: str, *, documents_dir: Path | None = None) -> str:
    """Move a document back from the bin and index it again. Returns its name."""
    from src.ingest import index_file
    from src.vectorstore import invalidate_stats_cache
    documents_dir = Path(documents_dir or DOCUMENTS_DIR)
    row = next((d for d in deleted_documents() if d["trash_file"] == trash_file), None)
    if not row:
        raise RecycleError("Not in the recycle bin.")
    source = trash_dir(documents_dir) / row["trash_file"]
    target = documents_dir / row["name"]
    if target.exists():
        raise RecycleError(f"A document named '{row['name']}' exists again; delete or rename it first.")
    if not source.is_file():
        raise RecycleError("The file is missing from the recycle bin.")
    shutil.move(str(source), target)
    try:
        index_file(target, row["visibility"] or "internal")
    except Exception:
        shutil.move(str(target), source)  # leave it in the bin rather than half-restored
        raise
    invalidate_stats_cache()
    conn = get_db_connection()
    try:
        conn.cursor().execute("DELETE FROM deleted_documents WHERE trash_file = ?", (trash_file,))
        conn.commit()
    finally:
        conn.close()
    return row["name"]


def purge_expired(now: dt.datetime | None = None, days: int = RECYCLE_DAYS,
                  documents_dir: Path | None = None) -> dict:
    """Permanently delete bin entries older than `days` (documents and student records)."""
    cutoff = (_now(now) - dt.timedelta(days=days)).strftime(_FMT)
    bin_dir = trash_dir(documents_dir)
    removed_docs = 0
    conn = get_db_connection()
    try:
        _ensure_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT trash_file FROM deleted_documents WHERE deleted_at < ?", (cutoff,))
        for (trash_file,) in [tuple(r) for r in cur.fetchall()]:
            (bin_dir / trash_file).unlink(missing_ok=True)
            cur.execute("DELETE FROM deleted_documents WHERE trash_file = ?", (trash_file,))
            removed_docs += 1
        conn.commit()
    finally:
        conn.close()
    return {"documents": removed_docs, "students": purge_deleted_student_records(now, days)}


def days_left(deleted_at: str, now: dt.datetime | None = None, days: int = RECYCLE_DAYS) -> int:
    try:
        when = dt.datetime.strptime(str(deleted_at)[:19], _FMT)
    except ValueError:
        return days
    return max(0, days - (_now(now) - when).days)
