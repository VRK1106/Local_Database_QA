"""Shared pytest setup.

Runs before any test module imports the app, so every test session uses a
throwaway auth DB and vector index instead of the developer's local data.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="ldqa-tests-"))
os.environ["AUTH_DB_PATH"] = str(_TMP / "auth.db")
os.environ["VECTOR_DB_DIR"] = str(_TMP / "vector_db")
os.environ["RECORDS_DB_PATH"] = str(_TMP / "records.db")
os.environ["SECRETS_FILE"] = str(_TMP / "secrets.json")
os.environ["BACKUP_DIR"] = str(_TMP / "backups")  # never the real backups/
os.environ["DAILY_BACKUP"] = "0"  # no backup on app import
os.environ["WARMUP"] = "0"  # no background model loading during tests
os.environ["DATABASE_URL"] = ""  # always SQLite in tests, even if .env points at Postgres
os.environ.setdefault("MPLCONFIGDIR", str(_TMP / "mplconfig"))
