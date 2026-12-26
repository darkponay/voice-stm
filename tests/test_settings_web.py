"""System > SIP Settings: every setting of config.PAGE_SETTINGS with its default beside it, checked as at start, only what
changed written, “Set to Default”, a page saved over newer settings refused (409). ("Apply Config": tests/test_trunks.py.)"""

from __future__ import annotations

import logging
import sqlite3
from types import SimpleNamespace

import pytest
from ciscoapps_client import texts
from ciscoapps_client.reading import read
from ciscoapps_client.testing import FakeCiscoApps

from ciscostm import cli
from ciscostm.config import PAGE_SETTINGS
from ciscostm.server import State, create_app
from ciscostm.store import Store
from ciscostm.web import settings
from ciscostm.web.views import AdminViews
from tests.test_web import BASE, LOGIN, ORIGIN, browser, login, press, show

SET = {"sip.provider_port": 5160}  # set some time ago; the other settings have their default
SET_BY = "jdoe"


def config_file(tmp_path):
    """The bootstrap file, as the installer writes it."""
    path = tmp_path / "config.toml"
    path.write_text(f"""
[web]
admin_base_url = "{BASE}"
listen_socket = "/run/cisco-stm/http.sock"
[database]
path = "{(tmp_path / 'cisco-stm.db').as_posix()}"
""", encoding="utf-8")
    return path


@pytest.fixture
def site(tmp_path, caplog):
    """Cisco STM, and bjones logged in."""
    caplog.set_level(logging.DEBUG)
    path = config_file(tmp_path)
    store = Store(tmp_path / "cisco-stm.db")
    store.set_settings(SET, by=SET_BY)
    fake = FakeCiscoApps("cisco-stm")
    state = State(cli.effective_config(path), store=store, apps=fake.client())
    admin = AdminViews(state)
    client = browser(create_app(state, run_jobs=False, admin=admin), fake)
    login(client)
    yield SimpleNamespace(client=client, state=state, store=store, admin=admin, path=path)
    store.close()


def save(t, **typed):
    """“Save” on the page as shown now, with these values typed; the page that comes."""
    return press(t.client, show(t.client, "/settings/sip"), "Save", **typed)


# ----- the page ----------------------------------------------------------------------------------


def test_every_setting_is_on_the_page():
    assert sorted(f.key for f in settings.FIELDS) == sorted(PAGE_SETTINGS)


def test_what_cisco_apps_sets_has_no_page_here(site):
    """CUCM, the administrators, the time zone: on Cisco Apps Administration."""
    for path in ("/ui/settings/cucm", "/ui/settings/access", "/ui/admins", "/ui/setup"):
        assert site.client.get(path).status_code == 404, path


def test_the_page_shows_each_setting_with_its_default(site):
    page = show(site.client, "/settings/sip")
    assert page.title == "SIP Settings" and page.related == [("trunks", "Trunks")]
    assert page.toolbar == page.bottom == ["Save", "Set to Default", "Apply Config"]
    assert list(page.groups) == [legend for legend, _fields in settings.GROUPS]
    assert page.values["Provider Port (UDP and TCP)"] == "5160" and page.values["Provider Port (TLS)"] == "5061"
    assert page.values["Local Networks"] == "10.0.0.0/8\n172.16.0.0/12\n192.168.0.0/16"
    suggested = {row.all("td")[0].text: row.all("td")[-1].text for group in page.groups.values() for row in group.all("tr")
                 if len(row.all("td")) == 3}
    assert suggested["Provider Port (UDP and TCP)"] == "5060" and suggested["Transport to CUCM"] == "TCP"
    assert suggested["Local Networks"] == "10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16"
    # What is each site's own has no default to suggest.
    assert suggested["This Server's Address"] == suggested["CUCM Nodes"] == suggested["Public Address"] == ""
    assert settings.RESTART in page.root.text


# ----- “Save” ------------------------------------------------------------------------------------


def test_only_what_changed_is_saved_and_waits_for_apply_config(site, caplog):
    assert save(site).status[0] == ("info", texts.NO_CHANGE)
    assert site.store.settings() == SET and site.store.setting_info()["sip.provider_port"][1] == SET_BY
    page = save(site, sip_provider_port="5260")
    assert page.status_code == 200 and page.status[0] == ("info", texts.UPDATED)
    assert site.store.settings() == {"sip.provider_port": 5260}
    assert site.store.setting_info()["sip.provider_port"][1] == "bjones"
    assert any("bjones saved “SIP Settings”: sip.provider_port = 5260" in r.getMessage() for r in caplog.records)
    assert site.state.current().sip.provider_port == 5260  # what “Apply Config” takes, without a restart
    assert site.state.cfg.sip.provider_port == 5160


def test_values_are_checked_as_at_start_with_a_message_under_the_field(site):
    for name, typed, reason in (
        ("sip-provider-port", "80", "must be a value from 1024 to 65535 (inclusive)."),
        ("sip-provider-port", "", "is Required."),
        ("sip-rtp-first", "soon", "must be a number."),
        ("sip-cucm-port-count", "0", "must be a value from 1 to 200 (inclusive)."),
        ("sip-cucm-transport", "tls", "Choose one of the values offered."),
        ("sip-cucm-nodes", "cucm.example.net", "One IPv4 address per line, 8 at most."),
        ("sip-gateway-ip", "2001:db8::1", "Type an IPv4 address, or nothing."),
        ("sip-external-address", "https://stm.example.net", "Type an address or a name, or nothing."),
        ("sip-local-networks", "10.0.0.0/33", "One IPv4 network per line, like 10.0.0.0/8."),
        ("sip-emergency-numbers", "112;x y", "Numbers of 2 to 6 digits, one per line."),
        # Rules between several settings (settings.RULES).
        ("sip-provider-port", "5071", "The provider ports, the CUCM ports and the media ports must all be different."),
        ("sip-rtp-last", "10000", "The last media port must come after the first one."),
    ):
        page = save(site, **{name: typed})
        assert page.status_code == 400 and list(page.problems) == [name] and page.focus == name, (name, typed)
        assert reason in page.problems[name], (name, typed, page.problems)
        assert page.status[0][0] == "error" and page.status[0][1].startswith("Update failed. "), (name, typed)
        assert dict(page.form()[2])[name].splitlines() == typed.splitlines()  # what was typed is still there
    page = save(site, sip_cucm_port_first="65530")
    assert page.problems == {"sip-cucm-port-count": "The CUCM ports go past 65535."}
    page = save(site, sip_rtp_first="soon", sip_gateway_ip="x")
    assert page.status[0][1] == ("Update failed. Please correct the values of these fields: This Server's Address, "
                                 "First Media Port.")
    assert site.store.settings() == SET


def test_a_field_that_the_form_does_not_have_keeps_its_value(site):
    fields = [(n, v) for n, v in show(site.client, "/settings/sip").form()[2] if not n.startswith("sip-")]
    data = {**dict(fields), "action": "save", "sip-rtp-last": "10499"}
    assert site.client.post("/ui/settings/sip/save", data=data, headers=ORIGIN).status_code == 303
    assert site.store.settings() == {**SET, "sip.rtp_last": 10499}


def test_a_value_equal_to_its_default_leaves_the_database(site):
    """A later version's default then applies."""
    site.store.set_settings({"sip.provider_tls_port": 5161}, by="jdoe")
    assert save(site, sip_provider_port="5060").status[0] == ("info", texts.UPDATED)
    assert site.store.settings() == {"sip.provider_tls_port": 5161}  # the other setting stays


def test_set_to_default_fills_the_page_and_saves_nothing(site):
    before = {**SET, "sip.gateway_ip": "192.0.2.10", "sip.cucm_nodes": ["192.0.2.11"], "sip.external_address": "192.0.2.1",
              "sip.rtp_last": 10499}
    site.store.set_settings(before, by="jdoe")
    page = press(site.client, show(site.client, "/settings/sip"), "Set to Default", sip_rtp_first="soon",
                 sip_gateway_ip="192.0.2.20")
    assert page.status_code == 200 and page.status[0] == ("warning", texts.SUGGESTED) and page.problems == {}
    assert site.store.settings() == before
    assert page.values["Provider Port (UDP and TCP)"] == "5060" and page.values["Last Media Port"] == "10999"
    assert page.values["First Media Port"] == "10000"
    # What has no default stays, also when it was just typed.
    assert page.values["This Server's Address"] == "192.0.2.20" and page.values["CUCM Nodes"] == "192.0.2.11"
    assert page.values["Public Address"] == "192.0.2.1"
    # Its mistakes too: nobody may believe that they are saved.
    wrong = press(site.client, page, "Set to Default", sip_cucm_nodes="192.0.2.11\n192.0.2.1333")
    assert wrong.values["CUCM Nodes"] == "192.0.2.11\n192.0.2.1333"
    assert press(site.client, wrong, "Save").problems == {
        "sip-cucm-nodes": texts.not_valid("CUCM Nodes", "One IPv4 address per line, 8 at most.")}
    page = press(site.client, show(site.client, "/settings/sip"), "Set to Default", sip_gateway_ip="192.0.2.20")
    assert press(site.client, page, "Save").status[0] == ("info", texts.UPDATED)
    assert site.store.settings() == {"sip.gateway_ip": "192.0.2.20", "sip.cucm_nodes": ["192.0.2.11"],
                                     "sip.external_address": "192.0.2.1"}


def test_a_page_saved_over_newer_settings_is_refused_with_the_fresh_values(site):
    page = show(site.client, "/settings/sip")
    site.store.set_settings({"sip.gateway_ip": "192.0.2.10"}, by="jdoe")  # another admin, meanwhile
    refused = press(site.client, page, "Save", sip_provider_port="5260")
    assert refused.status_code == 409
    assert refused.status[0] == ("error", texts.changed_meanwhile("This configuration"))
    assert refused.values["This Server's Address"] == "192.0.2.10"
    assert refused.values["Provider Port (UDP and TCP)"] == "5160"
    assert site.store.settings() == {**SET, "sip.gateway_ip": "192.0.2.10"}
    assert press(site.client, refused, "Save", sip_provider_port="5260").status_code == 200  # from the fresh page
    assert site.store.settings() == {"sip.provider_port": 5260, "sip.gateway_ip": "192.0.2.10"}


def test_two_saves_at_the_same_moment_do_not_mix(site, monkeypatch):
    """Somebody saves between the check of the page and the writing."""
    page, write = show(site.client, "/settings/sip"), site.admin._write_settings

    def late(*args):
        site.store.set_settings({"sip.gateway_ip": "192.0.2.10"}, by="jdoe")
        return write(*args)

    monkeypatch.setattr(site.admin, "_write_settings", late)
    assert press(site.client, page, "Save", sip_provider_port="5260").status_code == 409
    assert site.store.settings() == {**SET, "sip.gateway_ip": "192.0.2.10"}


def test_a_database_that_cannot_be_written_is_said(site, monkeypatch, caplog):
    def fails(*_args):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(site.store, "set_settings", fails)
    page = save(site, sip_provider_port="5260")
    assert page.status_code == 500 and page.status[0] == ("error", "Update failed. The database could not be written.")
    assert page.values["Provider Port (UDP and TCP)"] == "5260" and site.store.settings() == SET
    assert any("disk I/O error" in r.getMessage() for r in caplog.records)


def test_forms_need_a_session_their_origin_and_their_tokens(site):
    _method, _address, fields = show(site.client, "/settings/sip").form()
    data = {**dict(fields), "action": "save", "sip-provider-port": "5260"}
    save_path = "/ui/settings/sip/save"
    assert site.client.post(save_path, data=data, headers={"Origin": "https://evil.example"}).status_code == 403
    assert site.client.post(save_path, data={**data, "csrf": "nope"}, headers=ORIGIN).status_code == 403
    assert site.store.settings() == SET
    saved = site.client.post(save_path, data=data, headers=ORIGIN)
    assert saved.status_code == 303 and saved.headers["location"] == BASE + "/settings/sip"
    resent = site.client.post(save_path, data=data, headers=ORIGIN)  # a double click
    assert resent.status_code == 303 and site.store.settings() == {"sip.provider_port": 5260}
    assert ("warning", texts.FORM_USED) in read(site.client.get(resent.headers["location"])).status
    site.client.cookies.clear()
    assert site.client.post(save_path, data=data, headers=ORIGIN).headers["location"] == LOGIN


def test_only_pages_with_a_form_use_up_a_form_token(site):
    """Pages without a form, shown many times, never push out the token of a settings page
    still open in another tab."""
    page = show(site.client, "/settings/sip")
    for _ in range(60):
        assert site.client.get("/ui/about").status_code == 200
    assert press(site.client, page, "Save", sip_provider_port="5260").status[0] == ("info", texts.UPDATED)
    assert site.store.settings() == {"sip.provider_port": 5260}


def test_the_page_says_when_the_saved_settings_cannot_be_read(site):
    with site.store._write(bump=False) as db:  # by hand: no page saves this
        db.execute("INSERT INTO setting (key, value, set_at, set_by) VALUES ('sip.rtp_last', '9', '', NULL)")
    page = show(site.client, "/settings/sip")
    assert page.status_code == 200
    assert any(kind == "error" and "saved in the database cannot be used" in text for kind, text in page.status)
    assert site.state.current().sip == site.state.cfg.sip  # the ones of the start stay in force
    assert "Last Media Port" in page.groups[texts.UNUSABLE_LEGEND].text
    assert save(site, sip_rtp_last="10499").status[0] == ("info", texts.UPDATED)  # and the page can correct them
    assert site.store.settings() == {**SET, "sip.rtp_last": 10499}


def test_save_puts_the_values_shown_in_place_of_the_ones_that_cannot_be_used(site):
    site.store.set_settings({"sip.rtp_last": 9}, by="jdoe")
    page = press(site.client, show(site.client, "/settings/sip"), "Save")
    assert page.status[0] == ("info", texts.UPDATED) and texts.UNUSABLE_LEGEND not in page.groups
    assert site.store.settings() == SET
