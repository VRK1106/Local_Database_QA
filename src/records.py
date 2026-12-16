"""Structured records store: every CSV, TSV, Excel sheet and SQLite table in documents/
loaded into one local SQLite database, with a catalog the text-to-SQL prompt reads.

Each loaded table keeps its source file name, file hash, detected primary key, column
types, sample values and row count in the _catalog table. Visibility is not stored here:
it stays with the source document in the vector index, the one place officers change it.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import threading
from itertools import combinations
from pathlib import Path

import pandas as pd

from src.config import RECORDS_DB_PATH, RECORD_ID_ROW_FORMAT, RECORD_ID_TEXT_FORMAT, RECORD_KEY_SEPARATOR

TABULAR_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".db", ".sqlite", ".sqlite3"}
HEADER_SCAN_ROWS = 25
SAMPLE_VALUES = 3

_write_lock = threading.Lock()
_ID_NAME = re.compile(r"^(id|.+_id|id_.+|.+_code|code|.+_no|.+_number|usn|roll_?no)$")
_SOURCE_PREFIX = re.compile(r"^(sample_)?(public|internal)_")


# -------------------------------------------------------------------------
# Reading files into tables
# -------------------------------------------------------------------------

def is_tabular(filename: str) -> bool:
    return Path(filename).suffix.lower() in TABULAR_EXTENSIONS


def table_name_for(stem: str) -> str:
    """SQL-safe table name; the sample_public_ / internal_ visibility prefix is not part of it."""
    name = re.sub(r"[^a-z0-9_]", "_", str(stem).lower())
    name = re.sub(r"_+", "_", name).strip("_")
    name = _SOURCE_PREFIX.sub("", name) or name
    return name if name and not name[0].isdigit() else f"t_{name}"


def column_name_for(label, taken: set[str]) -> str:
    name = re.sub(r"[^a-z0-9_]", "_", str(label).strip().lower())
    name = re.sub(r"_+", "_", name).strip("_") or "column"
    if name[0].isdigit():
        name = f"col_{name}"
    base, i = name, 1
    while name in taken:
        name, i = f"{base}_{i}", i + 1
    taken.add(name)
    return name


def _is_number(value: str) -> bool:
    try:
        float(str(value).replace(",", ""))
        return True
    except ValueError:
        return False


def detect_header_row(rows: list[list]) -> int | None:
    """Index of the header row: the first row as wide as the table whose cells are mostly labels.

    Summary blocks above a table ("Total Students 30") are narrower than the table, and data
    rows are mostly numbers or repeat below; the header is the first full-width row of text.
    """
    widths = [sum(1 for c in r if str(c).strip()) for r in rows[:HEADER_SCAN_ROWS]]
    if not widths or max(widths) < 1:
        return None
    full = max(widths)
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        cells = [str(c).strip() for c in row if str(c).strip()]
        if len(cells) < max(1, full * 0.8):
            continue
        labels = sum(1 for c in cells if not _is_number(c))
        if labels / len(cells) >= 0.6 and len(set(cells)) == len(cells):
            return i
    return widths.index(full)


def frame_from_rows(rows: list[list]) -> pd.DataFrame:
    """Header-detected DataFrame of strings from raw rows (empty cells become None)."""
    rows = [["" if c is None or (isinstance(c, float) and pd.isna(c)) else str(c).strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    header_at = detect_header_row(rows)
    if header_at is None:
        return pd.DataFrame()
    header = rows[header_at]
    width = max(len(r) for r in rows[header_at:])
    keep = [i for i in range(width) if i < len(header) and header[i]]
    taken: set[str] = set()
    columns = [column_name_for(header[i], taken) for i in keep]
    body = []
    for r in rows[header_at + 1:]:
        r = r + [""] * (width - len(r))
        values = [r[i] or None for i in keep]
        if any(v is not None for v in values):
            body.append(values)
    return pd.DataFrame(body, columns=columns, dtype=object)


def _read_delimited(data: bytes, delimiter: str) -> list[list]:
    text = data.decode("utf-8-sig", errors="replace")
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def read_tables(path: Path) -> list[tuple[str, pd.DataFrame, list[str]]]:
    """[(table name, string DataFrame, declared primary key columns)] for one tabular file."""
    path = Path(path)
    ext = path.suffix.lower()
    base = table_name_for(path.stem)
    if ext in (".csv", ".tsv"):
        frame = frame_from_rows(_read_delimited(path.read_bytes(), "\t" if ext == ".tsv" else ","))
        return [(base, frame, [])] if not frame.empty else []
    if ext in (".xlsx", ".xls", ".xlsm"):
        sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
        out = []
        for sheet, raw in sheets.items():
            frame = frame_from_rows(raw.values.tolist())
            if not frame.empty:
                out.append((base if len(sheets) == 1 else table_name_for(f"{path.stem}_{sheet}"), frame, []))
        return out
    if ext in (".db", ".sqlite", ".sqlite3"):
        out = []
        src = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            names = [r[0] for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
            for name in names:
                info = src.execute(f'PRAGMA table_info("{name}")').fetchall()
                cur = src.execute(f'SELECT * FROM "{name}"')
                taken: set[str] = set()
                columns = [column_name_for(d[0], taken) for d in cur.description]
                frame = pd.DataFrame([[None if v is None else str(v) for v in row] for row in cur.fetchall()],
                                     columns=columns, dtype=object)
                declared = [columns[i] for i, col in sorted(enumerate(info), key=lambda t: t[1][5]) if col[5] > 0]
                out.append((table_name_for(name) if len(names) > 1 else base, frame, declared))
        finally:
            src.close()
        return out
    return []


# -------------------------------------------------------------------------
# Keys and types
# -------------------------------------------------------------------------

def _unique(frame: pd.DataFrame, cols: list[str]) -> bool:
    sub = frame[cols]
    return len(frame) > 0 and not sub.isna().any().any() and not sub.duplicated().any()


def detect_primary_key(frame: pd.DataFrame) -> list[str]:
    """Columns that identify a row: an id-like column, an id-like pair, an id plus one column,
    else the first unique column. Empty means rows are keyed by their position."""
    columns = list(frame.columns)
    id_like = [c for c in columns if _ID_NAME.match(c)]
    for c in id_like:
        if _unique(frame, [c]):
            return [c]
    for pair in combinations(id_like, 2):
        if _unique(frame, list(pair)):
            return list(pair)
    for c in id_like:
        for other in columns:
            if other != c and _unique(frame, [c, other]):
                return [c, other]
    for c in columns[:3]:
        if _unique(frame, [c]) and not frame[c].map(_is_number).all():
            return [c]
    return []


def _typed(frame: pd.DataFrame, keep_text: list[str]) -> tuple[pd.DataFrame, dict[str, str]]:
    """Cast numeric columns (key columns stay text, so 'STU001' or '007' keep their form)."""
    frame = frame.copy()
    types = {}
    for col in frame.columns:
        values = frame[col].dropna()
        if col not in keep_text and len(values) and values.map(lambda v: _is_number(v) and "," not in str(v)).all():
            numbers = pd.to_numeric(frame[col])
            if (numbers.dropna() % 1 == 0).all():
                frame[col] = numbers.astype("Int64")
                types[col] = "INTEGER"
            else:
                frame[col] = numbers
                types[col] = "REAL"
        else:
            types[col] = "TEXT"
    return frame, types


def make_record_id(*, table: str | None = None, key=None, file: str | None = None,
                   page=None, chunk=None) -> str:
    """Build a citation id: a database row from table+key, or a document chunk from file+page+chunk."""
    if table is not None:
        return RECORD_ID_ROW_FORMAT.format(table=table, key=key)
    return RECORD_ID_TEXT_FORMAT.format(file=file, page=page or 1, chunk=chunk or 0)


def row_key(row: dict, pk: list[str], position: int) -> str:
    if not pk:
        return str(position + 1)
    return RECORD_KEY_SEPARATOR.join(str(row[c]) for c in pk)


# -------------------------------------------------------------------------
# The records database
# -------------------------------------------------------------------------

def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path or RECORDS_DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.execute("""CREATE TABLE IF NOT EXISTS _catalog (
        table_name TEXT PRIMARY KEY, source TEXT NOT NULL, file_hash TEXT NOT NULL,
        primary_key TEXT NOT NULL, columns TEXT NOT NULL, row_count INTEGER NOT NULL)""")
    return conn


def store_file(path: Path, file_hash: str, db_path: Path | str | None = None) -> list[dict]:
    """Load one file's tables (replacing any earlier version of that file). Returns their catalog entries."""
    return store_tables(Path(path).name, file_hash, read_tables(path), db_path)


def store_tables(source: str, file_hash: str, tables: list[tuple[str, pd.DataFrame, list[str]]],
                 db_path: Path | str | None = None) -> list[dict]:
    """Replace the tables of one source file with tables (as read_tables returns them)."""
    entries = []
    with _write_lock:
        conn = connect(db_path)
        try:
            _drop_source(conn, source)
            for name, frame, declared in tables:
                pk = declared or detect_primary_key(frame)
                typed, types = _typed(frame, keep_text=pk)
                name = _free_name(conn, name)
                typed.to_sql(name, conn, index=False, dtype=types)
                columns = [{"name": c, "type": types[c],
                            "samples": [str(v) for v in typed[c].dropna().unique()[:SAMPLE_VALUES]]}
                           for c in typed.columns]
                conn.execute("INSERT INTO _catalog VALUES (?, ?, ?, ?, ?, ?)",
                             (name, source, file_hash, json.dumps(pk), json.dumps(columns), len(typed)))
                entries.append({"table": name, "source": source, "primary_key": pk,
                                "columns": columns, "row_count": len(typed), "frame": frame})
            conn.commit()
        finally:
            conn.close()
    return entries


def _free_name(conn: sqlite3.Connection, name: str) -> str:
    taken = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    candidate, i = name, 2
    while candidate in taken:
        candidate, i = f"{name}_{i}", i + 1
    return candidate


def _drop_source(conn: sqlite3.Connection, source: str) -> None:
    for (name,) in conn.execute("SELECT table_name FROM _catalog WHERE source = ?", (source,)).fetchall():
        conn.execute(f'DROP TABLE IF EXISTS "{name}"')
    conn.execute("DELETE FROM _catalog WHERE source = ?", (source,))


def drop_source(source: str, db_path: Path | str | None = None) -> None:
    with _write_lock:
        conn = connect(db_path)
        try:
            _drop_source(conn, source)
            conn.commit()
        finally:
            conn.close()


def drop_all(db_path: Path | str | None = None) -> None:
    with _write_lock:
        conn = connect(db_path)
        try:
            for (source,) in conn.execute("SELECT DISTINCT source FROM _catalog").fetchall():
                _drop_source(conn, source)
            conn.commit()
        finally:
            conn.close()


def stored_hashes(db_path: Path | str | None = None) -> dict[str, str]:
    """{source file: file hash} for every file loaded into the records DB."""
    conn = connect(db_path)
    try:
        return dict(conn.execute("SELECT source, file_hash FROM _catalog").fetchall())
    finally:
        conn.close()


def catalog(sources: set[str] | list[str] | None = None, db_path: Path | str | None = None) -> list[dict]:
    """Catalog entries, optionally only for tables loaded from the given source files."""
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT table_name, source, primary_key, columns, row_count FROM _catalog "
                            "ORDER BY table_name").fetchall()
    finally:
        conn.close()
    wanted = set(sources) if sources is not None else None
    return [{"table": t, "source": s, "primary_key": json.loads(pk), "columns": json.loads(cols), "row_count": n}
            for t, s, pk, cols, n in rows if wanted is None or s in wanted]


def schema_prompt(entries: list[dict]) -> str:
    """The catalog as the text-to-SQL prompt shows it: table, key, typed columns with samples, rows."""
    blocks = []
    for e in entries:
        cols = "\n".join(
            f"  - {c['name']} {c['type']}" + (f" (e.g. {', '.join(repr(s) for s in c['samples'])})" if c['samples'] else "")
            for c in e["columns"])
        key = ", ".join(e["primary_key"]) or "none (rows numbered)"
        blocks.append(f"Table '{e['table']}' (source file {e['source']}, {e['row_count']} rows, primary key: {key})\n"
                      f"Columns:\n{cols}")
    return "\n\n".join(blocks)


STUDENT_ID_COLUMNS = ("student_id", "usn", "roll_number", "roll_no", "reg_no")


def _hide_deleted_students(conn: sqlite3.Connection, tables: set[str], path: Path) -> None:
    """Shadow each table that has a student id column with a TEMP VIEW of the same name that
    leaves out students in the recycle bin, so every query on this connection skips them."""
    try:
        from src.auth import deleted_student_ids
        hidden = sorted(deleted_student_ids())
    except Exception:
        hidden = []
    if not hidden:
        return
    for entry in catalog(db_path=path):
        if entry["table"] not in tables:
            continue
        cols = [c["name"] for c in entry["columns"]]
        id_col = next((c for c in STUDENT_ID_COLUMNS if c in cols), None)
        if id_col:
            # Parameters are not allowed in a view body: the IDs are quoted as SQL literals.
            literals = ", ".join("'" + h.replace("'", "''") + "'" for h in hidden)
            conn.execute(f'CREATE TEMP VIEW "{entry["table"]}" AS SELECT * FROM main."{entry["table"]}" '
                         f'WHERE UPPER(TRIM(CAST("{id_col}" AS TEXT))) NOT IN ({literals})')


def query_connection(allowed_tables: set[str], db_path: Path | str | None = None) -> sqlite3.Connection:
    """Read-only connection that can read only allowed_tables, whatever SQL it is given."""
    path = Path(db_path or RECORDS_DB_PATH)
    connect(path).close()  # make sure the file and _catalog exist
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    allowed = set(allowed_tables)
    _hide_deleted_students(conn, allowed, path)

    def authorizer(action, arg1, arg2, db_name, trigger):
        if action == sqlite3.SQLITE_READ and arg1 not in allowed:
            return sqlite3.SQLITE_DENY
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorizer)
    return conn


def contains_text(tables: list[str] | set[str], needle: str, db_path: Path | str | None = None) -> bool:
    """True when any cell of the given tables contains needle (as text)."""
    conn = query_connection(set(tables), db_path)
    try:
        for table in tables:
            cols = [d[0] for d in conn.execute(f'SELECT * FROM "{table}" LIMIT 0').description]
            if not cols:
                continue
            where = " OR ".join(f'CAST("{c}" AS TEXT) LIKE ?' for c in cols)
            if conn.execute(f'SELECT 1 FROM "{table}" WHERE {where} LIMIT 1', [f"%{needle}%"] * len(cols)).fetchone():
                return True
        return False
    finally:
        conn.close()


# -------------------------------------------------------------------------
# Record cards
# -------------------------------------------------------------------------

_QUESTION_COL = re.compile(r"(^|_)(question|query)(_text)?$")
_ANSWER_COL = re.compile(r"(^|_)(answer|response|reply|accepted_answer)(_text)?$")


_NAME_COL = ("name", "student_name", "full_name", "company", "company_name", "course_name", "module_name", "title")


def name_lookup(db_path: Path | str | None = None) -> dict[str, str]:
    """{key value: display name} from every table keyed by one column that also has a name column,
    e.g. STU003 -> Rohan Gupta, AMY102 -> Data Structures and Algorithms."""
    names: dict[str, str] = {}
    conn = connect(db_path)
    try:
        for e in catalog(db_path=db_path):
            cols = [c["name"] for c in e["columns"]]
            name_col = next((c for c in _NAME_COL if c in cols), None)
            if len(e["primary_key"]) != 1 or not name_col or name_col == e["primary_key"][0]:
                continue
            pk = e["primary_key"][0]
            for key, name in conn.execute(f'SELECT "{pk}", "{name_col}" FROM "{e["table"]}"'):
                if key is not None and name:
                    names.setdefault(str(key), str(name))
    finally:
        conn.close()
    return names


def record_card(table: str, key: str, row: dict, names: dict[str, str] | None = None) -> str:
    """One row as a short sentence that names its table and key, e.g.
    'grades STU003|AMY102: student id STU003 (Rohan Gupta); course code AMY102 (Data Structures and
    Algorithms); grade B+'. IDs that key another table get that row's name in brackets, so the card
    reads on its own (for search and for the fact check). Question/answer tables read as an FAQ."""
    q = next((c for c in row if _QUESTION_COL.search(c)), None)
    a = next((c for c in row if _ANSWER_COL.search(c)), None)
    if q and a and row.get(q) and row.get(a):
        return f"Previously asked question ({table} {key}): {row[q]}\nAccepted answer: {row[a]}"
    names = names or {}
    own_names = {str(v) for c, v in row.items() if c in _NAME_COL and v}
    parts = []
    for c, v in row.items():
        if v in (None, ""):
            continue
        label = names.get(str(v)) if _ID_NAME.match(c) else None
        parts.append(f"{c.replace('_', ' ')} {v}" + (f" ({label})" if label and label not in own_names else ""))
    return f"{table} {key}: {'; '.join(parts)}"
