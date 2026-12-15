"""Document parser, chunker and the one ingest entry point for documents/.

Prose files (PDF, DOCX, TXT, MD, JSON, SQL dumps) become text chunks. Tables (CSV, TSV,
Excel sheets, SQLite) are loaded into the records DB (src/records.py) and indexed as one
"record card" per row, cited as <table>:<primary key>. Answered support tickets are indexed
as a staff-only FAQ.

    python -m src.ingest            # index new or changed files; a re-run with no changes does nothing
    python -m src.ingest --rebuild  # rebuild the vector index and records DB from documents/
"""

from __future__ import annotations
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from io import BytesIO
from pathlib import Path


from src.memory_utils import trim_memory


def file_hash(data_or_stream: bytes | BytesIO | Path | str) -> str:
    """Compute SHA-256 hash in 64KB chunks to maintain O(1) memory footprint."""
    hasher = hashlib.sha256()
    if isinstance(data_or_stream, (str, Path)):
        with open(data_or_stream, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                hasher.update(chunk)
    elif isinstance(data_or_stream, (bytes, bytearray)):
        hasher.update(data_or_stream)
    elif hasattr(data_or_stream, "read"):
        pos = data_or_stream.tell() if hasattr(data_or_stream, "tell") else 0
        for chunk in iter(lambda: data_or_stream.read(65536), b""):
            hasher.update(chunk)
        if hasattr(data_or_stream, "seek"):
            data_or_stream.seek(pos)
    else:
        hasher.update(bytes(data_or_stream))
    return hasher.hexdigest()


def extract_text_from_pdf(stream: BytesIO) -> list[dict]:
    """Extract pages from PDF stream preserving tabular layout (Grades, Marks, Tables)."""
    pages = []
    try:
        import pypdf
        reader = pypdf.PdfReader(stream)
        for idx, page in enumerate(reader.pages, start=1):
            try:
                # Layout mode keeps table columns aligned (grades, marks, CTC tables)
                text = page.extract_text(extraction_mode="layout") or ""
            except Exception:
                text = page.extract_text() or ""
            text = text.strip()
            if text:
                pages.append({"page": idx, "text": text})
    except Exception as e:
        print(f"Error reading PDF: {e}")
    return pages


def extract_text_from_docx(stream: BytesIO) -> list[dict]:
    """Extract paragraphs and tables from DOCX stream."""
    try:
        import docx
        doc = docx.Document(stream)
        text_blocks = []
        for p in doc.paragraphs:
            if p.text.strip():
                text_blocks.append(p.text.strip())
        
        # Extract tables as well
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join([cell.text.strip() for cell in row.cells if cell.text.strip()])
                if row_text:
                    text_blocks.append(row_text)

        full_text = "\n\n".join(text_blocks)
        if full_text:
            return [{"page": 1, "text": full_text}]
    except Exception as e:
        print(f"Error reading DOCX: {e}")
    return []


def extract_text_from_sqlite(stream: BytesIO, filename: str) -> list[dict]:
    """Extract schema and data rows from a SQLite relational database file (.db, .sqlite)."""
    pages = []
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp.write(stream.getvalue())
            tmp_path = tmp.name

        conn = sqlite3.connect(tmp_path)
        cursor = conn.cursor()

        # Get all table names
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
        tables = [row[0] for row in cursor.fetchall()]

        for idx, table_name in enumerate(tables, start=1):
            cursor.execute(f"PRAGMA table_info('{table_name}');")
            columns = [col[1] for col in cursor.fetchall()]
            
            cursor.execute(f"SELECT * FROM '{table_name}';")
            rows = cursor.fetchall()

            table_lines = [
                f"[SQL Database: {filename} | Table: {table_name}]",
                f"Columns: {', '.join(columns)}",
                f"Total Rows: {len(rows)}",
                "--- DATA ROWS ---"
            ]

            for row_idx, row in enumerate(rows, start=1):
                row_pairs = [f"{col}: {val}" for col, val in zip(columns, row) if val is not None]
                table_lines.append(f"Row {row_idx} -> " + " | ".join(row_pairs))

            table_text = "\n".join(table_lines)
            pages.append({"page": idx, "text": table_text})

        conn.close()
    except Exception as e:
        print(f"Error reading SQLite database '{filename}': {e}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass

    return pages


def extract_text_from_sql_dump(stream: BytesIO, filename: str) -> list[dict]:
    """Extract tables, schema DDL, and INSERT records from a raw .sql dump script."""
    try:
        raw_sql = stream.read().decode("utf-8", errors="ignore").strip()
        lines = [line.strip() for line in raw_sql.splitlines() if line.strip() and not line.startswith("--")]
        clean_text = "\n".join(lines)
        if clean_text:
            header = f"[SQL Database Script: {filename}]\n"
            return [{"page": 1, "text": header + clean_text}]
    except Exception as e:
        print(f"Error reading SQL dump '{filename}': {e}")
    return []


def extract_text_from_nosql_json(stream: BytesIO, filename: str) -> list[dict]:
    """Extract document collections and key-value records from NoSQL JSON / JSONL files."""
    pages = []
    try:
        raw_content = stream.read().decode("utf-8", errors="ignore").strip()
        data = None

        # Try standard JSON first
        try:
            data = json.loads(raw_content)
        except Exception:
            # Fallback to JSONL (line-delimited JSON)
            data = []
            for line in raw_content.splitlines():
                line = line.strip()
                if line:
                    try:
                        data.append(json.loads(line))
                    except Exception:
                        pass

        if isinstance(data, list):
            doc_lines = [f"[NoSQL Collection: {filename} | Total Documents: {len(data)}]"]
            for idx, doc in enumerate(data, start=1):
                if isinstance(doc, dict):
                    fields = [f"{k}: {v}" for k, v in doc.items()]
                    doc_lines.append(f"Document #{idx} -> " + " | ".join(fields))
                else:
                    doc_lines.append(f"Document #{idx} -> {doc}")
            pages.append({"page": 1, "text": "\n".join(doc_lines)})

        elif isinstance(data, dict):
            doc_lines = [f"[NoSQL Document Store: {filename}]"]
            for key, val in data.items():
                if isinstance(val, list):
                    doc_lines.append(f"Collection '{key}' ({len(val)} items):")
                    for item_idx, item in enumerate(val, start=1):
                        if isinstance(item, dict):
                            fields = [f"{k}: {v}" for k, v in item.items()]
                            doc_lines.append(f"  Item #{item_idx} -> " + " | ".join(fields))
                        else:
                            doc_lines.append(f"  Item #{item_idx} -> {item}")
                else:
                    doc_lines.append(f"{key}: {val}")
            pages.append({"page": 1, "text": "\n".join(doc_lines)})

        else:
            pages.append({"page": 1, "text": f"[NoSQL Data: {filename}]\n{raw_content}"})

    except Exception as e:
        print(f"Error reading NoSQL file '{filename}': {e}")
    return pages


def extract_text_from_excel(stream: BytesIO, filename: str) -> list[dict]:
    """Universal, domain-agnostic Key-Value parser for ANY Excel spreadsheet with semantic synthetic sentences."""
    pages = []
    # Primary: pandas/openpyxl Key-Value extraction with Categorical Overview Header
    try:
        import pandas as pd
        excel_file = pd.ExcelFile(stream)
        for idx, sheet_name in enumerate(excel_file.sheet_names, start=1):
            raw = pd.read_excel(excel_file, sheet_name=sheet_name, header=None).dropna(how='all')
            if raw.empty:
                continue

            # Detect the real header row (the densest row) instead of assuming row 1: sheets often
            # start with a title or summary block, which otherwise yields "Unnamed: N" columns.
            header_label = raw.notna().sum(axis=1).idxmax()
            header_pos = raw.index.get_loc(header_label)
            preamble_lines = []
            for _, pre_row in raw.iloc[:header_pos].iterrows():
                cells = [str(v).strip() for v in pre_row if pd.notna(v) and str(v).strip()]
                if cells:
                    preamble_lines.append(" | ".join(cells))

            headers = []
            for col_i, h in enumerate(raw.loc[header_label]):
                name = str(h).strip() if pd.notna(h) and str(h).strip() else f"Column {col_i + 1}"
                while name in headers:
                    name += "_"
                headers.append(name)
            df_sheet = raw.iloc[header_pos + 1:].copy()
            df_sheet.columns = headers
            df_sheet = df_sheet.dropna(how='all', axis=1).dropna(how='all')
            headers = list(df_sheet.columns)
            if df_sheet.empty:
                continue
            total_rows = len(df_sheet)
            col_value_counts = {h: {} for h in headers}

            # Gather categorical distribution statistics across all rows
            for _, row in df_sheet.iterrows():
                for h in headers:
                    val = str(row[h]).strip() if pd.notna(row[h]) else ""
                    if val != "" and len(val) <= 50:
                        col_value_counts[h][val] = col_value_counts[h].get(val, 0) + 1

            # Build Categorical Column Distribution Summary
            summary_lines = []
            if preamble_lines:
                summary_lines.append("=== Sheet Notes ===")
                summary_lines.extend(preamble_lines)
            cat_summaries = []
            for h in headers:
                counts = col_value_counts[h]
                if len(counts) <= 30 and len(counts) < total_rows * 0.5 and any(c >= 2 for c in counts.values()):
                    top_vals = [f"'{val}' ({cnt})" for val, cnt in sorted(counts.items(), key=lambda x: x[1], reverse=True)]
                    cat_summaries.append(f"- Column [{h}]: {', '.join(top_vals)}")

            if cat_summaries:
                summary_lines.append("=== Sheet Overview & Categorical Distributions ===")
                summary_lines.extend(cat_summaries)
                
            summary_lines.append("\n=== Detailed Records ===")

            # Build semantic key-value strings for each row
            for row_idx, row in df_sheet.iterrows():
                kv_pairs = []
                synthetic_parts = []
                for h in headers:
                    val = str(row[h]).strip() if pd.notna(row[h]) else ""
                    if val:
                        kv_pairs.append(f"{h}: {val}")
                        synthetic_parts.append(f"{h} is {val}")
                
                if kv_pairs:
                    synthetic_sentence = f"This record indicates that " + ", and ".join(synthetic_parts) + "."
                    row_text = f"Row {row_idx + 1} -> " + " | ".join(kv_pairs) + f"\nContext: {synthetic_sentence}"
                    summary_lines.append(row_text)

            sheet_header = f"[Excel Dataset: {filename} | Sheet: {sheet_name} | Total Columns: {len(headers)} | Total Rows: {total_rows}]\n"
            full_sheet_text = sheet_header + "\n".join(summary_lines)
            pages.append({"page": idx, "text": full_sheet_text})

        if pages:
            return pages
    except Exception as e:
        err_msg = f"Key-Value preprocessed Excel extraction for '{filename}' failed: {e}"
        print(err_msg)

    # Fallback: openpyxl raw string extraction
    try:
        import openpyxl
        stream.seek(0)
        wb = openpyxl.load_workbook(stream, data_only=True)
        for idx, sheet_name in enumerate(wb.sheetnames, start=1):
            sheet = wb[sheet_name]
            rows_text = []
            for row in sheet.iter_rows(values_only=True):
                cell_vals = [str(val).strip() for val in row if val is not None and str(val).strip() != ""]
                if cell_vals:
                    rows_text.append(",".join(cell_vals))
            if rows_text:
                pages.append({"page": idx, "text": f"[Excel Workbook: {filename} | Sheet: {sheet_name}]\n" + "\n".join(rows_text)})
        if pages:
            return pages
    except Exception as e:
        print(f"openpyxl fallback for '{filename}' failed: {e}")
        # If both fail, raise the error so the UI can display it
        raise ValueError(f"Failed to parse Excel file '{filename}'. Ensure it is a valid .xlsx file and not corrupt. Details: {e}")

    if not pages:
        raise ValueError(f"Excel file '{filename}' contains no extractable data or is empty.")
    return pages


def extract_text_from_txt(stream: BytesIO) -> list[dict]:
    """Extract text from plain text or markdown stream with binary guard."""
    try:
        raw_bytes = stream.read()
        # Binary guard: if content contains null bytes or zip headers, do not parse as text
        if b"\x00" in raw_bytes[:1024] or raw_bytes.startswith(b"PK\x03\x04"):
            print("Binary file detected in text parser. Skipping binary content.")
            return []
        
        text = raw_bytes.decode("utf-8", errors="ignore").strip()
        if text:
            return [{"page": 1, "text": text}]
    except Exception as e:
        print(f"Error reading text file: {e}")
    return []


def extract_pages(stream: BytesIO, filename: str) -> list[dict]:
    """Extract pages/text blocks based on file extension, including Excel, SQL, and NoSQL databases."""
    ext = Path(filename).suffix.lower()
    try:
        if ext == ".pdf":
            return extract_text_from_pdf(stream)
        elif ext in [".docx", ".doc"]:
            return extract_text_from_docx(stream)
        elif ext in [".xlsx", ".xls", ".xlsm"]:
            return extract_text_from_excel(stream, filename)
        elif ext in [".db", ".sqlite", ".sqlite3"]:
            return extract_text_from_sqlite(stream, filename)
        elif ext == ".sql":
            return extract_text_from_sql_dump(stream, filename)
        elif ext in [".json", ".jsonl"]:
            return extract_text_from_nosql_json(stream, filename)
        else:
            return extract_text_from_txt(stream)
    finally:
        trim_memory()


# Bumped whenever chunking changes; startup sync re-indexes documents whose chunks carry an older version.
CHUNKER_VERSION = 6  # v3: titled prose; v4: tables as record cards; v5: cards name linked rows; v6: faq kind

_TITLE_KEYS = re.compile(r"^\s*(subject|title|memorandum|re)\s*:\s*(.+)$", re.IGNORECASE)


def document_title(pages: list[dict]) -> str:
    """Best short title for a prose document: a SUBJECT/TITLE line, a markdown H1, or the first real line."""
    lines = [ln.strip() for pg in pages for ln in pg.get("text", "").splitlines() if ln.strip()]
    for ln in lines[:40]:
        m = _TITLE_KEYS.match(ln)
        if m:
            return m.group(2).strip()[:120]
    for ln in lines[:40]:
        if ln.startswith("# "):
            return ln[2:].strip()[:120]
    for ln in lines[:40]:
        if len(ln.split()) >= 3 and not set(ln) <= set("=-_*# "):
            return ln[:120]
    return ""


def chunk_pages(pages: list[dict], source_name: str, chunk_size: int = 200, chunk_overlap: int = 30, visibility: str = "internal") -> list[dict]:
    """Split extracted pages into overlapping text chunks with rich metadata, visibility tagging, and header prefix preservation.

    chunk_size is in words and must stay well under the embedding model's 512-token window
    (~380 words for bge-small); text beyond it is silently truncated and never embedded. Small
    chunks also keep top-k RAG prompts inside the LLM's context window.
    """
    chunks = []
    chunk_counter = 0
    clean_visibility = "public" if str(visibility).lower() == "public" else "internal"

    def make_chunk(text, page_num, word_count):
        nonlocal chunk_counter
        chunks.append({
            "id": f"{source_name}_p{page_num}_c{chunk_counter}",
            "text": text,
            "metadata": {
                "source": source_name,
                "page": page_num,
                "chunk_index": chunk_counter,
                "word_count": word_count,
                "visibility": clean_visibility,
                "chunker_version": CHUNKER_VERSION
            }
        })
        chunk_counter += 1

    # Prose chunks repeat the document title so a chunk read on its own still says what it is
    # about (e.g. a deadline chunk still names the company). Helps retrieval and the trust layer.
    is_prose = Path(source_name).suffix.lower() in (".txt", ".md", ".pdf", ".docx")
    title = document_title(pages) if is_prose else ""
    title_line = f"[{title}]\n" if title else ""

    for page_info in pages:
        page_num = page_info["page"]
        text = page_info["text"]

        # Check if text has a structured Overview/Header prefix (for Excel, SQL, NoSQL)
        header_prefix = ""
        body_text = text

        if "=== Detailed Records ===" in text:
            parts = text.split("=== Detailed Records ===")
            overview = parts[0].strip()
            # The sheet overview becomes its own chunk; only its title line is repeated on record
            # chunks, so the overview no longer crowds rows out of every chunk.
            make_chunk(overview, page_num, len(overview.split()))
            header_prefix = overview.split("\n", 1)[0].strip() + "\n=== Detailed Records ===\n"
            body_text = parts[1].strip()
        elif "\nRow #" in text:
            lines = text.split("\nRow #")[0]
            header_prefix = lines.strip() + "\n"
            body_text = text[len(lines):].strip()
        elif "\nDocument #" in text:
            lines = text.split("\nDocument #")[0]
            header_prefix = lines.strip() + "\n"
            body_text = text[len(lines):].strip()

        if not header_prefix:
            header_prefix = title_line

        # Split by lines to preserve row integrity; break up any single line longer than a chunk
        prefix_words = len(header_prefix.split()) if header_prefix else 0
        effective_chunk_size = max(50, chunk_size - prefix_words)
        lines = []
        for raw_line in body_text.split('\n'):
            words = raw_line.split()
            if len(words) <= effective_chunk_size:
                lines.append(raw_line)
            else:
                lines.extend(" ".join(words[i:i + effective_chunk_size]) for i in range(0, len(words), effective_chunk_size))

        current_chunk_lines = []
        current_word_count = 0

        for line in lines:
            line = line.strip()
            if not line:
                continue
            
            line_words = len(line.split())
            if current_word_count + line_words > effective_chunk_size and current_chunk_lines:
                chunk_text = (header_prefix + "\n".join(current_chunk_lines)).strip()
                make_chunk(chunk_text, page_num, current_word_count + prefix_words)
                
                # Keep overlap lines
                overlap_words = 0
                overlap_lines = []
                for prev_line in reversed(current_chunk_lines):
                    prev_words = len(prev_line.split())
                    if overlap_words + prev_words > chunk_overlap:
                        break
                    overlap_words += prev_words
                    overlap_lines.insert(0, prev_line)
                
                current_chunk_lines = overlap_lines
                current_word_count = overlap_words

            current_chunk_lines.append(line)
            current_word_count += line_words

        if current_chunk_lines:
            chunk_text = (header_prefix + "\n".join(current_chunk_lines)).strip()
            make_chunk(chunk_text, page_num, current_word_count + prefix_words)

    return chunks


# -------------------------------------------------------------------------
# Ingest: documents/ -> vector index + records DB
# -------------------------------------------------------------------------

TICKETS_SOURCE = "support_tickets"   # virtual source: rows of the auth DB, not a file
VIRTUAL_SOURCES = {TICKETS_SOURCE}
EMBED_BATCH = 128


def default_visibility(filename: str) -> str:
    """New files are internal (fail closed); only names marked public/circular/notice start public."""
    name = filename.lower()
    return "public" if any(w in name for w in ("public", "circular", "notice")) else "internal"


def _chunk(chunk_id: str, text: str, source: str, chunk_index: int, visibility: str, **extra) -> dict:
    meta = {"source": source, "page": 1, "chunk_index": chunk_index, "word_count": len(text.split()),
            "visibility": visibility, "chunker_version": CHUNKER_VERSION}
    meta.update({k: v for k, v in extra.items() if v is not None})
    return {"id": chunk_id, "text": text, "metadata": meta}


def record_chunks(entries: list[dict], source: str, visibility: str) -> list[dict]:
    """One overview chunk per table plus one record card per row, each with its record_id."""
    from src import records
    from src.records import make_record_id
    chunks = []
    names = records.name_lookup()
    for e in entries:
        table, pk, frame = e["table"], e["primary_key"], e["frame"]
        overview = (f"Table {table} from {source}: {e['row_count']} rows. "
                    f"Columns: {', '.join(c['name'] for c in e['columns'])}. "
                    f"Primary key: {', '.join(pk) or 'row number'}.")
        chunks.append(_chunk(f"{source}::{table}::overview", overview, source, len(chunks), visibility,
                             record_id=make_record_id(table=table, key="*"), kind="table"))
        for position, row in enumerate(frame.to_dict(orient="records")):
            key = records.row_key(row, pk, position)
            card = records.record_card(table, key, row, names)
            chunks.append(_chunk(f"{source}::{table}::{key}", card, source, len(chunks), visibility,
                                 record_id=make_record_id(table=table, key=key),
                                 kind="faq" if card.startswith("Previously asked") else "record", table=table))
    return chunks


def _embed_and_store(chunks: list[dict], digest: str) -> int:
    from src.embeddings import embed_documents
    from src.vectorstore import add_chunks
    stored = 0
    for i in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[i:i + EMBED_BATCH]
        stored += add_chunks(batch, embed_documents([c["text"] for c in batch]), digest)
    return stored


def index_file(path: Path, visibility: str, digest: str | None = None, source: str | None = None) -> int:
    """(Re)index one file; returns the number of chunks stored.

    The file is parsed before anything is replaced: a file that yields no text or tables
    returns 0 and leaves the earlier version's chunks and tables in place. source is the
    name to index under (defaults to the file name), so an upload can be checked from a
    temporary copy before it overwrites the file in documents/.
    """
    from src import records
    from src.vectorstore import delete_source_chunks
    path = Path(path)
    source = source or path.name
    digest = digest or file_hash(path)
    visibility = "public" if visibility == "public" else "internal"
    if records.is_tabular(source):
        tables = [t for t in records.read_tables(path) if not t[1].empty]
        if not tables:
            return 0
        chunks = record_chunks(records.store_tables(source, digest, tables), source, visibility)
    else:
        pages = extract_pages(BytesIO(path.read_bytes()), source)
        chunks = chunk_pages(pages, source, visibility=visibility) if pages else []
        if not chunks:
            return 0
        records.drop_source(source)
    delete_source_chunks(source)
    return _embed_and_store(chunks, digest)


def ticket_faq_chunks() -> tuple[list[dict], str]:
    """Answered tickets as 'previously asked' Q + accepted answer, staff-only (tickets name students)."""
    from src.auth import get_db_connection
    from src.records import make_record_id
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT t.ticket_number, t.title, t.description, t.resolution_notes,
                   (SELECT m.message FROM ticket_messages m
                     WHERE m.ticket_id = t.id AND m.sender_id <> t.creator_id
                       AND COALESCE(m.is_internal_note, 0) = 0
                     ORDER BY m.id DESC LIMIT 1)
              FROM tickets t
             WHERE t.status IN ('resolved', 'closed')
             ORDER BY t.id""")
        rows = cur.fetchall()
    finally:
        conn.close()
    chunks = []
    for number, title, description, notes, reply in rows:
        answer = (notes or reply or "").strip()
        if not answer:
            continue
        text = f"Previously asked question (ticket {number}): {title}. {description}\nAccepted answer: {answer}"
        chunks.append(_chunk(f"{TICKETS_SOURCE}::{number}", text, TICKETS_SOURCE, len(chunks), "internal",
                             record_id=make_record_id(table="tickets", key=number), kind="faq"))
    return chunks, hashlib.sha256("\n".join(c["text"] for c in chunks).encode()).hexdigest()


def _sync_tickets(known: set[str], log) -> int:
    from src.vectorstore import delete_source_chunks
    try:
        chunks, digest = ticket_faq_chunks()
    except Exception as e:
        log(f"[INGEST] Ticket FAQ skipped: {e}")
        return 0
    if digest in known:
        return 0
    delete_source_chunks(TICKETS_SOURCE)
    stored = _embed_and_store(chunks, digest) if chunks else 0
    log(f"[INGEST] Indexed {stored} answered ticket(s) as staff-only FAQ.")
    return stored


def sync_documents(documents_dir: Path | None = None, rebuild: bool = False, log=print) -> dict:
    """Bring the vector index and records DB in line with documents/.

    Unchanged files are skipped (their hash is in the index and, for tables, in the records DB),
    so a re-run with no changes does nothing. Visibility set by an officer is kept across
    re-indexing and rebuilds; files never seen before get default_visibility().
    """
    from src import records
    from src.config import DOCUMENTS_DIR
    from src.vectorstore import ingested_hashes, stats, delete_source_chunks
    documents_dir = Path(documents_dir or DOCUMENTS_DIR)
    summary = {"indexed": 0, "skipped": 0, "removed": 0, "chunks": 0, "failed": 0}

    previous = {d["name"]: d["visibility"] for d in stats().get("source_details", [])}
    if rebuild:
        for source in previous:
            delete_source_chunks(source)
        records.drop_all()
        known, tables = set(), {}
    else:
        known, tables = ingested_hashes(min_chunker_version=CHUNKER_VERSION), records.stored_hashes()

    files = sorted(p for p in documents_dir.iterdir() if p.is_file() and not p.name.startswith(".")) \
        if documents_dir.exists() else []
    # Load changed tables first, so record cards of one file can name rows of another
    # (a grades row shows the student's name from the roster, whatever order files sort in).
    for path in files:
        if records.is_tabular(path.name):
            try:
                digest = file_hash(path)
                if tables.get(path.name) != digest:
                    records.store_file(path, digest)
                    tables[path.name] = None  # stored, but its cards are not indexed yet
            except Exception as e:
                log(f"[INGEST] Could not load tables from '{path.name}': {e}")

    for path in files:
        try:
            digest = file_hash(path)
            if digest in known and (not records.is_tabular(path.name) or tables.get(path.name) == digest):
                summary["skipped"] += 1
                continue
            visibility = previous.get(path.name) or default_visibility(path.name)
            stored = index_file(path, visibility, digest)
            summary["indexed"] += 1
            summary["chunks"] += stored
            known.add(digest)
            log(f"[INGEST] Indexed {stored} chunks from '{path.name}' ({visibility}).")
        except Exception as e:
            summary["failed"] += 1
            log(f"[INGEST] Could not index '{path.name}': {e}")

    summary["chunks"] += _sync_tickets(known, log)

    # Drop index entries and tables whose file left documents/ outside the app.
    on_disk = {p.name for p in files} | VIRTUAL_SOURCES
    for source in (set(previous) | set(records.stored_hashes())) - on_disk:
        delete_source_chunks(source)  # not delete_source(): that also deletes the file from DOCUMENTS_DIR
        records.drop_source(source)
        summary["removed"] += 1
        log(f"[INGEST] Removed index entries for missing file '{source}'.")
    return summary


def main(argv: list[str] | None = None) -> int:
    import argparse
    import time
    parser = argparse.ArgumentParser(prog="python -m src.ingest",
                                     description="Index documents/ into the vector index and records DB.")
    parser.add_argument("--rebuild", action="store_true",
                        help="drop the vector index and records DB contents and rebuild them from documents/")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    summary = sync_documents(rebuild=args.rebuild)
    from src import records
    from src.vectorstore import stats
    tables = records.catalog()
    print(f"[INGEST] Done in {time.perf_counter() - started:.1f}s: {summary['indexed']} file(s) indexed, "
          f"{summary['skipped']} unchanged, {summary['removed']} removed, {summary['failed']} failed; "
          f"{stats().get('total_chunks', 0)} chunks in the index, {len(tables)} table(s) in the records DB.")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
