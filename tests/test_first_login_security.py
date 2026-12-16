"""Generated secrets and the forced password change for the seeded demo accounts."""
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


# ---------------------------------------------------------------- seeded demo accounts

SEEDED = [(u, pw) for u, pw, _role, _sid in auth.SEEDED_ACCOUNTS]


def test_all_three_demo_accounts_are_seeded():
    assert {u for u, _ in SEEDED} == {"admin", "stu001", "dev_admin"}


def _flag(db_path, username):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT must_change_password FROM users WHERE username=?", (username,)).fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize("username,password", SEEDED)
def test_fresh_db_seeds_account_with_forced_change(tmp_path, monkeypatch, username, password):
    db = tmp_path / "auth.db"
    monkeypatch.setattr(auth, "AUTH_DB_PATH", db)
    auth.init_auth_db()
    assert _flag(db, username) == 1


@pytest.mark.parametrize("username,password", SEEDED)
def test_existing_account_on_default_password_gets_flagged(tmp_path, monkeypatch, username, password):
    db = tmp_path / "auth.db"
    monkeypatch.setattr(auth, "AUTH_DB_PATH", db)
    auth.init_auth_db()
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET must_change_password = 0 WHERE username=?", (username,))
    conn.commit()
    conn.close()
    auth.init_auth_db()  # simulates restart of an older install
    assert _flag(db, username) == 1


@pytest.mark.parametrize("username,password", SEEDED)
def test_existing_account_with_own_password_not_flagged(tmp_path, monkeypatch, username, password):
    db = tmp_path / "auth.db"
    monkeypatch.setattr(auth, "AUTH_DB_PATH", db)
    auth.init_auth_db()
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET must_change_password = 0, password_hash = ? WHERE username=?",
                 (generate_password_hash("Own-Strong-Pass-1"), username))
    conn.commit()
    conn.close()
    auth.init_auth_db()
    assert _flag(db, username) == 0


@pytest.mark.parametrize("username,password", [p for p in SEEDED if p[0] != "admin"])
def test_flagged_account_still_logs_in_with_old_password(username, password):
    """Flagging never locks anyone out: the old password signs in and leads to the change form."""
    conn = auth.get_db_connection()
    row = conn.execute("SELECT password_hash, must_change_password FROM users WHERE username=?",
                       (username,)).fetchone()
    conn.execute("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE username=?",
                 (generate_password_hash(password), username))
    conn.commit()
    conn.close()
    try:
        app.config["TESTING"] = True
        with app.test_client() as c:
            c.get("/logout")
            res = c.post("/login", data={"username": username, "password": password})
            assert res.status_code == 302
            res = c.get("/profile")
            assert res.status_code == 302 and "/change_password" in res.headers["Location"]
    finally:
        conn = auth.get_db_connection()  # put the row back for other test modules
        conn.execute("UPDATE users SET password_hash = ?, must_change_password = ? WHERE username=?",
                     (row[0], row[1], username))
        conn.commit()
        conn.close()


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
