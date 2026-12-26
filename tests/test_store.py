import os
import sqlite3
import stat

import pytest

from ciscostm.store import MIGRATIONS, Store, StoreError
from ciscostm.trunks import Trunks


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "cisco-stm.db")
    yield s
    s.close()


def test_a_new_database_has_the_tables_of_every_migration(store):
    db = store._db
    assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) == 2
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    assert "trunk" in tables
    assert not set(tables) & {"last_login", "login_failure", "setup_code"}  # the login is cisco-apps'
    generic = ("meta", "secret", "setting", "shared")
    assert {name: [r[1] for r in db.execute(f"PRAGMA table_info({name})")] for name in generic} == {
        "meta": ["key", "value"],
        "secret": ["name", "value", "set_at", "set_by"],
        "setting": ["key", "value", "set_at", "set_by"],
        "shared": ["id", "settings"],
    }
    assert store.data_version() == 0


def test_only_the_writes_the_service_reloads_bump_the_version(store):
    """Settings and passwords are read when needed: they never bump data_version."""
    store.set_settings({"sip.provider_port": 5160}, by="bjones", secrets={"trunk.1.password": "pw"})
    store.set_secret("trunk.1.password", "pw2")
    store.keep_shared_settings("{}")
    assert store.data_version() == 0
    with store._write():
        pass
    assert store.data_version() == 1


def test_reopen_keeps_data(tmp_path):
    path = tmp_path / "cisco-stm.db"
    s = Store(path)
    s.set_settings({"sip.provider_port": 5160}, secrets={"trunk.1.password": "pw"})
    s.close()
    s = Store(path)
    assert s.settings() == {"sip.provider_port": 5160} and s.secret("trunk.1.password") == "pw"
    s.close()


def test_failed_write_changes_nothing(store):
    store.set_settings({"sip.external_address": "a.example.test"})
    with pytest.raises(StoreError, match="cannot be empty"):
        store.set_settings({"sip.external_address": "b.example.test", "sip.provider_port": 5160},
                           secrets={"trunk.1.password": ""})
    assert store.settings() == {"sip.external_address": "a.example.test"} and store.secret("trunk.1.password") is None


def test_a_setting_written_by_hand_is_given_as_it_is(store):
    """A null is a setting not set; a text that is not JSON is left to config.py, and the page can replace it."""
    with store._write() as db:
        db.executemany("INSERT INTO setting (key, value, set_at, set_by) VALUES (?, ?, '', NULL)",
                       [("a.nothing", "null"), ("a.text", "not JSON"), ("a.number", "5")])
    assert store.settings() == {"a.text": "not JSON", "a.number": 5}


def test_the_shared_settings_are_one_row_replaced_each_time(store):
    assert store.shared_settings() is None
    store.keep_shared_settings('{"version": 1}')
    store.keep_shared_settings('{"version": 2}')
    assert store.shared_settings() == '{"version": 2}'


def test_a_database_of_version_0_1_keeps_everything_but_the_login(tmp_path):
    """Migration 2, on a database as Cisco STM 0.1 left it: its login, its CUCM settings and its administrators go, with the
    password of its CUCM account; the trunks, their passwords and the SIP settings stay."""
    path = tmp_path / "cisco-stm.db"
    db = sqlite3.connect(path)
    db.executescript(MIGRATIONS[0])
    db.execute("PRAGMA user_version = 1")
    at = "2026-12-01T00:00:00+00:00"
    db.executemany("INSERT INTO setting (key, value, set_at, set_by) VALUES (?, ?, ?, 'bjones')", [
        (key, value, at) for key, value in (
            ("cucm.publisher", '"cucm-pub.example.test"'), ("cucm.ca_pem", '"pem"'), ("web.timezone", '"Europe/Paris"'),
            ("web.admin_groups", '["G"]'), ("web.admin_users", '["x"]'), ("web.admin_refresh_seconds", "120"),
            ("sip.provider_port", "5160"), ("sip.cucm_nodes", '["192.0.2.11"]'))])
    db.executemany("INSERT INTO secret (name, value, set_at, set_by) VALUES (?, ?, ?, 'bjones')",
                   [("cucm_password", "Axl-Pa55word!", at), ("trunk.1.password", "Pr0vider", at)])
    db.execute("INSERT INTO trunk (name, cucm_port, data, set_at, set_by) VALUES ('Provider A', 5071, ?, ?, 'bjones')",
               ('{"username": "33100000000", "server": "sip.example.net", "main_number": "33123456789"}', at))
    db.execute("INSERT INTO last_login (userid, at, address) VALUES ('bjones', ?, '192.0.2.7')", (at,))
    db.commit()
    db.close()
    s = Store(path)
    try:
        assert s.settings() == {"sip.provider_port": 5160, "sip.cucm_nodes": ["192.0.2.11"]}
        assert s.secret("cucm_password") is None and s.shared_settings() is None
        trunks = Trunks(s)
        (kept,) = trunks.all()
        assert (kept.name, kept.server, kept.cucm_port) == ("Provider A", "sip.example.net", 5071)
        assert trunks.password(kept.id) == "Pr0vider"
        tables = {r["name"] for r in s._read("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert not tables & {"last_login", "login_failure", "setup_code"} and "trunk" in tables
    finally:
        s.close()
    Store(path).close()  # once only


def test_two_stores_on_one_new_file_migrate_once(tmp_path):
    a, b = Store(tmp_path / "x.db"), Store(tmp_path / "x.db")
    a.set_settings({"sip.provider_port": 5160})
    assert b.settings() == {"sip.provider_port": 5160}
    a.close()
    b.close()


def test_concurrent_first_opens(tmp_path):
    import threading

    errors = []

    def open_and_close(path):
        try:
            Store(path).close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    for n in range(10):
        path = tmp_path / f"c{n}.db"
        threads = [threading.Thread(target=open_and_close, args=(path,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert errors == []


def test_database_folder_that_cannot_be_created(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    with pytest.raises(StoreError, match="cannot create the database folder"):
        Store(blocker / "cisco-stm.db")


def test_the_database_is_readable_by_cisco_stm_only(tmp_path):
    path = tmp_path / "cisco-stm.db"
    Store(path).close()
    os.chmod(path, 0o644)
    s = Store(path)  # opened again: made private (it holds passwords)
    try:
        if os.name == "posix":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        s.close()


def test_a_database_of_a_newer_version_is_refused_and_left_as_it_is(tmp_path):
    path = tmp_path / "cisco-stm.db"
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    db.close()
    with pytest.raises(StoreError, match="created by a newer version of Cisco STM"):
        Store(path)
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) + 1
    finally:
        db.close()
