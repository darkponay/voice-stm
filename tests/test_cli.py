"""The command line: cisco-stm settings (every setting and where it comes from), cisco-stm check (the common login, the
database and Asterisk), cisco-stm trunks and asterisk-config, and the service's start."""

import argparse
import asyncio
import contextlib
import dataclasses
import logging
import os
import re
from pathlib import Path

import pytest
import uvicorn
from ciscoapps_client.testing import PUBLISHER, FakeCiscoApps

from ciscostm import cli, config
from ciscostm import server as server_module
from ciscostm.asterisk import Live
from ciscostm.config import BOOTSTRAP, PAGE_SETTINGS, SipConfig
from ciscostm.store import Store
from ciscostm.trunks import Trunk, Trunks
from ciscostm.web.settings import PAGES

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"
URL = "https://svc.example.test/stm"
TRUNK_SECRET = "Trunk-Secret-4f9a!"


class FakeContext(cli.Context):
    """The commands' context, with a stand-in for cisco-apps (`fake`)."""

    def __init__(self, cfg, fake=None):
        super().__init__(cfg)
        self.fake = fake or FakeCiscoApps("cisco-stm")
        self._apps = self.fake.client()


def make(tmp_path):
    cfg = config.load(EXAMPLE)
    cfg = dataclasses.replace(cfg, database=config.DatabaseConfig(tmp_path / "db"))
    return cfg, FakeContext(cfg)


def run(func, cfg, ctx, **kw):
    async def go():
        try:
            return await func(cfg, argparse.Namespace(**kw), ctx)
        finally:
            await ctx.aclose()

    return asyncio.run(go())


def config_file(tmp_path, extra=""):
    path = tmp_path / "config.toml"
    path.write_text(f"""[database]
path = "{(tmp_path / 'cisco-stm.db').as_posix()}"
[web]
listen_socket = ""
admin_base_url = "{URL}"
{extra}""", encoding="utf-8")
    return path


@contextlib.contextmanager
def db(tmp_path):
    store = Store(tmp_path / "cisco-stm.db")
    try:
        yield store
    finally:
        store.close()


def main(capsys, *argv):
    status = cli.main(list(argv))
    out, err = capsys.readouterr()
    return status, out, err


def test_main_reports_config_errors(tmp_path, capsys):
    bad = tmp_path / "c.toml"
    bad.write_text('[web]\nadmin_base_url = "http://svc.example.net/stm"\n', encoding="utf-8")
    assert cli.main(["-c", str(bad), "check"]) == 2
    assert "web.admin_base_url must be an https:// address" in capsys.readouterr().err


def test_the_commands_are_the_ones_the_help_lists():
    parser = cli._parser()
    for name, func in (("settings", cli.cmd_settings), ("check", cli.cmd_check), ("trunks", cli.cmd_trunks),
                       ("asterisk-config", cli.cmd_asterisk_config)):
        assert f"cisco-stm {name}" in cli.__doc__ and parser.parse_args([name]).func is func
    for gone in ("setup-code", "admins"):  # the login, the setup and the administrators are cisco-apps'
        assert gone not in cli.__doc__
        with pytest.raises(SystemExit):
            parser.parse_args([gone])


# ----- cisco-stm settings ------------------------------------------------------------------


def setting_lines(out):
    """cisco-stm settings: {key: its line}."""
    found = {}
    for line in out.splitlines():
        match = re.match(r"  ([a-z_]+\.[a-z_]+) ", line)
        if match:
            assert match.group(1) not in found, f"{match.group(1)} listed twice"
            found[match.group(1)] = line
    return found


def add_trunk(store):
    return Trunks(store).save(Trunk(name="Provider A", username="33100000000", server="sip.example.net",
                                    main_number="33123456789"), SipConfig(), "axluser", TRUNK_SECRET)


def test_settings_lists_every_setting_with_its_value_and_origin(tmp_path, capsys):
    path = config_file(tmp_path, extra='[sip]\nprovider_port = 5260\n')  # ignored: a page setting
    with db(tmp_path) as store:
        store.set_settings({"sip.provider_port": 5160, "sip.cucm_nodes": ["192.0.2.11"]}, by="axluser")
        store.set_settings({"sip.rtp_last": 10499})  # no one named
    status, out, err = main(capsys, "-c", str(path), "settings")
    assert status == 0 and not err
    lines = setting_lines(out)
    assert set(lines) == set(PAGE_SETTINGS) | set(BOOTSTRAP)
    assert re.search(r"5160\s+database \(set on the config page \d{4}-\d\d-\d\dT[^ ]+ by axluser\)$",
                     lines["sip.provider_port"])  # never the file's 5260
    assert re.search(r'\["192\.0\.2\.11"\]\s+database \(set on the config page', lines["sip.cucm_nodes"])
    assert re.search(r"10499\s+database \(set on the config page [^ ]+\)$", lines["sip.rtp_last"])
    assert re.search(r'""\s+default$', lines["sip.gateway_ip"])
    assert re.search(r"5061\s+default$", lines["sip.provider_tls_port"])
    assert f'"{URL}"' in lines["web.admin_base_url"]
    # Grouped by the config page's menu entry that sets them, the bootstrap ones first.
    assert cli.SETTING_MENUS == ("System > SIP Settings",)
    assert out.index("  database.path") < out.index("\nSystem > SIP Settings\n") < out.index("  sip.gateway_ip")
    assert "WARNING: config.toml still sets sip.provider_port: ignored, it is set on the config page only" in out
    assert "Origins: database = set on the config page; default = Cisco STM's own" in out
    assert out.rstrip().endswith("the time zone: cisco-apps (Navigation > Cisco Apps Administration).")


def test_the_commands_never_print_a_password(tmp_path, capsys, caplog, monkeypatch):
    monkeypatch.setattr(cli, "CiscoApps", lambda key: FakeCiscoApps(key).client())
    path = config_file(tmp_path)
    with db(tmp_path) as store:
        add_trunk(store)
    with caplog.at_level(logging.DEBUG):
        for command in ("settings", "check", "trunks", "asterisk-config"):
            _status, out, err = main(capsys, "-c", str(path), command)
            assert out and TRUNK_SECRET not in out + err, command
    assert TRUNK_SECRET not in caplog.text


def test_settings_values_never_reach_the_terminal_as_control_characters(tmp_path):
    cfg = config.load(config_file(tmp_path))
    odd = dataclasses.replace(cfg, sip=dataclasses.replace(cfg.sip, external_address="x\x1b]0;title\x07\x9b2J"))
    text = cli.setting_text(odd, "sip.external_address")
    assert not any(c in text for c in "\x1b\x07\x9b") and "\\u001b" in text and "\\x9b" in text


def test_the_settings_are_grouped_as_the_config_pages_group_them():
    """cisco-stm settings and the error texts name the page that sets each setting, as the config page has them
    (web/settings.py)."""
    for page in PAGES.values():
        for key in page.keys:
            assert cli.setting_menu(key) == f"System > {page.title}", key
    assert {cli.setting_menu(k) for k in PAGE_SETTINGS} == set(cli.SETTING_MENUS)


# ----- cisco-stm check -----------------------------------------------------


@pytest.fixture
def asterisk(monkeypatch):
    monkeypatch.setattr(cli.Asterisk, "version", lambda self: "Asterisk 22.12.0")


def test_check_says_whether_the_common_login_answers(tmp_path, capsys, asterisk):
    cfg, ctx = make(tmp_path)
    ctx.fake.timezone = "Europe/Paris"
    assert run(cli.cmd_check, cfg, ctx) == 0
    out = capsys.readouterr().out
    assert (f"Login          cisco-apps answers on /run/cisco-apps.d/cisco-stm/apps.sock: CUCM publisher {PUBLISHER}, "
            "time zone Europe/Paris\n") in out
    assert "Settings       0 set on the config page," in out and f"Database       {tmp_path / 'db'}: OK\n" in out
    assert out.endswith('Asterisk       Asterisk 22.12.0: OK ("cisco-stm trunks" for the trunks)\n')

    cfg, ctx = make(tmp_path)
    ctx.fake.set_cucm(publisher="")  # cisco-apps' own setup is not done yet
    assert run(cli.cmd_check, cfg, ctx) == 0
    assert "CUCM publisher not set up yet, time zone the server's" in capsys.readouterr().out


def test_check_fails_when_cisco_apps_does_not_answer(tmp_path, capsys, asterisk):
    cfg, ctx = make(tmp_path)
    ctx.fake.down = True
    assert run(cli.cmd_check, cfg, ctx) == 1
    out = capsys.readouterr().out
    assert "does not answer on /run/cisco-apps.d/cisco-stm/apps.sock: nobody can log in (systemctl status cisco-apps)" in out
    assert "Database " in out and "Asterisk 22.12.0: OK" in out  # the rest is checked all the same


def test_check_fails_when_asterisk_does_not_answer(tmp_path, capsys):
    cfg, ctx = make(tmp_path)
    assert run(cli.cmd_check, cfg, ctx) == 1
    out = capsys.readouterr().out
    assert "Login          cisco-apps answers" in out
    assert out.endswith("(systemctl status cisco-stm-asterisk)\n")


# ----- cisco-stm trunks and asterisk-config: without cisco-apps, as the calls -----------------


def test_trunks_gives_each_trunks_status_without_the_login(tmp_path, capsys, monkeypatch):
    live = Live(1, "", {1: "Registered"}, {"cucm-1-n1": "Avail"})
    monkeypatch.setattr(cli.Asterisk, "refresh", lambda self: setattr(self, "live", live))
    monkeypatch.setattr(cli.Asterisk, "in_service", lambda self, trunk: True)
    cfg, ctx = make(tmp_path)
    ctx.fake.down = True
    add_trunk(ctx.store)
    assert run(cli.cmd_trunks, cfg, ctx) == 0
    out = capsys.readouterr().out
    assert re.search(r"^Provider A +5071 +Registered$", out, re.M)
    assert "What is saved is not all in service: Apply Config on the config page" in out
    live.registrations[1] = "Rejected"
    ctx = FakeContext(cfg)
    assert run(cli.cmd_trunks, cfg, ctx) == 1
    assert "Refused by the provider" in capsys.readouterr().out


def test_asterisk_config_writes_the_first_files_only(tmp_path, capsys):
    path = config_file(tmp_path)
    status, out, _err = main(capsys, "-c", str(path), "asterisk-config")
    etc = tmp_path / "asterisk" / "etc"
    assert status == 0 and f"wrote Asterisk's files in {etc}" in out and (etc / "asterisk.conf").exists()
    with db(tmp_path) as store:
        add_trunk(store)
    before = {p.name: p.read_bytes() for p in etc.iterdir()}
    assert main(capsys, "-c", str(path), "asterisk-config") == (0, "", "")  # started again: the files applied last stay
    assert {p.name: p.read_bytes() for p in etc.iterdir()} == before


# ----- cisco-stm serve -----------------------------------------------------


def test_serve_builds_the_pages_and_says_what_the_file_still_sets(tmp_path, monkeypatch, caplog):
    built = {}

    class Server:
        def __init__(self, uvicorn_config):
            pass

        def run(self):
            pass

    def create_app(state, *, admin=None):
        built["state"], built["admin"] = state, admin
        return object()

    monkeypatch.setattr(server_module, "create_app", create_app)
    monkeypatch.setattr(uvicorn, "Server", Server)
    path = config_file(tmp_path, extra='[cucm]\npublisher = "old-pub.example.test"\n')  # an earlier version's
    try:
        with caplog.at_level(logging.WARNING):
            assert cli.serve(cli.effective_config(path)) == 0
    finally:
        asyncio.run(built["state"].aclose())
    assert built["state"].apps.key == "cisco-stm" and built["admin"].base == URL
    assert "config.toml still has a [cucm] section: ignored" in caplog.text


def test_refuse_root_only_for_a_database_of_another_user(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    owned = tmp_path / "db"
    owned.mkdir()

    class Stat:
        st_uid = 1001

    real_stat = Path.stat
    monkeypatch.setattr(Path, "stat", lambda self, *a, **k: Stat() if self == owned else real_stat(self, *a, **k))
    with pytest.raises(config.ConfigError, match="not as root"):
        cli.refuse_root(owned / "cisco-stm.db")
    cli.refuse_root(tmp_path / "missing" / "cisco-stm.db")  # not there yet: nothing to spoil
