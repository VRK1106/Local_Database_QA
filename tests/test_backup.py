"""Backup core (phase 3). Every test uses temp folders; nothing touches real data or backups/."""
import datetime as dt
import json
import re
import sqlite3
import zipfile

import pytest

import app as app_module
from src import backup, devtools
from src.auth import create_developer_account, get_db_connection, get_user_by_username, init_auth_db

DEV = ("dev_admin", "DeveloperPass@1234")


def make_data(root):
    """A small copy of the app's data: auth.db, documents/ (with a planted secret), vector_db/."""
    auth = root / "live" / "auth.db"
    auth.parent.mkdir(parents=True)
    conn = sqlite3.connect(auth)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
    conn.executemany("INSERT INTO users (username) VALUES (?)", [("alpha",), ("beta",)])
    conn.commit()
    conn.close()
    docs = root / "live" / "documents"
    (docs / "sub").mkdir(parents=True)
    (docs / "policy.txt").write_text("Attendance must be 75%.", encoding="utf-8")
    (docs / "sub" / "drives.csv").write_text("company,ctc\nApex,12\n", encoding="utf-8")
    (docs / "secrets.json").write_text('{"APP_SECRET_KEY": "do-not-copy"}', encoding="utf-8")
    (docs / ".env").write_text("API_KEY=do-not-copy", encoding="utf-8")
    vec = root / "live" / "vector_db"
    (vec / "seg-1").mkdir(parents=True)
    (vec / "seg-1" / "data_level0.bin").write_bytes(b"\x01\x02\x03" * 100)
    c = sqlite3.connect(vec / "chroma.sqlite3")
    c.execute("CREATE TABLE embeddings (id INTEGER PRIMARY KEY, doc TEXT)")
    c.execute("INSERT INTO embeddings (doc) VALUES ('policy.txt')")
    c.commit()
    c.close()
    return {"auth.db": auth, "documents": docs, "vector_db": vec}


@pytest.fixture
def data(tmp_path):
    return make_data(tmp_path), tmp_path / "backups"


def usernames(auth):
    conn = sqlite3.connect(auth)
    try:
        return [r[0] for r in conn.execute("SELECT username FROM users ORDER BY id")]
    finally:
        conn.close()


class TestCreate:
    def test_zip_manifest_and_hashes(self, data):
        targets, out = data
        info = backup.create_backup("manual check", "dev_admin", targets=targets, directory=out,
                                    now=dt.datetime(2026, 12, 16, 9, 5))
        zip_path = out / info["name"]
        assert info["name"] == "2026-12-16_0905_manual-check.zip"
        assert zip_path.is_file()
        side = (out / (info["name"] + ".sha256")).read_text(encoding="utf-8").split()[0]
        assert side == backup.sha256_file(zip_path) == info["sha256"]
        with zipfile.ZipFile(zip_path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["who"] == "dev_admin" and manifest["reason"] == "manual check"
            assert manifest["created_at"] == "2026-12-16T09:05:00"
            paths = {f["path"] for f in manifest["files"]}
            assert {"auth.db", "documents/policy.txt", "documents/sub/drives.csv",
                    "vector_db/chroma.sqlite3", "vector_db/seg-1/data_level0.bin"} <= paths
            import hashlib
            for f in manifest["files"]:
                assert hashlib.sha256(zf.read(f["path"])).hexdigest() == f["sha256"]
        assert backup.verify_backup(zip_path) == (True, [])

    def test_secrets_excluded(self, data):
        targets, out = data
        info = backup.create_backup("x", "dev", targets=targets, directory=out)
        with zipfile.ZipFile(out / info["name"]) as zf:
            names = zf.namelist()
            assert not any(n.endswith(("secrets.json", ".env")) for n in names)
            assert all(b"do-not-copy" not in zf.read(n) for n in names)

    def test_default_targets_never_include_instance(self):
        roots = [str(p) for p in backup.default_targets().values()]
        assert not any("instance" in r or r.endswith("secrets.json") for r in roots)

    def test_sqlite_copied_consistently(self, data):
        targets, out = data
        writer = sqlite3.connect(targets["auth.db"])
        writer.execute("INSERT INTO users (username) VALUES ('gamma')")
        writer.commit()  # committed rows must be in the copy even while the connection is open
        info = backup.create_backup("live", "dev", targets=targets, directory=out)
        writer.close()
        with zipfile.ZipFile(out / info["name"]) as zf, open(out / "copy.db", "wb") as f:
            f.write(zf.read("auth.db"))
        assert usernames(out / "copy.db") == ["alpha", "beta", "gamma"]

    def test_reason_is_sanitized_and_same_minute_does_not_clash(self, data):
        targets, out = data
        now = dt.datetime(2026, 12, 16, 10, 0)
        a = backup.create_backup("../../etc/passwd now!", "dev", targets=targets, directory=out, now=now)
        b = backup.create_backup("../../etc/passwd now!", "dev", targets=targets, directory=out, now=now)
        assert re.fullmatch(r"2026-12-16_1000_etc-passwd-now\.zip", a["name"])
        assert b["name"] == "2026-12-16_1000_etc-passwd-now_2.zip"
        assert all(p.parent == out for p in out.iterdir())

    def test_prune_keeps_last_10(self, data):
        targets, out = data
        names = [backup.create_backup("r", "dev", targets=targets, directory=out,
                                      now=dt.datetime(2026, 12, 1, 8, 0) + dt.timedelta(minutes=i))["name"]
                 for i in range(12)]
        left = sorted(p.name for p in out.glob("*.zip"))
        assert len(left) == 10 and left == sorted(names[2:])
        assert len(list(out.glob("*.sha256"))) == 10

    def test_list_backups(self, data):
        targets, out = data
        backup.create_backup("first", "dev_admin", targets=targets, directory=out, now=dt.datetime(2026, 1, 1, 1, 1))
        backup.create_backup("second", "dev_admin", targets=targets, directory=out, now=dt.datetime(2026, 1, 1, 1, 2))
        rows = backup.list_backups(out)
        assert [r["reason"] for r in rows] == ["second", "first"]
        assert all(r["hash_ok"] and r["who"] == "dev_admin" and r["size"] > 0 for r in rows)

    def test_failure_raises(self, data, tmp_path):
        targets, _ = data
        blocker = tmp_path / "blocker"
        blocker.write_text("a file where the backup folder should be", encoding="utf-8")
        with pytest.raises(backup.BackupError):
            backup.create_backup("x", "dev", targets=targets, directory=blocker / "sub")


class TestRestore:
    def test_round_trip(self, data):
        targets, out = data
        good = backup.create_backup("before change", "dev", targets=targets, directory=out,
                                    now=dt.datetime(2026, 12, 16, 9, 0))
        # Change everything
        conn = sqlite3.connect(targets["auth.db"])
        conn.execute("DELETE FROM users")
        conn.execute("INSERT INTO users (username) VALUES ('intruder')")
        conn.commit()
        conn.close()
        (targets["documents"] / "policy.txt").write_text("changed", encoding="utf-8")
        (targets["documents"] / "new.txt").write_text("new", encoding="utf-8")
        (targets["documents"] / "sub" / "drives.csv").unlink()
        (targets["vector_db"] / "seg-1" / "data_level0.bin").write_bytes(b"broken")

        result = backup.restore(out / good["name"], "dev", "undo test change", targets=targets, directory=out)

        assert usernames(targets["auth.db"]) == ["alpha", "beta"]
        assert (targets["documents"] / "policy.txt").read_text(encoding="utf-8") == "Attendance must be 75%."
        assert (targets["documents"] / "sub" / "drives.csv").exists()
        assert not (targets["documents"] / "new.txt").exists()
        assert (targets["vector_db"] / "seg-1" / "data_level0.bin").read_bytes() == b"\x01\x02\x03" * 100
        # The state before the restore was saved first
        safety = out / result["safety_backup"]
        assert safety.is_file() and "pre-restore" in result["safety_backup"]
        with zipfile.ZipFile(safety) as zf:
            assert zf.read("documents/new.txt") == b"new"
        assert not any(p.name.startswith(".documents-old-") for p in targets["documents"].parent.iterdir())

    def test_corrupt_zip_refused(self, data):
        targets, out = data
        info = backup.create_backup("good", "dev", targets=targets, directory=out)
        zip_path = out / info["name"]
        raw = bytearray(zip_path.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        zip_path.write_bytes(bytes(raw))
        (targets["documents"] / "policy.txt").write_text("current", encoding="utf-8")
        before = sorted(p.name for p in out.iterdir())
        with pytest.raises(backup.BackupError):
            backup.restore(zip_path, "dev", "should fail", targets=targets, directory=out)
        assert (targets["documents"] / "policy.txt").read_text(encoding="utf-8") == "current"
        assert sorted(p.name for p in out.iterdir()) == before  # no safety backup either

    def test_tampered_member_refused_even_with_new_sidecar(self, data):
        targets, out = data
        info = backup.create_backup("good", "dev", targets=targets, directory=out)
        zip_path = out / info["name"]
        tampered = out / "t.zip"
        with zipfile.ZipFile(zip_path) as src, zipfile.ZipFile(tampered, "w") as dst:
            for name in src.namelist():
                data_bytes = b"evil" if name == "documents/policy.txt" else src.read(name)
                dst.writestr(name, data_bytes)
        tampered.replace(zip_path)
        (out / (info["name"] + ".sha256")).write_text(backup.sha256_file(zip_path), encoding="utf-8")
        ok, problems = backup.verify_backup(zip_path)
        assert not ok and any("policy.txt" in p for p in problems)
        with pytest.raises(backup.BackupError):
            backup.restore(zip_path, "dev", "x", targets=targets, directory=out)

    def test_failed_swap_names_safety_backup_and_index_goes_first(self, data, monkeypatch):
        targets, out = data
        good = backup.create_backup("good", "dev", targets=targets, directory=out)
        calls = []
        real_swap = backup._swap_dir

        def flaky(live, staged):
            calls.append(live.name)
            if live.name == "documents":
                raise PermissionError("file in use")
            return real_swap(live, staged)

        monkeypatch.setattr(backup, "_swap_dir", flaky)
        with pytest.raises(backup.BackupError) as err:
            backup.restore(out / good["name"], "dev", "swap failure test", targets=targets, directory=out)
        assert calls[0] == "vector_db"
        assert "pre-restore" in str(err.value) and "restore that backup to undo" in str(err.value)

    def test_find_backup_rejects_paths(self, data):
        _, out = data
        out.mkdir()
        for bad in ("../auth.db", "..\\x.zip", "/etc/x.zip", "x.txt", ""):
            with pytest.raises(backup.BackupError):
                backup.find_backup(bad, out)


class TestDaily:
    def test_once_per_day(self, data):
        targets, out = data
        today = dt.date(2026, 12, 16)
        first = backup.daily_backup(out, today, targets=targets, now=dt.datetime(2026, 12, 16, 8, 0))
        assert first and first["reason"] == "daily"
        assert backup.daily_backup(out, today, targets=targets) is None
        assert len(list(out.glob("*.zip"))) == 1

    def test_app_import_wrote_no_backup(self):
        assert backup.backup_dir().name == "backups" and "ldqa-tests-" in str(backup.backup_dir())


# -------------------------------------------------------------------------
# Auto backups before reset and re-index
# -------------------------------------------------------------------------

@pytest.fixture
def dev_client(tmp_path, monkeypatch):
    init_auth_db()
    if not get_user_by_username("dev_admin"):
        create_developer_account("dev_admin", "DeveloperPass@1234")
    conn = get_db_connection()
    conn.execute("UPDATE users SET role = 'developer', active = 1, must_change_password = 0 WHERE username = 'dev_admin'")
    conn.commit()
    conn.close()
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "keep.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(app_module, "DOCUMENTS_DIR", docs)  # the reset route must never see real documents/
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as c:
        c.post("/login", data={"username": DEV[0], "password": DEV[1]})
        yield c, docs


RESET = {"password": DEV[1], "confirm": "RESET", "reason": "Testing the backup before reset"}


def test_backup_runs_before_reset(dev_client, monkeypatch):
    client, docs = dev_client
    order = []
    monkeypatch.setattr(app_module.backup, "create_backup",
                        lambda reason, who, **kw: order.append(("backup", reason, who)) or {"name": "b.zip"})
    monkeypatch.setattr(app_module, "reset_collection", lambda: order.append(("reset",)))
    res = client.post("/dev/reset_db", json=RESET)
    assert res.status_code == 200 and res.get_json()["backup"] == "b.zip"
    assert order[0][0] == "backup" and order[0][1].startswith("pre-reset") and order[0][2] == "dev_admin"
    assert order[1] == ("reset",)
    assert not any(docs.iterdir())


def test_reset_aborted_when_backup_fails(dev_client, monkeypatch):
    client, docs = dev_client
    calls = []

    def fail(*a, **kw):
        raise backup.BackupError("disk full")

    monkeypatch.setattr(app_module.backup, "create_backup", fail)
    monkeypatch.setattr(app_module, "reset_collection", lambda: calls.append("reset"))
    res = client.post("/dev/reset_db", json=RESET)
    assert res.status_code == 500 and calls == []
    assert (docs / "keep.txt").exists()


def test_backup_runs_before_reindex(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(backup, "create_backup", lambda reason, who, **kw: order.append(("backup", reason)) or {"name": "r.zip"})
    import src.ingest
    monkeypatch.setattr(src.ingest, "sync_documents", lambda *a, **kw: order.append(("sync",)))
    out = devtools.reindex(lambda _: None, tmp_path, "dev_admin")
    assert order == [("backup", "pre-reindex"), ("sync",)] and out["backup"] == "r.zip"


def test_reindex_stopped_when_backup_fails(monkeypatch, tmp_path):
    calls = []

    def fail(*a, **kw):
        raise backup.BackupError("no space")

    monkeypatch.setattr(backup, "create_backup", fail)
    import src.ingest
    monkeypatch.setattr(src.ingest, "sync_documents", lambda *a, **kw: calls.append("sync"))
    with pytest.raises(backup.BackupError):
        devtools.reindex(lambda _: None, tmp_path, "dev_admin")
    assert calls == []
