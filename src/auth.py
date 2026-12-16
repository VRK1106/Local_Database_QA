"""Authentication, Permission Registry, and Security Auditing for Portals and Developer Role."""

from __future__ import annotations
import re
import sqlite3
import secrets
import string
from pathlib import Path
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from src.config import AUTH_DB_PATH, DATABASE_URL, USE_POSTGRES

DEFAULT_ADMIN_PASSWORD = "admin123"  # bootstrap only; must_change_password forces a new one

# Demo accounts created on first start: (username, starting password, role, student_id).
# The passwords are public, so each account must set a new one at first login.
SEEDED_ACCOUNTS = (
    ("admin", DEFAULT_ADMIN_PASSWORD, "placement", None),
    ("stu001", "Password@123", "student", "STU001"),
    ("dev_admin", "DeveloperPass@1234", "developer", None),
)

try:
    import psycopg2
    import psycopg2.extras
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False


# =========================================================================
# Explicit Permissions Registry (One Core, Multi-Role)
# =========================================================================

PERMISSIONS = {
    "student": {
        "query.public",
        "query.own_record",
        "account.change_password",
        "tickets.create",
        "tickets.view_own",
    },
    "placement": {
        "query.public",
        "query.all",
        "account.change_password",
        "docs.upload",
        "docs.delete",
        "docs.inspect",
        "docs.tag",
        "users.import_students",
        "users.reset_student_password",
        "users.disable_student",
        "students.manage",
        "audit.view_own_portal",
        "tickets.create",
        "tickets.view_own",
        "tickets.manage_placement",
    },
}

# The developer runs the system, not the placement cell: no student records, no document
# contents, no queries over internal data. Every developer page shows counts, names and
# masked values only.
PERMISSIONS["developer"] = {
    "query.public",
    "account.change_password",
    "users.create_placement",
    "users.set_role",
    "system.config",
    "system.logs",
    "audit.view_all",
    "db.reindex",
    "db.reset",
    "db.backup",
    "impersonate.student",
    "impersonate.placement",
    "tickets.create",
    "tickets.view_own",
    "tickets.manage_developer",
}

# What a developer keeps while viewing the app as the demo placement officer: the officer's
# pages that hold no student data. Records, documents, the matcher and exports stay closed.
VIEW_AS_PLACEMENT_PERMISSIONS = {
    "query.public",
    "account.change_password",
    "tickets.create",
    "tickets.view_own",
}

# View-as is limited to the seeded demo student.
VIEW_AS_STUDENT_ID = "STU001"


def has_permission(user, perm: str) -> bool:
    """
    Check if the user holds a specific permission string.
    During developer impersonation ('view_as'), permissions drop strictly to the target role.
    Unknown or unregistered permissions safely fail-closed (return False).
    """
    if not user:
        return False
    role = getattr(user, "role", None)
    if not role:
        return False

    from flask import session, has_request_context
    if has_request_context():
        view_as = session.get("view_as")
        if role == "developer" and view_as:
            if view_as.get("role") == "placement":
                return perm in VIEW_AS_PLACEMENT_PERMISSIONS
            role = view_as.get("role", role)

    return perm in PERMISSIONS.get(role, set())


# =========================================================================
# User Model
# =========================================================================

class User(UserMixin):
    """Flask-Login compatible User model with role helpers."""
    def __init__(
        self,
        id: int,
        username: str,
        role: str,
        student_id: str | None = None,
        must_change_password: bool = False,
        active: bool = True
    ):
        self.id = str(id)
        self.username = username
        self.role = role
        self.student_id = student_id
        self.must_change_password = bool(must_change_password)
        self.active = bool(active)

    @property
    def is_active(self) -> bool:
        return self.active

    @property
    def is_placement(self) -> bool:
        return self.role == "placement"

    @property
    def is_student(self) -> bool:
        return self.role == "student"

    @property
    def is_developer(self) -> bool:
        return self.role == "developer"

    def has_permission(self, perm: str) -> bool:
        """Check if user holds a specific permission string (considering view_as)."""
        return has_permission(self, perm)


def _translate_sqlite_to_postgres(sql: str) -> str:
    """Translates SQLite SQL syntax (? parameter placeholders) to PostgreSQL (%s)."""
    parts = re.split(r"('(?:''|[^'])*')", sql)
    for i in range(0, len(parts), 2):
        parts[i] = parts[i].replace("?", "%s")
    return "".join(parts)


class PostgresCursorWrapper:
    """Cursor wrapper that transparently adapts SQLite ? placeholders and dict-indexing for PostgreSQL."""
    def __init__(self, raw_cursor, conn):
        self._cur = raw_cursor
        self._conn = conn
        self._last_insert_id = None

    def execute(self, sql: str, params=None):
        converted_sql = _translate_sqlite_to_postgres(sql)
        is_insert = converted_sql.strip().upper().startswith("INSERT")

        # Automatically capture generated primary key if INSERT doesn't already have RETURNING
        if is_insert and "RETURNING" not in converted_sql.upper():
            converted_sql_with_ret = converted_sql.rstrip().rstrip(";") + " RETURNING id;"
            try:
                if params is not None:
                    self._cur.execute(converted_sql_with_ret, params)
                else:
                    self._cur.execute(converted_sql_with_ret)
                row = self._cur.fetchone()
                if row:
                    self._last_insert_id = row[0]
                return self
            except Exception:
                try:
                    self._conn._raw_conn.rollback()
                except Exception:
                    pass

        if params is not None:
            self._cur.execute(converted_sql, params)
        else:
            self._cur.execute(converted_sql)
        return self

    def executemany(self, sql: str, seq_of_params):
        converted_sql = _translate_sqlite_to_postgres(sql)
        return self._cur.executemany(converted_sql, seq_of_params)

    def executescript(self, sql_script: str):
        converted_script = _translate_sqlite_to_postgres(sql_script)
        return self._cur.execute(converted_script)

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def lastrowid(self):
        return self._last_insert_id

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def description(self):
        return self._cur.description

    def close(self):
        self._cur.close()


class PostgresConnectionWrapper:
    """Connection wrapper presenting a thread-safe DB-API interface with PostgreSQL backend."""
    _is_postgres = True

    def __init__(self, raw_conn):
        self._raw_conn = raw_conn

    def cursor(self):
        return PostgresCursorWrapper(self._raw_conn.cursor(cursor_factory=psycopg2.extras.DictCursor), self)

    def commit(self):
        return self._raw_conn.commit()

    def rollback(self):
        return self._raw_conn.rollback()

    def close(self):
        return self._raw_conn.close()

    def execute(self, sql: str, params=None):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur


def is_postgres_connection(conn) -> bool:
    """Return True if the active database connection is backed by PostgreSQL."""
    return getattr(conn, "_is_postgres", False)


def get_db_connection():
    """Return a connection to PostgreSQL (if DATABASE_URL configured) or thread-safe SQLite fallback."""
    if USE_POSTGRES and PSYCOPG2_AVAILABLE:
        try:
            raw_conn = psycopg2.connect(DATABASE_URL)
            return PostgresConnectionWrapper(raw_conn)
        except Exception as e:
            print(f"[AUTH DB WARNING] Failed to connect to PostgreSQL ({e}). Falling back to SQLite.")

    conn = sqlite3.connect(str(AUTH_DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_auth_db():
    """Initialize relational tables in PostgreSQL or SQLite, migrating schema and seeding defaults."""
    conn = get_db_connection()
    cur = conn.cursor()
    is_pg = is_postgres_connection(conn)

    if is_pg:
        # PostgreSQL Production Schema
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                username VARCHAR(255) UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role VARCHAR(50) NOT NULL,
                student_id VARCHAR(100),
                must_change_password INTEGER DEFAULT 0,
                active INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id SERIAL PRIMARY KEY,
                actor_user_id INTEGER,
                actor_username VARCHAR(255),
                effective_role VARCHAR(50),
                effective_student_id VARCHAR(100),
                user_id INTEGER,
                username VARCHAR(255),
                role VARCHAR(50),
                query_text TEXT,
                action VARCHAR(100) NOT NULL,
                endpoint VARCHAR(255) NOT NULL,
                detail TEXT,
                sources TEXT,
                status VARCHAR(50) DEFAULT 'success',
                ip_address VARCHAR(100),
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS tickets (
                id SERIAL PRIMARY KEY,
                ticket_number VARCHAR(100) UNIQUE NOT NULL,
                creator_id INTEGER NOT NULL,
                creator_username VARCHAR(255) NOT NULL,
                creator_role VARCHAR(50) NOT NULL,
                target_role VARCHAR(50) NOT NULL,
                category VARCHAR(100) NOT NULL,
                priority VARCHAR(50) DEFAULT 'medium',
                status VARCHAR(50) DEFAULT 'open',
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                student_id VARCHAR(100),
                assigned_to_id INTEGER,
                assigned_to_username VARCHAR(255),
                resolution_notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ticket_messages (
                id SERIAL PRIMARY KEY,
                ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
                sender_id INTEGER NOT NULL,
                sender_username VARCHAR(255) NOT NULL,
                sender_role VARCHAR(50) NOT NULL,
                message TEXT NOT NULL,
                is_internal_note INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS student_records (
                id SERIAL PRIMARY KEY,
                student_id VARCHAR(100) UNIQUE NOT NULL,
                name VARCHAR(255) NOT NULL,
                gender VARCHAR(50) DEFAULT 'Other',
                location VARCHAR(255) DEFAULT 'Campus',
                specialization VARCHAR(255) DEFAULT 'Computer Science',
                cgpa REAL DEFAULT 0.0,
                backlogs INTEGER DEFAULT 0,
                internships INTEGER DEFAULT 0,
                placement_status VARCHAR(100) DEFAULT 'Eligible',
                placed_company VARCHAR(255) DEFAULT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
    else:
        # SQLite Development / Fallback Schema
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                student_id TEXT,
                must_change_password INTEGER DEFAULT 0,
                active INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_user_id INTEGER,
                actor_username TEXT,
                effective_role TEXT,
                effective_student_id TEXT,
                user_id INTEGER,
                username TEXT,
                role TEXT,
                query_text TEXT,
                action TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                detail TEXT,
                sources TEXT,
                status TEXT DEFAULT 'success',
                ip_address TEXT,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_number TEXT UNIQUE NOT NULL,
                creator_id INTEGER NOT NULL,
                creator_username TEXT NOT NULL,
                creator_role TEXT NOT NULL,
                target_role TEXT NOT NULL,
                category TEXT NOT NULL,
                priority TEXT DEFAULT 'medium',
                status TEXT DEFAULT 'open',
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                student_id TEXT,
                assigned_to_id INTEGER,
                assigned_to_username TEXT,
                resolution_notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ticket_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id INTEGER NOT NULL,
                sender_id INTEGER NOT NULL,
                sender_username TEXT NOT NULL,
                sender_role TEXT NOT NULL,
                message TEXT NOT NULL,
                is_internal_note INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS student_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                gender TEXT DEFAULT 'Other',
                location TEXT DEFAULT 'Campus',
                specialization TEXT DEFAULT 'Computer Science',
                cgpa REAL DEFAULT 0.0,
                backlogs INTEGER DEFAULT 0,
                internships INTEGER DEFAULT 0,
                placement_status TEXT DEFAULT 'Eligible',
                placed_company TEXT DEFAULT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
    conn.commit()

    # Migration check for existing audit_logs columns
    if is_pg:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'audit_logs';")
        existing_cols = {row[0].lower() for row in cur.fetchall()}
    else:
        cur.execute("PRAGMA table_info(audit_logs);")
        existing_cols = {row[1].lower() for row in cur.fetchall()}

    columns_to_add = [
        ("actor_user_id", "INTEGER"),
        ("actor_username", "TEXT"),
        ("effective_role", "TEXT"),
        ("effective_student_id", "TEXT"),
        ("detail", "TEXT"),
        ("sources", "TEXT"),
    ]
    for col_name, col_type in columns_to_add:
        if col_name not in existing_cols:
            try:
                cur.execute(f"ALTER TABLE audit_logs ADD COLUMN {col_name} {col_type};")
            except Exception:
                pass
    conn.commit()

    # Migration check for roster columns on student_records
    if is_pg:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'student_records';")
        existing_cols = {row[0].lower() for row in cur.fetchall()}
    else:
        cur.execute("PRAGMA table_info(student_records);")
        existing_cols = {row[1].lower() for row in cur.fetchall()}

    # deleted_at: soft delete (recycle bin). NULL = live; ISO UTC text = in the bin since then.
    for col_name, col_type in [("tenth_percent", "REAL"), ("twelfth_percent", "REAL"), ("deleted_at", "TEXT")]:
        if col_name not in existing_cols:
            try:
                cur.execute(f"ALTER TABLE student_records ADD COLUMN {col_name} {col_type};")
            except Exception:
                pass
    conn.commit()

    # Seed the demo accounts if not present. Their passwords are public, so every seeded account
    # must set its own password at first login (the app blocks everything else until then).
    for username, password, role, student_id in SEEDED_ACCOUNTS:
        cur.execute("SELECT id, password_hash, must_change_password FROM users WHERE username = ?;", (username,))
        row = cur.fetchone()
        if not row:
            cur.execute("""
                INSERT INTO users (username, password_hash, role, student_id, must_change_password, active)
                VALUES (?, ?, ?, ?, 1, 1)
            """, (username, generate_password_hash(password), role, student_id))
            conn.commit()
            print(f"[AUTH] Seeded demo {role} account '{username}' (password change required on first login)")
        elif not row[2] and check_password_hash(row[1], password):
            # Older installs seeded these without the flag; still on the public password -> force change.
            # The old password keeps working for that one login, so nobody is locked out.
            cur.execute("UPDATE users SET must_change_password = 1 WHERE id = ?", (row[0],))
            conn.commit()
            print(f"[AUTH] '{username}' still uses its default password: password change required on next login")

    conn.close()


def get_user_by_id(user_id: int | str) -> User | None:
    """Fetch user by primary key ID."""
    if not user_id:
        return None
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, username, role, student_id, must_change_password, active FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    if row:
        return User(
            id=row["id"],
            username=row["username"],
            role=row["role"],
            student_id=row["student_id"],
            must_change_password=row["must_change_password"],
            active=row["active"]
        )
    return None


def get_user_by_username(username: str) -> dict | None:
    """Fetch user dict including password hash by username."""
    if not username:
        return None
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE username = ?", (username.strip(),))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def verify_user_password(username: str, password: str) -> User | None:
    """Verify credentials and return User instance if valid, else None."""
    user_row = get_user_by_username(username)
    if not user_row or not user_row.get("active"):
        return None
    if check_password_hash(user_row["password_hash"], password):
        return User(
            id=user_row["id"],
            username=user_row["username"],
            role=user_row["role"],
            student_id=user_row["student_id"],
            must_change_password=user_row["must_change_password"],
            active=user_row["active"]
        )
    return None


def create_user(
    username: str,
    password: str,
    role: str,
    student_id: str | None = None,
    must_change_password: bool = False
) -> int:
    """Create a new user and return the inserted ID."""
    conn = get_db_connection()
    cur = conn.cursor()
    pwd_hash = generate_password_hash(password)
    cur.execute("""
        INSERT INTO users (username, password_hash, role, student_id, must_change_password, active)
        VALUES (?, ?, ?, ?, ?, 1)
    """, (username.strip(), pwd_hash, role, student_id, 1 if must_change_password else 0))
    user_id = cur.lastrowid
    conn.commit()
    conn.close()
    return user_id


def create_developer_account(username: str, password: str) -> int:
    """CLI utility function to provision a new developer account with security checks."""
    if len(password) < 12:
        raise ValueError("Developer passwords must be at least 12 characters.")
    return create_user(
        username=username,
        password=password,
        role="developer",
        student_id=None,
        must_change_password=False
    )


def count_active_developers() -> int:
    """Return count of active developer accounts in the system."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM users WHERE role = 'developer' AND active = 1;")
    res = cur.fetchone()
    count = res[0] if res else 0
    conn.close()
    return count


def set_user_role(user_id: int | str, new_role: str) -> tuple[bool, str]:
    """Change a user's role while enforcing that the last developer cannot be demoted."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT role, active FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return False, "User not found."

    if row["role"] == "developer" and new_role != "developer":
        if count_active_developers() <= 1:
            conn.close()
            return False, "Security constraint: The last active developer cannot be demoted."

    cur.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, user_id))
    conn.commit()
    conn.close()
    return True, "Role updated successfully."


def set_user_active_status(user_id: int | str, active: bool) -> tuple[bool, str]:
    """Enable or disable account while guaranteeing the last developer cannot be disabled."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT role, active FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return False, "User not found."

    if row["role"] == "developer" and not active:
        if count_active_developers() <= 1:
            conn.close()
            return False, "Security constraint: The last active developer cannot be disabled."

    cur.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
    conn.commit()
    conn.close()
    return True, "User active status updated."


def update_password(user_id: int | str, new_password: str) -> bool:
    """Update user password and clear the must_change_password flag."""
    conn = get_db_connection()
    cur = conn.cursor()
    pwd_hash = generate_password_hash(new_password)
    cur.execute("""
        UPDATE users
        SET password_hash = ?, must_change_password = 0
        WHERE id = ?
    """, (pwd_hash, user_id))
    conn.commit()
    updated = cur.rowcount > 0
    conn.close()
    return updated


def log_audit_event(
    actor_user_id: int | str | None = None,
    actor_username: str | None = None,
    effective_role: str | None = None,
    action: str = "",
    endpoint: str = "",
    detail: str = "",
    sources: str = "",
    effective_student_id: str | None = None,
    status: str = "success",
    ip_address: str = "",
    # Backwards-compatibility keyword arguments:
    user_id: int | str | None = None,
    username: str | None = None,
    role: str | None = None,
    query_text: str = "",
):
    """Record an immutable audit trail entry distinguishing real actor from effective role."""
    try:
        final_actor_id = actor_user_id if actor_user_id is not None else user_id
        final_actor_name = actor_username if actor_username is not None else (username or "anonymous")
        final_role = effective_role if effective_role is not None else (role or "unauthenticated")
        final_detail = detail or query_text

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO audit_logs (
                actor_user_id, actor_username, effective_role, effective_student_id,
                user_id, username, role, query_text,
                action, endpoint, detail, sources, status, ip_address
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            final_actor_id,
            final_actor_name,
            final_role,
            effective_student_id,
            final_actor_id,
            final_actor_name,
            final_role,
            final_detail,
            action,
            endpoint,
            final_detail,
            sources,
            status,
            ip_address
        ))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[AUDIT ERROR] Failed to record audit log: {e}")


def get_audit_logs(
    limit: int = 150,
    include_developer_actions: bool = True,
    officer_user_id: int | str | None = None
) -> list[dict]:
    """
    Retrieve recent audit logs.
    - Global developer view (include_developer_actions=True): all records.
    - Scoped placement view (officer_user_id provided): only that specific officer's actions + student actions.
    - General fallback: excludes developer actions.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    
    select_fields = """
        id,
        COALESCE(NULLIF(actor_user_id, 0), user_id, 0) AS actor_user_id,
        COALESCE(NULLIF(actor_user_id, 0), user_id, 0) AS user_id,
        COALESCE(NULLIF(actor_username, ''), NULLIF(username, ''), 'anonymous') AS actor_username,
        COALESCE(NULLIF(actor_username, ''), NULLIF(username, ''), 'anonymous') AS username,
        COALESCE(NULLIF(effective_role, ''), NULLIF(role, ''), 'unauthenticated') AS effective_role,
        COALESCE(NULLIF(effective_role, ''), NULLIF(role, ''), 'unauthenticated') AS role,
        effective_student_id,
        action, endpoint,
        COALESCE(NULLIF(detail, ''), NULLIF(query_text, ''), '') AS detail,
        COALESCE(NULLIF(detail, ''), NULLIF(query_text, ''), '') AS query_text,
        COALESCE(sources, '') AS sources,
        status, ip_address, timestamp
    """

    if include_developer_actions:
        cur.execute(f"""
            SELECT {select_fields}
            FROM audit_logs
            ORDER BY id DESC
            LIMIT ?
        """, (limit,))
    elif officer_user_id:
        cur.execute(f"""
            SELECT {select_fields}
            FROM audit_logs
            WHERE (
                COALESCE(NULLIF(effective_role, ''), role) = 'student'
                OR (COALESCE(NULLIF(effective_role, ''), role) = 'placement' AND (actor_user_id = ? OR user_id = ?))
            )
            AND actor_user_id NOT IN (SELECT id FROM users WHERE role = 'developer')
            AND COALESCE(NULLIF(effective_role, ''), role) != 'developer'
            ORDER BY id DESC
            LIMIT ?
        """, (int(officer_user_id), int(officer_user_id), limit))
    else:
        # Placement view fallback: show student and placement actions only
        cur.execute(f"""
            SELECT {select_fields}
            FROM audit_logs
            WHERE COALESCE(NULLIF(effective_role, ''), role) != 'developer'
              AND actor_user_id NOT IN (SELECT id FROM users WHERE role = 'developer')
            ORDER BY id DESC
            LIMIT ?
        """, (limit,))

    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def generate_temp_password(length: int = 8) -> str:
    """Generate a random temporary password."""
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def import_students_from_csv(csv_content: str) -> tuple[int, int, list[dict]]:
    """
    Import students from CSV text containing headers (Roll Number / USN, Name, optional Email).
    Generates accounts with temporary passwords and must_change_password=True.
    Returns (created_count, skipped_count, list_of_created_credentials).
    """
    import io
    import csv

    f = io.StringIO(csv_content)
    reader = csv.DictReader(f)
    
    headers = [h.strip() for h in (reader.fieldnames or [])]
    id_col = None
    for h in headers:
        if any(term in h.lower() for term in ["roll", "usn", "id", "reg", "student_id"]):
            id_col = h
            break

    if not id_col:
        id_col = headers[0] if headers else None

    if not id_col:
        raise ValueError("Could not detect Student ID / Roll Number / USN column in CSV.")

    created = 0
    skipped = 0
    generated_credentials = []

    conn = get_db_connection()
    cur = conn.cursor()

    for row in reader:
        student_id_val = str(row.get(id_col, "")).strip()
        if not student_id_val:
            continue

        username = student_id_val.lower()
        cur.execute("SELECT id FROM users WHERE username = ?", (username,))
        if cur.fetchone():
            skipped += 1
            continue

        temp_pwd = generate_temp_password(8)
        pwd_hash = generate_password_hash(temp_pwd)
        cur.execute("""
            INSERT INTO users (username, password_hash, role, student_id, must_change_password, active)
            VALUES (?, ?, 'student', ?, 1, 1)
        """, (username, pwd_hash, student_id_val))

        generated_credentials.append({
            "username": username,
            "student_id": student_id_val,
            "temporary_password": temp_pwd
        })
        created += 1

    conn.commit()
    conn.close()
    return created, skipped, generated_credentials


# =========================================================================
# Student Academic Records Management (Placement Officers / Coordinators)
# =========================================================================

def _iter_roster_rows(documents_dir: Path | str):
    """Yield normalised student dicts from roster spreadsheets (.xlsx/.xls) in documents_dir."""
    doc_p = Path(documents_dir)
    if not doc_p.exists():
        return

    import pandas as pd

    def _num(val, cast, default):
        try:
            if val is None or str(val).strip().lower() in ("", "nan", "none", "-"):
                return default
            return cast(float(val))
        except Exception:
            return default

    def _text(val, default=None):
        sval = str(val).strip() if val is not None else ""
        return default if sval.lower() in ("", "nan", "none", "-") else sval

    for f in doc_p.glob("**/*"):
        if f.suffix.lower() not in [".xlsx", ".xls"]:
            continue
        try:
            df = pd.read_excel(f, header=None).dropna(how='all')
        except Exception:
            continue
        if df.empty:
            continue
        header_label = df.notna().sum(axis=1).idxmax()
        header_pos = df.index.get_loc(header_label)
        df.columns = df.iloc[header_pos].astype(str).str.strip()
        df = df.iloc[header_pos + 1:].reset_index(drop=True)
        df = df.dropna(how='all', axis=1)

        col_map = {}
        for c in df.columns:
            cl = str(c).strip().lower()
            if 'student' in cl or 'usn' in cl or 'roll' in cl:
                col_map.setdefault('student_id', c)
            elif 'name' in cl:
                col_map.setdefault('name', c)
            elif 'gender' in cl:
                col_map.setdefault('gender', c)
            elif 'location' in cl or 'city' in cl:
                col_map.setdefault('location', c)
            elif 'special' in cl or 'branch' in cl or 'dept' in cl:
                col_map.setdefault('specialization', c)
            elif 'cgpa' in cl or 'gpa' in cl:
                col_map.setdefault('cgpa', c)
            elif 'backlog' in cl:
                col_map.setdefault('backlogs', c)
            elif 'intern' in cl:
                col_map.setdefault('internships', c)
            elif '10' in cl:
                col_map.setdefault('tenth_percent', c)
            elif '12' in cl:
                col_map.setdefault('twelfth_percent', c)
            elif 'status' in cl:
                col_map.setdefault('placement_status', c)
            elif 'company' in cl:
                col_map.setdefault('placed_company', c)

        if 'student_id' not in col_map:
            continue

        for _, row in df.iterrows():
            get = lambda key: row.get(col_map[key]) if key in col_map else None
            s_id = _text(get('student_id'))
            if not s_id:
                continue
            yield {
                "student_id": s_id,
                "name": _text(get('name'), s_id),
                "gender": _text(get('gender'), 'Other'),
                "location": _text(get('location'), 'Campus'),
                "specialization": _text(get('specialization'), 'Computer Science'),
                "cgpa": round(_num(get('cgpa'), float, 0.0), 2),
                "backlogs": _num(get('backlogs'), int, 0),
                "internships": _num(get('internships'), int, 0),
                "tenth_percent": _num(get('tenth_percent'), float, None),
                "twelfth_percent": _num(get('twelfth_percent'), float, None),
                "placement_status": _text(get('placement_status'), 'Eligible'),
                "placed_company": _text(get('placed_company')),
            }


def seed_student_records_from_documents(documents_dir: Path | str):
    """
    Seed student_records from roster spreadsheets in documents_dir when the table is empty.
    When rows already exist, only backfill roster fields that are still at their schema
    placeholders (gender/location/internships/10th/12th), never overwriting officer edits
    to CGPA, backlogs or placement status.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT COUNT(*) FROM student_records;")
        is_empty = cur.fetchone()[0] == 0

        for rec in _iter_roster_rows(documents_dir):
            if is_empty:
                # ON CONFLICT ... DO NOTHING is valid in both PostgreSQL and SQLite (>= 3.24)
                cur.execute("""
                    INSERT INTO student_records
                    (student_id, name, gender, location, specialization, cgpa, backlogs, internships,
                     tenth_percent, twelfth_percent, placement_status, placed_company)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (student_id) DO NOTHING
                """, (rec["student_id"], rec["name"], rec["gender"], rec["location"], rec["specialization"],
                      rec["cgpa"], rec["backlogs"], rec["internships"], rec["tenth_percent"],
                      rec["twelfth_percent"], rec["placement_status"], rec["placed_company"]))
            else:
                cur.execute("""
                    UPDATE student_records SET
                        gender = CASE WHEN gender IS NULL OR gender = 'Other' THEN ? ELSE gender END,
                        location = CASE WHEN location IS NULL OR location = 'Campus' THEN ? ELSE location END,
                        internships = CASE WHEN internships IS NULL OR internships = 0 THEN ? ELSE internships END,
                        tenth_percent = COALESCE(tenth_percent, ?),
                        twelfth_percent = COALESCE(twelfth_percent, ?)
                    WHERE UPPER(TRIM(student_id)) = UPPER(TRIM(?))
                """, (rec["gender"], rec["location"], rec["internships"], rec["tenth_percent"],
                      rec["twelfth_percent"], rec["student_id"]))
        conn.commit()
    except Exception as e:
        print(f"[AUTH] Student record seeding skipped: {e}")
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        conn.close()


RECYCLE_DAYS = 30  # soft-deleted items can be restored for this long, then they are purged


def _utcnow_text(now=None) -> str:
    import datetime as _dt
    return (now or _dt.datetime.utcnow()).strftime("%Y-%m-%d %H:%M:%S")


def get_all_student_records(include_deleted: bool = False) -> list[dict]:
    """Student records sorted by student_id; records in the recycle bin are left out."""
    conn = get_db_connection()
    cur = conn.cursor()
    where = "" if include_deleted else "WHERE deleted_at IS NULL"
    cur.execute(f"SELECT * FROM student_records {where} ORDER BY student_id ASC;")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_student_record_by_id(student_id: str) -> dict | None:
    """Retrieve verified student record by student_id (case-insensitive). None when deleted."""
    if not student_id:
        return None
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM student_records WHERE LOWER(TRIM(student_id)) = ? AND deleted_at IS NULL LIMIT 1;",
                (student_id.strip().lower(),))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def deleted_student_ids() -> set[str]:
    """Upper-case IDs of students in the recycle bin: hidden from every query and search."""
    try:
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT student_id FROM student_records WHERE deleted_at IS NOT NULL;")
            return {str(r[0]).strip().upper() for r in cur.fetchall() if r[0]}
        finally:
            conn.close()
    except Exception:
        return set()


def upsert_student_record(data: dict) -> bool:
    """Insert or update a student record by student_id (saving a deleted one brings it back)."""
    student_id = str(data.get('student_id', '')).strip().upper()
    if not student_id:
        return False

    name = str(data.get('name', student_id)).strip()
    specialization = str(data.get('specialization', 'Computer Science')).strip()
    try:
        cgpa = round(float(data.get('cgpa', 0.0)), 2)
    except:
        cgpa = 0.0
    try:
        backlogs = int(data.get('backlogs', 0))
    except:
        backlogs = 0
    placement_status = str(data.get('placement_status', 'Eligible')).strip()
    placed_company = str(data.get('placed_company', '')).strip() or None
    if placed_company in ['None', 'nan', '-', '']:
        placed_company = None

    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO student_records (student_id, name, specialization, cgpa, backlogs, placement_status, placed_company, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(student_id) DO UPDATE SET
            name = excluded.name,
            specialization = excluded.specialization,
            cgpa = excluded.cgpa,
            backlogs = excluded.backlogs,
            placement_status = excluded.placement_status,
            placed_company = excluded.placed_company,
            deleted_at = NULL,
            updated_at = CURRENT_TIMESTAMP;
    """, (student_id, name, specialization, cgpa, backlogs, placement_status, placed_company))
    conn.commit()
    conn.close()
    return True


def delete_student_record(student_id: str, now=None) -> bool:
    """Move a student record to the recycle bin (soft delete). Restorable for RECYCLE_DAYS."""
    if not student_id:
        return False
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE student_records SET deleted_at = ? WHERE LOWER(TRIM(student_id)) = ? AND deleted_at IS NULL;",
                (_utcnow_text(now), student_id.strip().lower()))
    deleted = cur.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def restore_student_record(student_id: str) -> bool:
    """Take a student record out of the recycle bin."""
    if not student_id:
        return False
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE student_records SET deleted_at = NULL WHERE LOWER(TRIM(student_id)) = ? AND deleted_at IS NOT NULL;",
                (student_id.strip().lower(),))
    restored = cur.rowcount > 0
    conn.commit()
    conn.close()
    return restored


def get_deleted_student_records() -> list[dict]:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT student_id, name, deleted_at FROM student_records WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC;")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def purge_deleted_student_records(now=None, days: int = RECYCLE_DAYS) -> int:
    """Permanently remove records that have been in the recycle bin longer than `days`."""
    import datetime as _dt
    cutoff = _utcnow_text((now or _dt.datetime.utcnow()) - _dt.timedelta(days=days))
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM student_records WHERE deleted_at IS NOT NULL AND deleted_at < ?;", (cutoff,))
    purged = cur.rowcount
    conn.commit()
    conn.close()
    return purged
