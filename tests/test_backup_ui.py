"""Developer backup page (phase 4): list, create, restore with password + RESTORE + reason,
audit rows, and no route that hands out zip bytes. Data and backups live in temp folders."""
import sqlite3

import pytest

from app import app
from src import backup
from src.auth import (
    create_developer_account,
    create_user,
    get_db_connection,
    get_user_by_username,
    init_auth_db,
)
from tests.test_backup import make_data, usernames

DEV = ("dev_admin", "DeveloperPass@1234")
OFFICER = ("admin", "admin123")
STUDENT = ("stu001", "Password@123")


@pytest.fixture(scope="module", autouse=True)
def accounts():
    init_auth_db()
    if not get_user_by_username("admin"):
        create_user("admin", "admin123", "placement")
    if not get_user_by_username("stu001"):
        create_user("stu001", "Password@123", "student", student_id="STU001")
    if not get_user_by_username("dev_admin"):
        create_developer_account("dev_admin", "DeveloperPass@1234")
    conn = get_db_connection()
    conn.execute("UPDATE users SET role = 'developer', active = 1 WHERE username = 'dev_admin'")
    conn.execute("UPDATE users SET must_change_password = 0, active = 1 WHERE username IN ('admin', 'stu001', 'dev_admin')")
    conn.commit()
    conn.close()


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Backups and the data they cover both in temp folders."""
    targets = make_data(tmp_path)
    out = tmp_path / "backups"
    monkeypatch.setenv("BACKUP_DIR", str(out))
    monkeypatch.setattr(backup, "default_targets", lambda: targets)
    return targets, out


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def login(client, who):
    client.get("/logout")
    client.post("/login", data={"username": who[0], "password": who[1]})
    return client


def audit_rows(action):
    conn = get_db_connection()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT action, detail, status, actor_username FROM audit_logs WHERE action = ? ORDER BY id", (action,))]
    finally:
        conn.close()


def restore_form(backup_name, **over):
    form = {"name": backup_name, "password": DEV[1], "confirm": "RESTORE", "reason": "Roll back a bad import"}
    form.update(over)
    return form


class TestListAndCreate:
    def test_list_shows_backups(self, client, store):
        targets, out = store
        info = backup.create_backup("nightly check", "dev_admin", targets=targets, directory=out)
        page = login(client, DEV).get("/dev/backups").get_data(as_text=True)
        assert info["name"] in page and "nightly check" in page and "dev_admin" in page and ">OK<" in page

    def test_bad_hash_flagged(self, client, store):
        targets, out = store
        info = backup.create_backup("x", "dev_admin", targets=targets, directory=out)
        (out / info["name"]).write_bytes(b"not a zip")
        page = login(client, DEV).get("/dev/backups").get_data(as_text=True)
        assert "FAILED" in page

    def test_backup_now(self, client, store):
        _, out = store
        before = len(audit_rows("backup.create"))
        login(client, DEV).post("/dev/backups/create", data={"reason": "before demo"})
        zips = list(out.glob("*.zip"))
        assert len(zips) == 1 and "before-demo" in zips[0].name
        rows = audit_rows("backup.create")
        assert len(rows) == before + 1 and rows[-1]["status"] == "success" and zips[0].name in rows[-1]["detail"]


class TestRestore:
    @pytest.fixture
    def changed(self, store):
        targets, out = store
        info = backup.create_backup("good state", "dev_admin", targets=targets, directory=out)
        conn = sqlite3.connect(targets["auth.db"])
        conn.execute("UPDATE users SET username = 'changed'")
        conn.commit()
        conn.close()
        return targets, out, info["name"]

    @pytest.mark.parametrize("bad", [{"password": "wrong-pass"}, {"confirm": "restore"}, {"confirm": ""},
                                     {"reason": "short"}, {"name": "../auth.db"}, {"name": "missing.zip"}])
    def test_refused(self, client, changed, bad):
        targets, out, name = changed
        before_zips = sorted(p.name for p in out.glob("*.zip"))
        before = len(audit_rows("backup.restore_rejected"))
        page = login(client, DEV).post("/dev/backups/restore", data=restore_form(name, **bad),
                                       follow_redirects=True).get_data(as_text=True)
        assert "Nothing was restored" in page or "Restore refused" in page
        assert usernames(targets["auth.db"]) == ["changed", "changed"]
        assert sorted(p.name for p in out.glob("*.zip")) == before_zips
        assert len(audit_rows("backup.restore_rejected")) == before + 1

    def test_restore_brings_data_back_and_is_audited(self, client, changed):
        targets, out, name = changed
        page = login(client, DEV).post("/dev/backups/restore", data=restore_form(name),
                                       follow_redirects=True).get_data(as_text=True)
        assert f"Restored {name}" in page
        assert usernames(targets["auth.db"]) == ["alpha", "beta"]
        row = audit_rows("backup.restore")[-1]
        assert row["status"] == "success" and name in row["detail"] and "Roll back a bad import" in row["detail"]
        assert row["actor_username"] == "dev_admin"
        assert any("pre-restore" in p.name for p in out.glob("*.zip"))

    def test_corrupt_backup_refused(self, client, changed):
        targets, out, name = changed
        raw = bytearray((out / name).read_bytes())
        raw[-40] ^= 0xFF
        (out / name).write_bytes(bytes(raw))
        page = login(client, DEV).post("/dev/backups/restore", data=restore_form(name),
                                       follow_redirects=True).get_data(as_text=True)
        assert "Restore refused" in page
        assert usernames(targets["auth.db"]) == ["changed", "changed"]


class TestNoZipBytes:
    def test_no_route_serves_backups(self):
        for rule in app.url_map.iter_rules():
            if "backup" in rule.rule and "GET" in rule.methods:
                assert rule.rule == "/dev/backups", rule.rule

    @pytest.mark.parametrize("who", [DEV, OFFICER])
    def test_guessed_urls_fail(self, client, store, who):
        targets, out = store
        info = backup.create_backup("x", "dev_admin", targets=targets, directory=out)
        login(client, who)
        for url in (f"/dev/backups/{info['name']}", f"/backups/{info['name']}", f"/static/../backups/{info['name']}",
                    f"/documents/view/../backups/{info['name']}", f"/dev/backups?download={info['name']}"):
            res = client.get(url)
            assert not (res.status_code == 200 and res.data[:2] == b"PK"), url
            assert res.mimetype != "application/zip", url


class TestOthersRefused:
    @pytest.mark.parametrize("who", [OFFICER, STUDENT])
    def test_denied(self, client, store, who):
        targets, out = store
        info = backup.create_backup("x", "dev_admin", targets=targets, directory=out)
        login(client, who)
        assert client.get("/dev/backups").status_code in (302, 403)
        assert client.post("/dev/backups/create").status_code in (302, 403)
        res = client.post("/dev/backups/restore", data={**restore_form(info["name"]), "password": who[1]})
        assert res.status_code in (302, 403)
        assert len(list(out.glob("*.zip"))) == 1
        assert usernames(targets["auth.db"]) == ["alpha", "beta"]

    def test_view_as_placement_denied(self, client, store):
        login(client, DEV)
        client.post("/dev/view_as", data={"role": "placement"})
        assert client.get("/dev/backups").status_code in (302, 403)
        client.get("/dev/view_as/stop")
