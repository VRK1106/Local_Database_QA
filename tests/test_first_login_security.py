"""Generated secrets and the forced password change for the bootstrap admin."""
import sqlite3

import pytest
from werkzeug.security import generate_password_hash

import src.auth as auth
from src.config import load_or_create_secrets
from app import app


# ---------------------------------------------------------------- secrets

def test_secrets_generated_persisted_and_reused(tmp_path, capsys):
    path = tmp_path / "instance" / "secrets.json"
    first = load_or_create_secrets(path, env={})
    assert len(first["APP_SECRET_KEY"]) >= 32 and len(first["ADMIN_TOKEN"]) >= 32
    assert first["APP_SECRET_KEY"] != first["ADMIN_TOKEN"]
    assert path.exists()
    assert first["ADMIN_TOKEN"] in capsys.readouterr().out  # printed once on creation

    second = load_or_create_secrets(path, env={})
    assert second == first  # survives restart
    assert first["ADMIN_TOKEN"] not in capsys.readouterr().out  # not printed again


def test_env_secrets_win_and_are_not_written(tmp_path):
    path = tmp_path / "secrets.json"
    vals = load_or_create_secrets(path, env={"APP_SECRET_KEY": "k" * 40, "ADMIN_TOKEN": "t" * 40})
    assert vals == {"APP_SECRET_KEY": "k" * 40, "ADMIN_TOKEN": "t" * 40}
    assert not path.exists()


def test_no_hardcoded_secret_defaults():
    import src.config as cfg
    assert cfg.APP_SECRET_KEY not in ("local-database-qa-system-fallback-key-2026", "")
    assert cfg.ADMIN_TOKEN not in ("admin-secret-12345", "")


# ---------------------------------------------------------------- bootstrap admin seed

def _admin_flag(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT must_change_password FROM users WHERE username='admin'").fetchone()[0]
    finally:
        conn.close()


def test_fresh_db_seeds_admin_with_forced_change(tmp_path, monkeypatch):
    db = tmp_path / "auth.db"
    monkeypatch.setattr(auth, "AUTH_DB_PATH", db)
    auth.init_auth_db()
    assert _admin_flag(db) == 1


def test_existing_admin_on_default_password_gets_flagged(tmp_path, monkeypatch):
    db = tmp_path / "auth.db"
    monkeypatch.setattr(auth, "AUTH_DB_PATH", db)
    auth.init_auth_db()
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET must_change_password = 0 WHERE username='admin'")
    conn.commit()
    conn.close()
    auth.init_auth_db()  # simulates restart of an older install
    assert _admin_flag(db) == 1


def test_existing_admin_with_own_password_not_flagged(tmp_path, monkeypatch):
    db = tmp_path / "auth.db"
    monkeypatch.setattr(auth, "AUTH_DB_PATH", db)
    auth.init_auth_db()
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET must_change_password = 0, password_hash = ? WHERE username='admin'",
                 (generate_password_hash("Own-Strong-Pass-1"),))
    conn.commit()
    conn.close()
    auth.init_auth_db()
    assert _admin_flag(db) == 0


# ---------------------------------------------------------------- password-change gate

GATED_USER = "gate_officer"
TEMP_PW = "TempPass@123"
NEW_PW = "NewStrongPass@456"


@pytest.fixture
def gated_client():
    """A placement officer who must change their password (like a fresh bootstrap admin)."""
    conn = auth.get_db_connection()
    conn.execute("DELETE FROM users WHERE username = ?", (GATED_USER,))
    conn.commit()
    conn.close()
    auth.create_user(GATED_USER, TEMP_PW, "placement", must_change_password=True)
    app.config["TESTING"] = True
    with app.test_client() as c:
        c.get("/logout")
        c.post("/login", data={"username": GATED_USER, "password": TEMP_PW})
        yield c


def test_api_blocked_with_403_json_until_password_changed(gated_client):
    res = gated_client.get("/api/system/memory")
    assert res.status_code == 403
    assert res.get_json()["error"] == "password_change_required"

    res = gated_client.post("/api/stream_query", json={"query": "hi"})
    assert res.status_code == 403
    assert res.get_json()["error"] == "password_change_required"


def test_pages_redirect_to_change_form_and_form_renders(gated_client):
    res = gated_client.get("/documents")
    assert res.status_code == 302
    assert "/change_password" in res.headers["Location"]

    res = gated_client.get("/change_password")
    assert res.status_code == 200
    assert b"new_password" in res.data


def test_health_stays_open_while_gated(gated_client):
    assert gated_client.get("/health").status_code == 200


def test_access_restored_after_password_change(gated_client):
    res = gated_client.post("/change_password", data={
        "current_password": TEMP_PW, "new_password": NEW_PW, "confirm_password": NEW_PW,
    })
    assert res.status_code == 302
    assert gated_client.get("/documents").status_code == 200
    # API now answers on normal RBAC (placement lacks system.config), no longer on the gate
    res = gated_client.get("/api/system/memory")
    assert res.get_json().get("error") != "password_change_required"
