"""Settings set on the config page (kept in the database; config.toml holds only the bootstrap ones), cisco-apps' (the time
zone), the job that reads Asterisk, and the service's health."""

from __future__ import annotations

import asyncio
import logging

import pytest
from ciscoapps_client import Settings
from ciscoapps_client.testing import PUBLISHER, FakeCiscoApps

from ciscostm import cli
from ciscostm import config as config_mod
from ciscostm import server as server_module
from ciscostm.asterisk import Asterisk, AsteriskError
from ciscostm.config import BOOTSTRAP, PAGE_SETTINGS, ConfigError
from ciscostm.server import State, kept_settings
from ciscostm.store import Store, StoreError
from ciscostm.trunks import Trunks
from tests.test_cli import EXAMPLE, config_file


def test_the_page_settings_and_the_bootstrap_ones_do_not_overlap():
    assert not set(PAGE_SETTINGS) & set(BOOTSTRAP)
    assert set(BOOTSTRAP) == {"database.path", "web.listen_socket", "web.listen_host", "web.listen_port",
                              "web.trusted_proxies", "web.admin_base_url"}
    assert {key.split(".")[0] for key in PAGE_SETTINGS} == {"sip"}


def test_settings_come_from_the_database_and_say_where_they_come_from(tmp_path):
    path = config_file(tmp_path)
    cfg = config_mod.load(path, {"sip.provider_port": 5160})
    assert cfg.sip.provider_port == 5160 and cfg.origins["sip.provider_port"] == "database"
    assert cfg.sip.rtp_last == 10999 and cfg.origins["sip.rtp_last"] == "default"
    with pytest.raises(ConfigError, match="sip.provider_port"):  # validated as at start
        config_mod.load(path, {"sip.provider_port": 80})
    with pytest.raises(ConfigError, match="may not set: database.path"):  # bootstrap settings stay in the file
        config_mod.load(path, {"database.path": "/tmp/x"})


def test_the_store_keeps_settings_and_secrets_together(tmp_path):
    store = Store(tmp_path / "cisco-stm.db")
    try:
        store.set_settings({"sip.provider_port": 5160, "sip.cucm_nodes": ["192.0.2.11"]}, by="bjones",
                           secrets={"trunk.1.password": "pw"})
        assert store.settings() == {"sip.provider_port": 5160, "sip.cucm_nodes": ["192.0.2.11"]}
        assert store.secret("trunk.1.password") == "pw" and store.setting_info()["sip.provider_port"][1] == "bjones"
        store.set_settings({"sip.provider_port": None})  # back to the default
        assert "sip.provider_port" not in store.settings()
        with pytest.raises(StoreError):
            store.set_settings({}, secrets={"trunk.1.password": ""})
    finally:
        store.close()


def test_the_effective_configuration_reads_the_database(tmp_path):
    path = config_file(tmp_path)
    assert cli.effective_config(path).sip.provider_port == 5060  # no database yet: the defaults
    store = Store(tmp_path / "cisco-stm.db")
    store.set_settings({"sip.provider_port": 5160})
    store.close()
    cfg = cli.effective_config(path)
    assert cfg.sip.provider_port == 5160 and cfg.origins["sip.provider_port"] == "database"


def test_the_example_configuration_still_loads():
    cfg = config_mod.load(EXAMPLE)  # the bootstrap settings only
    assert all(cfg.origins[k] == "default" for k in PAGE_SETTINGS) and cfg.notes == ()


# ----- cisco-apps' settings --------------------------------------------------------------


@pytest.fixture
def fake():
    return FakeCiscoApps("cisco-stm", timezone="Europe/Paris")


class FakeConsole:
    """Asterisk's command line: it answers, or says why it does not."""

    problem = ""

    def run(self, command):
        if self.problem:
            raise AsteriskError(self.problem)
        return ""


@pytest.fixture
def state(tmp_path, fake):
    store = Store(tmp_path / "cisco-stm.db")
    state = State(config_mod.load(config_file(tmp_path)), store=store, apps=fake.client(),
                  asterisk=Asterisk(store.path, Trunks(store), FakeConsole()))
    yield state
    state.store.close()


async def until(condition):
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


def running(state, work):
    """`work`, an async function, while the service's jobs run."""
    async def go():
        jobs = asyncio.create_task(state.run())
        try:
            await work()
        finally:
            jobs.cancel()
            await asyncio.gather(jobs, return_exceptions=True)

    asyncio.run(go())


def test_the_time_zone_is_cisco_apps_and_a_change_is_noticed(state, fake):
    assert state.shared.timezone == ""  # not answered yet: the server's

    async def work():
        await until(lambda: state.shared.ready)
        assert state.shared.timezone == "Europe/Paris" and state.shared.publisher == PUBLISHER
        fake.timezone, fake.version = "Asia/Tokyo", fake.version + 1
        await state.apps.session(fake.log_in())  # a page is opened: the change is noticed at once
        await until(lambda: state.shared.timezone == "Asia/Tokyo")

    running(state, work)
    assert Settings.load(state.store.shared_settings()).timezone == "Asia/Tokyo"  # kept, for a start without cisco-apps


def test_saved_settings_that_are_not_usable_leave_those_of_the_start(state, caplog):
    state.store.set_settings({"sip.provider_port": 5160})
    assert state.current().sip.provider_port == 5160 and state.current().web == state.cfg.web
    state.store.set_settings({"sip.provider_port": 80})  # never by the pages: the database was changed by hand
    assert state.current().sip.provider_port == 5060
    assert any("the SIP settings saved are not usable" in r.getMessage() for r in caplog.records)


def test_a_start_without_cisco_apps_takes_the_settings_it_last_gave(state, fake):
    asyncio.run(state.take_settings(Settings(version=4, publisher=PUBLISHER, timezone="Europe/Paris")))
    fake.down = True
    again = State(state.cfg, store=state.store, apps=fake.client())
    assert again.shared.timezone == "Europe/Paris" and again.shared.publisher == PUBLISHER
    assert again.shared.password == ""  # Cisco STM has no right to it
    state.store.keep_shared_settings("{not json")  # changed by hand: asked again, no failed start
    assert kept_settings(state.store) == Settings()


def test_the_health_is_the_logins_and_asterisks(state, fake, monkeypatch):
    monkeypatch.setattr(server_module, "ASTERISK_SECONDS", 0.01)
    before = state.health()
    assert before["ready"] is False and before["login (cisco-apps)"] == "not asked yet"
    assert before["asterisk"] == "not read yet" and before["jobs (seconds ago)"] == {}

    async def work():
        await until(lambda: state.health()["ready"] and state.jobs)
        health = state.health()
        assert set(health) == {"ready", "login (cisco-apps)", "asterisk", "jobs (seconds ago)"}
        assert health["login (cisco-apps)"] == "answers" and health["asterisk"] == "running"
        assert health["jobs (seconds ago)"]["asterisk"]["ok_at"] == 0
        state.asterisk.cli.problem = "Asterisk is not running"
        await until(lambda: state.health()["asterisk"] == "Asterisk is not running")
        assert state.health()["ready"] is False
        state.asterisk.cli.problem = ""
        await until(lambda: state.health()["ready"])
        fake.down = True
        with pytest.raises(Exception, match="does not answer"):
            await state.apps.settings()
        assert state.health()["ready"] is False and state.health()["login (cisco-apps)"] == "does not answer"
        assert state.health()["asterisk"] == "running"

    running(state, work)


# ----- the trunks' status: read whether cisco-apps answers or not ------------------------------


def messages(caplog, level):
    return [r.getMessage() for r in caplog.records if r.name == "ciscostm.server" and r.levelno == level]


def test_asterisk_is_read_while_cisco_apps_is_down(state, fake, monkeypatch, caplog):
    monkeypatch.setattr(server_module, "ASTERISK_SECONDS", 0.01)
    caplog.set_level(logging.INFO, logger="ciscostm.server")
    fake.down = True

    async def work():
        await until(lambda: state.asterisk.live.at)
        state.asterisk.cli.problem = "Asterisk is not running"
        await until(lambda: state.asterisk.live.problem)
        await asyncio.sleep(0.1)  # several more readings
        state.asterisk.cli.problem = ""
        await until(lambda: not state.asterisk.live.problem)

    running(state, work)
    assert messages(caplog, logging.ERROR) == ["trunks: Asterisk is not running"]  # said once
    assert "trunks: Asterisk answers again" in messages(caplog, logging.INFO)


def watch(state, monkeypatch, outcomes, *, during=None):
    """The job that reads Asterisk: each reading raises the next of `outcomes` (None: it works), then the job is ended.
    `during(i)` runs before reading i."""
    monkeypatch.setattr(server_module, "ASTERISK_SECONDS", 0)
    runs = []

    async def read():
        i = len(runs)
        if during is not None:
            during(i)
        if i == len(outcomes):
            raise asyncio.CancelledError
        runs.append(i)
        if outcomes[i] is not None:
            raise outcomes[i]

    monkeypatch.setattr(state, "read_asterisk", read)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(asyncio.wait_for(state._watch_asterisk(), timeout=10))
    assert len(runs) == len(outcomes)


def test_a_failing_job_is_logged_when_it_fails_when_the_failure_changes_and_then_hourly(state, monkeypatch, caplog):
    clock = [1000.0]
    monkeypatch.setattr(server_module, "time", type("Clock", (), {
        "monotonic": staticmethod(lambda: clock[0]), "time": staticmethod(lambda: clock[0])}))

    def during(i):
        if i == 5:  # an hour has passed since the last line about it
            clock[0] += server_module.LOG_REPEAT_SECONDS + 1

    outcomes = [OSError(f"throttled, retry in {n}.{n} s") for n in range(3)]  # texts that change
    outcomes += [ValueError("bad answer"), ValueError("bad answer again"), ValueError("bad answer still")]
    watch(state, monkeypatch, outcomes, during=during)
    assert messages(caplog, logging.WARNING) == [
        "asterisk refresh failed: throttled, retry in 0.0 s",  # the first failure
        "asterisk refresh failed: bad answer",  # another failure
        "asterisk refresh still failing (6 times): bad answer still",  # an hour later
    ]


def test_a_job_counts_its_failures_and_forgets_them_once_it_works(state, monkeypatch):
    seen = {}
    watch(state, monkeypatch, [ValueError("a"), ValueError("b"), None],
          during=lambda i: seen.update({i: dict(state.jobs.get("asterisk", {}))}))
    assert seen[1]["failures"] == 1 and seen[2]["failures"] == 2 and seen[2]["error"] == "b"
    assert "failures" not in seen[3] and "error" not in seen[3] and "ok_at" in seen[3]
