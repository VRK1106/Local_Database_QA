import os 
from pathlib import Path 

BASE_DIR = Path(__file__).resolve().parent.parent 

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / '.env')  # real env vars win over .env
except ImportError:
    pass
DOCUMENTS_DIR = Path(os.environ.get('DOCUMENTS_DIR') or BASE_DIR / 'documents')
VECTOR_DB_DIR = Path(os.environ.get('VECTOR_DB_DIR') or BASE_DIR / 'vector_db')

DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True) 
VECTOR_DB_DIR.mkdir(parents=True, exist_ok=True) 

# Structured records (every CSV/Excel/SQLite table in documents/) live in one SQLite file next to
# the vector index: both are derived from documents/ and rebuilt by `python -m src.ingest --rebuild`.
RECORDS_DB_PATH = Path(os.environ.get('RECORDS_DB_PATH') or VECTOR_DB_DIR / 'records.db')

from urllib.parse import urlparse

# ChromaDB Server / Persistence Configuration
# If CHROMA_SERVER_HOST or CHROMA_SERVER_URL is set, the application connects to a dedicated ChromaDB server over HTTP/HTTPS
CHROMA_SERVER_URL = os.environ.get('CHROMA_SERVER_URL', '').strip()
if CHROMA_SERVER_URL:
    _chroma_parsed = urlparse(CHROMA_SERVER_URL)
    CHROMA_SERVER_HOST = _chroma_parsed.hostname
    CHROMA_SERVER_HTTP_PORT = _chroma_parsed.port or (443 if _chroma_parsed.scheme == 'https' else 8000)
    CHROMA_SERVER_SSL = _chroma_parsed.scheme == 'https'
else:
    _raw_host = os.environ.get('CHROMA_SERVER_HOST', '').strip()
    if _raw_host.startswith(('http://', 'https://')):
        _chroma_parsed = urlparse(_raw_host)
        CHROMA_SERVER_HOST = _chroma_parsed.hostname
        CHROMA_SERVER_HTTP_PORT = _chroma_parsed.port or (443 if _chroma_parsed.scheme == 'https' else 8000)
        CHROMA_SERVER_SSL = _chroma_parsed.scheme == 'https'
    else:
        CHROMA_SERVER_HOST = _raw_host or None
        CHROMA_SERVER_HTTP_PORT = int(os.environ.get('CHROMA_SERVER_HTTP_PORT', 8000))
        CHROMA_SERVER_SSL = os.environ.get('CHROMA_SERVER_SSL', 'false').lower() == 'true'

if CHROMA_SERVER_HOST:
    CHROMA_SERVER_URL = f"{'https' if CHROMA_SERVER_SSL else 'http'}://{CHROMA_SERVER_HOST}:{CHROMA_SERVER_HTTP_PORT}"

CHROMA_SERVER_AUTH_CREDENTIALS = os.environ.get('CHROMA_SERVER_AUTH_CREDENTIALS', None)

CHROMA_DB_PATH = str(VECTOR_DB_DIR) 
CHROMA_COLLECTION = os.environ.get('CHROMA_COLLECTION', 'local_qa_collection')

# Relational Database Configuration (PostgreSQL with SQLite fallback)
DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
USE_POSTGRES = bool(DATABASE_URL and DATABASE_URL.startswith(('postgresql://', 'postgres://')))
AUTH_DB_PATH = Path(os.environ.get('AUTH_DB_PATH') or BASE_DIR / 'auth.db')

# LLM & Embedding Settings
OLLAMA_BASE_URL = os.environ.get('OLLAMA_BASE_URL', 'http://localhost:11434') 
EMBEDDING_MODEL_NAME = os.environ.get('EMBEDDING_MODEL_NAME', 'BAAI/bge-small-en-v1.5')
DEFAULT_OLLAMA_MODEL = os.environ.get('DEFAULT_OLLAMA_MODEL', 'qwen2.5-coder:latest')

# Citation ids in /api/v1/ask sources. A database row is "<table>:<primary key>" (students:STU001);
# a document chunk is "<file>#p<page>#c<chunk>". A SQL aggregate with no key column cites "<table>:*".
RECORD_ID_ROW_FORMAT = "{table}:{key}"
RECORD_ID_TEXT_FORMAT = "{file}#p{page}#c{chunk}"
# Joins the columns of a composite key, e.g. grades:STU001|CS201.
RECORD_KEY_SEPARATOR = "|"

# Optional shared key for /api/v1/*: when set, callers must send it in the X-API-Key header.
# Unset (the default) leaves the API open, as the brief's contract has no authentication.
API_KEY = os.environ.get('API_KEY', '').strip() or None

# Secrets: taken from the environment when set; otherwise generated once and kept in a
# git-ignored local file so sessions and tokens survive restarts. No hard-coded defaults.
SECRETS_FILE = Path(os.environ.get('SECRETS_FILE') or BASE_DIR / 'instance' / 'secrets.json')
_SECRET_NAMES = ('APP_SECRET_KEY', 'ADMIN_TOKEN')


def load_or_create_secrets(path: Path, env=os.environ) -> dict:
    """Return {name: value} for each secret: env value, else stored value, else a new random one."""
    import json
    import secrets as _secrets

    stored = {}
    if path.exists():
        try:
            stored = json.loads(path.read_text(encoding='utf-8')) or {}
        except (OSError, ValueError) as e:
            raise RuntimeError(f"Secrets file {path} is unreadable; fix or delete it: {e}") from e

    values, generated = {}, []
    for name in _SECRET_NAMES:
        value = (env.get(name) or '').strip() or stored.get(name)
        if not value:
            value = _secrets.token_urlsafe(32)
            stored[name] = value
            generated.append(name)
        values[name] = value

    if generated:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(stored, indent=2), encoding='utf-8')
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        if 'ADMIN_TOKEN' in generated:
            print(f"[CONFIG] Generated ADMIN_TOKEN (shown once, stored in {path}): {values['ADMIN_TOKEN']}")
    return values


_secrets_values = load_or_create_secrets(SECRETS_FILE)
APP_SECRET_KEY = _secrets_values['APP_SECRET_KEY']
ADMIN_TOKEN = _secrets_values['ADMIN_TOKEN']

# Student profile field map (label + order + hidden keys)
STUDENT_FIELDS: list[dict] = [
    {"key": "student_id", "aliases": ("student_id", "usn", "roll_no", "roll_number"), "label": "Roll no", "order": 1, "hidden": False},
    {"key": "name", "aliases": ("name", "full_name", "student_name"), "label": "Name", "order": 2, "hidden": False},
    {"key": "specialization", "aliases": ("specialization", "department", "Department", "Branch", "branch"), "label": "Department", "order": 3, "hidden": False},
    {"key": "batch", "aliases": ("batch", "graduation_year", "year"), "label": "Batch", "order": 4, "hidden": False},
    {"key": "cgpa", "aliases": ("cgpa", "CGPA"), "label": "CGPA", "order": 5, "hidden": False},
    {"key": "backlogs", "aliases": ("backlogs", "Backlogs", "active_backlogs"), "label": "Active backlogs", "order": 6, "hidden": False},
    {"key": "tenth_mark", "aliases": ("tenth_mark", "10th_mark", "marks_10th", "tenth_pct"), "label": "10th mark", "order": 7, "hidden": False},
    {"key": "twelfth_mark", "aliases": ("twelfth_mark", "12th_mark", "marks_12th", "twelfth_pct"), "label": "12th mark", "order": 8, "hidden": False},
    {"key": "attendance", "aliases": ("attendance", "attendance_pct"), "label": "Attendance", "order": 9, "hidden": False},
    {"key": "placement_status", "aliases": ("placement_status", "placed_company", "Placed_Company"), "label": "Placement status", "order": 10, "hidden": False},
    {"key": "id", "aliases": ("id",), "label": "ID", "order": 99, "hidden": True},
    {"key": "updated_at", "aliases": ("updated_at",), "label": "Updated", "order": 100, "hidden": True},
    {"key": "deleted_at", "aliases": ("deleted_at",), "label": "Deleted", "order": 101, "hidden": True},
]


def format_student_fields(record: dict | None) -> list[dict]:
    """Return the 10 ordered student profile fields for display, never raw/internal columns."""
    rec = record or {}
    items = []
    for spec in sorted((f for f in STUDENT_FIELDS if not f.get("hidden")), key=lambda f: f["order"]):
        raw = None
        for alias in spec["aliases"]:
            val = rec.get(alias)
            if val is not None and str(val).strip() != "":
                raw = val
                break

        if spec["key"] == "placement_status":
            company = (rec.get("placed_company") or "").strip()
            status_val = (rec.get("placement_status") or "").strip()
            if company and company.lower() not in ("eligible", "not placed", "not placed yet", "none"):
                display = f"Placed at {company}"
            elif status_val.lower().startswith("placed at "):
                display = status_val
            elif status_val.lower() == "placed":
                display = "Placed"
            else:
                display = "Not placed yet"
        elif raw is None:
            display = "Not added"
        elif spec["key"] == "cgpa":
            try:
                display = f"{float(raw):.1f}"
            except (TypeError, ValueError):
                display = str(raw)
        elif spec["key"] == "attendance":
            try:
                display = f"{round(float(raw))}%"
            except (TypeError, ValueError):
                display = str(raw)
        else:
            display = str(raw)

        items.append({
            "key": spec["key"],
            "label": spec["label"],
            "value": display,
            "missing": display == "Not added",
        })
    return items
