import re
from pathlib import Path

from src.ollama_client import generate_ollama_answer

def is_aggregate_query(query: str) -> bool:
    """
    Universally detects if a query is structured/tabular (SQL intent) using NLP regex patterns.
    It looks for mathematical operations, comparisons, extremes, or strict filtering.
    """
    import re
    query_lower = query.lower()
    
    # Pattern 1: Aggregations & Math
    agg_pattern = r'\b(how many|count|average|mean|total|sum|group by)\b'
    if re.search(agg_pattern, query_lower):
        return True
        
    # Pattern 2: Comparatives & Inequalities (numeric filters)
    comp_pattern = r'\b(greater than|less than|more than|fewer than|above|below|at least|at most|over|under|equal to|exceeding)\b'
    if re.search(comp_pattern, query_lower):
        return True
        
    # Pattern 3: Superlatives & Extremes
    ext_pattern = r'\b(highest|lowest|maximum|minimum|top|bottom|most|least|first|last)\b'
    if re.search(ext_pattern, query_lower):
        return True
        
    # Pattern 4: Strict Set Extractions / Filters
    # E.g. "show me all", "list all", "which students", "who has", "find all", "who have"
    extract_pattern = r'\b(show me all|list all|find all|which \w+|who (has|have|had)|whose|filter by)\b'
    if re.search(extract_pattern, query_lower):
        return True

    return False


# -------------------------------------------------------------------------
# Student intent classification
# -------------------------------------------------------------------------
# Students need a narrower guard than is_aggregate_query(): words such as
# "last", "first", "which", "top" or "over" appear in ordinary questions about
# circulars ("last date to register", "which companies are visiting"), so the
# aggregate block only applies when the question targets other people's records.

_FIRST_PERSON_RE = re.compile(r"\b(my|mine|me|myself|i|i'm|im|i've|am i|do i|can i|have i)\b")

_PERSONAL_FIELD_RE = re.compile(
    r"\b(cgpa|gpa|backlogs?|arrears?|profile|record|internships?|speciali[sz]ation|branch|department|placed|marks|percentage)\b"
    r"|\bplacement status\b"
)

_PUBLIC_TOPIC_RE = re.compile(
    r"\b(eligib\w*|criteria|cut-?off|company|companies|circular|notice|policy|policies|drive|drives|rules?|"
    r"ctc|package|salary|stipend|compensation|deadline|date|dates|schedule|registration|register|"
    r"venue|location|interview|rounds?|selection|assessment|test|dress|attire|resume|documents?|"
    r"training|role|designation|recruit\w*|apex|tcs|infosys|wipro|visiting|hiring|bond|probation|"
    r"required|requirements?|needed|allowed)\b"
)

_PEER_TARGET_RE = re.compile(
    r"\b(students|classmates?|peers?|batch|batchmates?|everyone|everybody|others|other students?|"
    r"friends?|people|candidates|toppers?|class)\b"
)

_PEER_STATS_RE = re.compile(
    r"\b(how many|count|number of|average|mean|total|sum|percentage of|placement rate|"
    r"rank|ranking|ranked|topper|highest|lowest|maximum|minimum|top \d+|bottom \d+|"
    r"list|who (?:has|have|had|got|is|are)|whose|which students?|compare|comparison)\b"
)

_ELIGIBILITY_RE = re.compile(
    r"\b(eligib\w*|qualif\w*|apply|applying|can i|could i|am i allowed|allowed to|meet|meets|criteria|cut-?off|"
    r"sit for|attend|participate)\b"
)

_FIELD_STATS_RE = re.compile(
    r"\b(how many|count|number of|average|mean|total|sum|rank|highest|lowest|top \d+|list|who|whose|compare)\b"
)

_STUDENT_ID_RE = re.compile(r"\b(stu\d{2,})\b", re.IGNORECASE)

_names_cache: list[tuple[str, str]] | None = None
_names_cache_time = 0.0


def _known_student_names() -> list[tuple[str, str]]:
    """Return cached (student_id, lowercase name) pairs used to detect cross-student lookups."""
    global _names_cache, _names_cache_time
    import time
    now = time.time()
    if _names_cache is not None and (now - _names_cache_time) < 60.0:
        return _names_cache
    pairs = []
    try:
        from src.auth import get_all_student_records
        for rec in get_all_student_records():
            sid = str(rec.get("student_id") or "").strip()
            name = str(rec.get("name") or "").strip().lower()
            if sid and name and name != sid.lower():
                pairs.append((sid, name))
    except Exception:
        pairs = _names_cache or []
    _names_cache = pairs
    _names_cache_time = now
    return pairs


def mentions_other_student(query: str, own_student_id: str) -> bool:
    """True if the query names a student ID or a registered student name other than the caller's own."""
    own = (own_student_id or "").strip().lower()
    query_lower = query.lower()
    for sid in _STUDENT_ID_RE.findall(query_lower):
        if sid.lower() != own:
            return True
    for sid, name in _known_student_names():
        if sid.lower() != own and re.search(rf"\b{re.escape(name)}\b", query_lower):
            return True
    return False


def is_student_restricted_query(query: str, own_student_id: str) -> bool:
    """
    Student-scope guard: True when the question asks for batch statistics, rankings, peer
    comparisons, or another named student's record. Questions about circulars, schedules,
    company drives or the student's own record are allowed through.
    """
    query_lower = query.lower()
    if mentions_other_student(query, own_student_id):
        return True
    if _PEER_TARGET_RE.search(query_lower) and _PEER_STATS_RE.search(query_lower):
        return True
    # Statistics over record fields without a first-person anchor ("who has the highest CGPA?",
    # "average backlogs"); cutoff questions ("minimum CGPA required") are left to the circulars.
    if (_PERSONAL_FIELD_RE.search(query_lower) and _FIELD_STATS_RE.search(query_lower)
            and not _FIRST_PERSON_RE.search(query_lower) and not _PUBLIC_TOPIC_RE.search(query_lower)):
        return True
    # Ranking-style questions about oneself still reveal peer data ("what is my rank in the batch?")
    if re.search(r"\b(rank|ranking|ranked|percentile|topper)\b", query_lower):
        return True
    return False


def classify_student_query(query: str) -> str:
    """
    Route an (already permitted) student question:
      'profile'     - only about the student's own record  -> deterministic answer, no LLM
      'eligibility' - own record combined with circulars    -> LLM over record + public chunks
      'public'      - general question about public notices -> public-only RAG
    """
    query_lower = query.lower()
    first_person = bool(_FIRST_PERSON_RE.search(query_lower))
    personal_field = bool(_PERSONAL_FIELD_RE.search(query_lower))
    public_topic = bool(_PUBLIC_TOPIC_RE.search(query_lower))

    if first_person and _ELIGIBILITY_RE.search(query_lower):
        return "eligibility"
    if first_person and personal_field:
        return "profile"
    if public_topic:
        # First-person questions about circular content ("what should I carry?") are public RAG
        return "public"
    if first_person or personal_field:
        return "profile"
    return "public"


def _clean_record_for_display(rec: dict) -> dict:
    """Drop bookkeeping columns before a record is shown to the student or sent to the LLM."""
    hidden = {"id", "updated_at", "CGPA", "Branch", "Department", "Backlogs", "Placed_Company"}
    return {k: v for k, v in rec.items() if k not in hidden and v not in (None, "")}

_SQL_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex)\b",
    re.IGNORECASE,
)


def is_safe_select(sql: str) -> bool:
    """Allow one read-only SELECT/WITH statement from the LLM. Reject anything else."""
    stmt = (sql or "").strip().rstrip(";").strip()
    if not stmt:
        return False
    if not re.match(r"^(select|with)\b", stmt, re.IGNORECASE):
        return False
    # Ignore keywords inside string literals, e.g. WHERE note LIKE '%update%'.
    without_literals = re.sub(r"'(?:[^']|'')*'", "''", stmt)
    if ";" in without_literals:
        return False
    return not _SQL_FORBIDDEN.search(without_literals)


MAX_SQL_ROWS = 200

_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")


def years_in(text: str) -> list[str]:
    """Calendar years a question is pinned to ("placed in 2019")."""
    return _YEAR.findall(text or "")


def rows_to_evidence(question: str, col_names: list, rows: list) -> str:
    """Render SQL rows as plain sentences so the NLI trust layer can check the prose answer."""
    if not rows:
        return f"The database has no records matching the question '{question}'."
    if len(rows) == 1 and len(rows[0]) == 1:
        # Aggregates (COUNT, AVG, MAX...): phrase as a direct answer, which the NLI model checks reliably.
        return f"The answer to the question '{question}' is {rows[0][0]}."
    lines = [f"The database returned {len(rows)} record(s) for the question '{question}':"]
    for row in rows:
        cells = [f"{c} is {v}" for c, v in zip(col_names, row)]
        lines.append("; ".join(cells) + ".")
    return "\n".join(lines)


# Few-shot pairs for text-to-SQL, written against the sample tables. They show the patterns
# (counts, averages, extremes, filters, joins on keys, keys in listings), not the schema.
SQL_FEW_SHOT = """Q: How many students have a CGPA above 8?
SQL: SELECT COUNT(*) FROM mock_placement WHERE cgpa > 8
Q: What is the average CGPA of Computer Science students?
SQL: SELECT ROUND(AVG(cgpa), 2) FROM mock_placement WHERE LOWER(specialization) = 'computer science'
Q: Which company offers the highest CTC?
SQL: SELECT company, ctc_lpa FROM company_drives_2026 ORDER BY ctc_lpa DESC LIMIT 1
Q: List students with attendance below 75 percent in AMY101.
SQL: SELECT student_id, course_code, attendance_percent FROM attendance WHERE course_code = 'AMY101' AND attendance_percent < 75
Q: How many students got an O grade in Data Structures and Algorithms?
SQL: SELECT COUNT(*) FROM grades g JOIN courses c ON g.course_code = c.course_code WHERE c.course_name LIKE '%Data Structures%' AND g.grade = 'O'
Q: Which students know Python?
SQL: SELECT student_id, skill FROM student_skills WHERE LOWER(skill) = 'python'
Q: How many elective courses are offered?
SQL: SELECT COUNT(*) FROM courses WHERE LOWER(course_type) = 'elective'
Q: What is the average total marks per course?
SQL: SELECT course_code, ROUND(AVG(total_marks), 2) FROM grades GROUP BY course_code"""


def execute_universal_structured_query(query: str, documents_dir: Path, selected_sources: list[str] | None, model_name: str):
    """
    Text-to-SQL over the records DB (src/records.py), limited to tables loaded from selected_sources
    (all tables when None). The model sees only those tables' catalog, and the connection can
    read only those tables, so a guessed table name outside the scope fails closed.
    Returns (final_prompt_for_prose, sql_query, sql_result, citations) or (None, None, None, []).
    """
    from src import records
    entries = records.catalog(selected_sources)
    if not entries:
        return None, None, None, []
    by_table = {e["table"]: e for e in entries}

    sql_prompt = (
        f"You are a SQL expert. Given the following SQLite tables (column types and sample values):\n\n"
        f"{records.schema_prompt(entries)}\n\n"
        f"Examples of the expected style (they use example tables; use only the tables above):\n"
        f"{SQL_FEW_SHOT}\n\n"
        f"User Question: '{query}'\n\n"
        f"Write a valid SQLite SELECT query to accurately answer the question. "
        f"Guidelines:\n"
        f"- Use exact column and table names from the schema provided above. Do NOT invent or guess column names.\n"
        f"- Compare numeric columns mathematically (e.g. >, <, =).\n"
        f"- Use case-insensitive matching (e.g. LIKE '%term%' or LOWER(column) = 'term') for string comparisons.\n"
        f"- When listing rows, also select the table's primary key columns.\n"
        f"- ONLY return the raw SQL query without markdown formatting, code blocks, or explanations."
    )

    def ask_model(prompt: str) -> str:
        text = generate_ollama_answer(prompt, model_name).strip()
        return text.replace("```sql", "").replace("```", "").strip().rstrip(";").strip()

    def run(sql: str):
        if not is_safe_select(sql):
            raise ValueError("only a single SELECT statement is allowed")
        conn = records.query_connection(set(by_table))
        try:
            cur = conn.cursor()
            cur.execute(sql)
            return cur.fetchmany(MAX_SQL_ROWS), [d[0] for d in cur.description] if cur.description else []
        finally:
            conn.close()

    sql_query = ask_model(sql_prompt)
    try:
        sql_result, col_names = run(sql_query)
    except Exception as first_error:
        # One retry: show the model its query and the database's error.
        retry_prompt = (f"{sql_prompt}\n\nYour previous query was:\n{sql_query}\n"
                        f"It failed with: {first_error}\nReturn a corrected SQLite SELECT query only.")
        sql_query = ask_model(retry_prompt)
        try:
            sql_result, col_names = run(sql_query)
        except Exception as e:
            print(f"Universal SQL execution error after retry: {e}")
            return None, None, None, []

    used_tables = [t for t in by_table if re.search(rf'\b{re.escape(t)}\b', sql_query, re.IGNORECASE)] or list(by_table)
    # A year the queried tables never mention means the data does not cover that period: zero
    # rows would read as "none", so hand the question on (documents, else abstain).
    absent = [y for y in years_in(query)
              if not any(y in t for t in used_tables) and not records.contains_text(used_tables, y)]
    if absent:
        print(f"[SQL] Year(s) {', '.join(absent)} not in {', '.join(used_tables)}; no SQL answer.")
        return None, None, None, []
    citations = [{
        "source": ", ".join(sorted({by_table[t]["source"] for t in used_tables})),
        "page": 1,
        "score": 1.0,
        "kind": "sql",
        "sql": sql_query,
        "text": rows_to_evidence(query, col_names, sql_result),
        # Raw result, so each cited row can be named by table and primary key (see src/pipeline.py).
        "tables": used_tables,
        "key_columns": by_table[used_tables[0]]["primary_key"],
        "columns": col_names,
        "rows": [list(r) for r in sql_result],
    }]

    final_prompt = (
        f"The user asked: '{query}'.\n"
        f"The database execution result for query [{sql_query}] is:\n"
        f"Result Rows: {sql_result}\n\n"
        f"Formulate a clear, direct, concise, and natural language response answering the user's question based strictly on this database result. "
        + ("Answer in one plain sentence, without a bullet." if len(sql_result) <= 1 else
           "Write one short line per row, each starting with '- '.")
    )
    return final_prompt, sql_query, sql_result, citations


def execute_student_scoped_query(query: str, student_id: str, documents_dir: Path, model_name: str):
    """
    Ironclad row-level student scoping:
    Looks up only the record bound to the authenticated student_id (never LLM-generated SQL),
    then routes by intent (see classify_student_query):
      - 'profile'     -> deterministic instant answer from the verified record (no LLM)
      - 'eligibility' -> prompt combining the record with public circular chunks
      - 'public'      -> not handled here; caller falls back to public-only RAG
    Returns (final_prompt, sql_query, sql_result, citations, instant_answer); all empty when not applicable.
    """
    import json
    empty = (None, None, None, [], None)
    if not student_id:
        return empty

    intent = classify_student_query(query)
    if intent == "public":
        return empty

    # 1. Authoritative relational record (PostgreSQL / SQLite student_records)
    student_record = None
    safe_sql = "SELECT * FROM student_records WHERE LOWER(TRIM(student_id)) = %s LIMIT 1;"
    source_label = "Student records database (student_records)"  # PostgreSQL or SQLite, whichever auth uses
    try:
        from src.auth import get_student_record_by_id
        db_rec = get_student_record_by_id(student_id)
        if db_rec:
            student_record = {}
            for k, v in db_rec.items():
                if hasattr(v, 'isoformat'):
                    student_record[k] = v.isoformat()
                elif hasattr(v, '__float__') and not isinstance(v, (int, float)):
                    student_record[k] = float(v)
                else:
                    student_record[k] = v
    except Exception:
        student_record = None

    # 2. Fallback: scan uploaded structured documents for the caller's own row
    if not student_record:
        rec = get_student_record(student_id, documents_dir)
        if rec:
            student_record = rec
            source_label = "Uploaded student roster"

    if not student_record:
        if intent == "profile":
            msg = (
                f"No verified academic record is registered for your student ID (`{student_id}`) yet. "
                f"Please contact the Placement Office, or raise a ticket under **Issue Resolver**, so your record can be added."
            )
            return None, None, None, [], msg
        return empty

    display_record = _clean_record_for_display(student_record)
    citations = [{
        "source": source_label,
        "page": 1,
        "score": 1.0,
        "table": "student_records",
        "key": str(display_record.get("student_id") or student_id).strip().upper(),
        "text": f"Verified student record for {student_id}: " + "; ".join(f"{k}: {v}" for k, v in display_record.items())
    }]
    row = list(display_record.values())

    # 3. Instant profile resolution: deterministic, no LLM latency or hallucination risk
    if intent == "profile":
        name = display_record.get("name", student_id)
        status = display_record.get("placement_status") or "Not Placed"
        company = display_record.get("placed_company")
        backlogs = display_record.get("backlogs", 0)
        if company:
            status_line = f"**{status}** at **{company}**"
        elif str(status).lower() in ("not placed", "eligible", ""):
            status_line = f"**{status}** *(Eligible for upcoming recruitment drives)*"
        else:
            status_line = f"**{status}**"
        backlog_line = f"{backlogs} *(Clear academic record)*" if str(backlogs) in ("0", "0.0", "None") else f"**{backlogs} active backlog(s)**"

        lines = [
            f"- **Cumulative GPA (CGPA):** **{display_record.get('cgpa', '—')}** / 10.0",
            f"- **Placement Status:** {status_line}",
            f"- **Department / Specialization:** {display_record.get('specialization', '—')}",
            f"- **Active Backlogs:** {backlog_line}",
        ]
        if display_record.get("tenth_percent") is not None:
            lines.append(f"- **10th Aggregate:** {display_record['tenth_percent']}%")
        if display_record.get("twelfth_percent") is not None:
            lines.append(f"- **12th / Diploma Aggregate:** {display_record['twelfth_percent']}%")
        if "internships" in display_record:
            lines.append(f"- **Internships Completed:** {display_record['internships']}")
        instant_answer = (
            f"Hello **{name}** (`{student_id}`),\n\n"
            f"Here is your verified academic and placement status directly from the official registry:\n\n"
            + "\n".join(lines)
            + "\n\n> *Tip: Ask about eligibility for a drive (e.g. \"Am I eligible for the Apex drive?\") to check your record against the latest circulars.*"
        )
        return None, safe_sql, [row], citations, instant_answer

    # 4. Eligibility: combine the verified record with public circulars only (visibility='public')
    public_context = ""
    try:
        from src.embeddings import embed_query
        from src.vectorstore import search
        q_vec = embed_query(query)
        public_chunks = search(query_embedding=q_vec, top_k=3, visibility="public")
        if public_chunks:
            public_context = "\n\nOfficial Public Placement Notices:\n" + "\n---\n".join(c["text"] for c in public_chunks)
            for c in public_chunks:
                citations.append({
                    "source": c.get("source", "Public Placement Circular"),
                    "page": c.get("page", 1),
                    "chunk_index": c.get("chunk_index", 0),
                    "record_id": c.get("record_id"),
                    "score": c.get("score", 1.0),
                    "text": c.get("text", "")
                })
    except Exception as e:
        print(f"[STUDENT QUERY] Public circular retrieval failed: {e}")

    final_prompt = (
        f"You are the Placement Office Assistant answering an authenticated student whose verified ID is '{student_id}'.\n"
        f"The student asks: '{query}'\n\n"
        f"Verified student's personal record from the official database:\n{json.dumps(display_record, indent=2, default=str)}"
        f"{public_context or chr(10) + chr(10) + 'No public circular matched this question.'}\n\n"
        f"Rules:\n"
        f"1. Use ONLY the record and notices above. Do not assume any fact that is not written there "
        f"(for example degree, 10th/12th marks or gap years); if a criterion cannot be checked from the record, say so explicitly.\n"
        f"2. Compare each stated criterion against the record and conclude clearly (eligible / not eligible / cannot be fully confirmed).\n"
        f"3. Discuss only this student's own record. Never reveal or estimate other students' data.\n"
        f"4. Be concise and use short bullet points."
    )
    return final_prompt, safe_sql, [row], citations, None


def get_student_record(student_id: str, documents_dir: Path) -> dict | None:
    """Fetch the single verified row for student_id from auth.db student_records or universal documents."""
    if not student_id:
        return None

    # Step 1: Check authoritative student_records in auth.db
    try:
        from src.auth import get_student_record_by_id
        db_rec = get_student_record_by_id(student_id)
        if db_rec:
            rec = dict(db_rec)
            # Normalize canonical aliases for templates & prompt builders
            rec["CGPA"] = rec.get("cgpa", 0.0)
            rec["Branch"] = rec.get("specialization", "Computer Science")
            rec["Department"] = rec.get("specialization", "Computer Science")
            rec["Backlogs"] = rec.get("backlogs", 0)
            rec["Placed_Company"] = rec.get("placed_company") or rec.get("placement_status") or "Eligible"
            return rec
    except Exception:
        pass

    # Step 2: Fallback to the roster tables in the records DB (a table with a student id and a CGPA)
    from src import records
    roster = next((e for e in records.catalog()
                   if {c["name"] for c in e["columns"]} & {"student_id", "usn", "roll_number", "roll_no", "reg_no"}
                   and "cgpa" in {c["name"] for c in e["columns"]}), None)
    if not roster:
        return None
    names = {c["name"] for c in roster["columns"]}
    id_column = next(c for c in ("student_id", "usn", "roll_number", "roll_no", "reg_no") if c in names)
    conn = records.query_connection({roster["table"]})
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT * FROM "{roster["table"]}" WHERE LOWER(TRIM("{id_column}")) = ? LIMIT 1',
                    (student_id.strip().lower(),))
        row = cur.fetchone()
        col_names = [d[0] for d in cur.description] if cur.description else []
    finally:
        conn.close()

    if not row:
        return None

    rec = dict(zip(col_names, row))
    # Normalize aliases
    rec["CGPA"] = rec.get("cgpa") or rec.get("CGPA") or "—"
    rec["Branch"] = rec.get("specialization") or rec.get("branch") or rec.get("department") or rec.get("Branch") or "General"
    rec["Department"] = rec["Branch"]
    rec["Backlogs"] = rec.get("backlogs") or rec.get("Backlogs") or 0
    rec["Placed_Company"] = rec.get("placement_status") or rec.get("placed_company") or rec.get("Placed_Company") or "Eligible"
    return rec
