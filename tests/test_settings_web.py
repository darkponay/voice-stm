"""The settings page (System > SIP Settings): every setting of config.PAGE_SETTINGS with its value and its origin
(“database” or “default”), checked as at start, only what changed written, “Revert to the Default Value”, a page saved over
newer settings refused (409). ("Apply Config": tests/test_trunks.py.)"""

from __future__ import annotations

import html
import logging
import re
from types import SimpleNamespace

import pytest
from ciscoapps_client.testing import FakeCiscoApps

from ciscostm import cli
from ciscostm.config import PAGE_SETTINGS
from ciscostm.server import State, create_app
from ciscostm.store import Store
from ciscostm.web import settings
from ciscostm.web.views import AdminViews
from tests.test_web import BASE, LOGIN, ORIGIN, browser, login, menu_of

SET = {"sip.provider_port": 5160}  # set some time ago; the other settings have their default
SET_BY = "jdoe"


def words(response):
    """A page as it reads: no tags, one space."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", response.text)))


def status_box(response):
    page = response.text
    start = page.index('<fieldset class="status">')
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page[start:page.index("</fieldset>", start)])))


def under_a_field(response, message):
    """The message is under a field, not only in the Status box."""
    page = response.text
    return message in html.unescape(page[page.index('id="pageform"'):])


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


def form_of(response):
    """What a browser would send with “Save”: the page form's fields as shown."""
    page = response.text
    start = page.index('<form method="post" action="')
    start = page.index('id="pageform"', start)
    inner = page[start:page.index("</form>", start)]
    data: dict[str, object] = {}
    for tag in re.findall(r"<input [^>]*>", inner) + re.findall(r'<input [^>]*form="pageform"[^>]*>', page):
        name = re.search(r'name="([^"]+)"', tag)
        if name is None or 'type="checkbox"' in tag and " checked" not in tag:
            continue
        value = re.search(r'value="([^"]*)"', tag)
        data[name.group(1)] = html.unescape(value.group(1)) if value else ""
    for name, options in re.findall(r'<select id="[^"]+" name="([^"]+)" form="pageform"[^>]*>(.*?)</select>', page,
                                    re.S):
        chosen = re.search(r'<option value="([^"]*)" selected>', options)
        data[name] = chosen.group(1) if chosen else re.search(r'<option value="([^"]*)"', options).group(1)
    for name, text in re.findall(r'<textarea id="[^"]+" name="([^"]+)"[^>]*form="pageform"[^>]*>(.*?)</textarea>',
                                 page, re.S):
        data[name] = html.unescape(text)
    data.pop("action", None)
    return data


def save(t, page, **changes):
    """“Save” on a settings page, as shown now, with `changes`."""
    shown = t.client.get(f"/ui/settings/{page}")
    assert shown.status_code == 200
    return t.client.post(f"/ui/settings/{page}/save", data={**form_of(shown), **changes}, headers=ORIGIN)


# ----- the menu and the pages ----------------------------------------------------------------------


def test_the_system_menu_offers_the_settings_pages(site):
    menu = menu_of(site.client.get("/ui/about").text)
    system = menu[menu.index(">System<"):menu.index(">Device<")]
    for page in settings.PAGES.values():
        assert f'<a href="{BASE}{page.path}">{page.title}</a>' in system, page.title
    assert system.count("<a href=") == len(settings.PAGES) == 1


def test_every_setting_is_on_one_page():
    keys = [k for page in settings.PAGES.values() for k in page.keys]
    assert sorted(keys) == sorted(PAGE_SETTINGS) and len(keys) == len(set(keys))


def test_what_cisco_apps_sets_has_no_page_here(site):
    """CUCM, the administrators, the time zone: on Cisco Apps Administration."""
    for path in ("/ui/settings/cucm", "/ui/settings/access", "/ui/admins", "/ui/setup"):
        assert site.client.get(path).status_code == 404, path


def test_no_value_is_taken_from_the_file(site):
    """The settings come from the database or their default only: no page offers to take the file's values, and no route
    does."""
    shown = site.client.get("/ui/settings/sip")
    assert "Take Over" not in words(shown) and "from the File" not in words(shown)
    assert site.client.post("/ui/settings/sip/file", data=form_of(shown), headers=ORIGIN).status_code in (404, 405)
    assert site.store.settings() == SET


def test_the_page_shows_its_settings_values_and_origins(site):
    page = site.client.get("/ui/settings/sip")
    text = words(page)
    assert page.status_code == 200 and 'name="sip-provider-port" type="text" value="5160"' in page.text
    assert re.search(r"Provider Port \(UDP and TCP\) .*?Value: database \(set \S+ \S+ \S+ by jdoe\)", text)
    assert "Revert to the Default Value (the default: 5060)" in text
    assert re.search(r"Provider Port \(TLS\) .*?Value: default", text) and 'value="5061"' in page.text
    assert "A change goes in service with “Apply Config”, for the trunks too." in text
    assert 'type="password"' not in page.text and "Restart Cisco STM" not in text


# ----- “Save” ---------------------------------------------------------------------------


def test_only_what_changed_is_saved_and_waits_for_apply_config(site, caplog):
    unchanged = save(site, "sip")
    assert unchanged.status_code == 303 and site.store.settings() == SET
    box = status_box(site.client.get("/ui/settings/sip"))
    assert "Update successful" in box and "Nothing changed." in box
    saved = save(site, "sip", **{"sip-provider-port": "5260"})
    assert saved.status_code == 303 and saved.headers["location"] == BASE + "/settings/sip"
    assert site.store.settings() == {"sip.provider_port": 5260}
    assert site.store.setting_info()["sip.provider_port"][1] == "bjones"
    assert "Settings saved (1): they go in service with “Apply Config”." in status_box(site.client.get("/ui/settings/sip"))
    assert any("bjones saved “SIP Settings”: sip.provider_port = 5260" in r.getMessage() for r in caplog.records)
    assert site.state.current().sip.provider_port == 5260  # what “Apply Config” takes, without a restart
    assert site.state.cfg.sip.provider_port == 5160


def test_values_are_checked_as_at_start_with_a_message_under_the_field(site):
    for changes, message in (
        ({"sip-provider-port": "80"}, "A port number from 1024 to 65535."),
        ({"sip-rtp-first": "soon"}, "A port number from 1024 to 65535."),
        ({"sip-cucm-port-count": "0"}, "A number from 1 to"),
        ({"sip-cucm-nodes": "cucm.example.net"}, "One IPv4 address per line, 8 at most."),
        ({"sip-gateway-ip": "2001:db8::1"}, "Type an IPv4 address, or nothing."),
        ({"sip-external-address": "https://stm.example.net"}, "Type an address or a name, or nothing."),
        ({"sip-local-networks": "10.0.0.0/33"}, "One IPv4 network per line, like 10.0.0.0/8."),
        ({"sip-emergency-numbers": "112;x y"}, "Numbers of 2 to 6 digits, one per line."),
        # Rules between several settings (fields.WHOLE_PROBLEMS).
        ({"sip-provider-port": "5071"}, "The provider ports, the CUCM ports and the media ports must all be different."),
        ({"sip-rtp-last": "10000"}, "The last media port must come after the first one."),
        ({"sip-cucm-port-first": "65530"}, "The CUCM ports go past 65535."),
    ):
        response = save(site, "sip", **changes)
        assert response.status_code == 400 and under_a_field(response, message), (changes, status_box(response))
        assert "Nothing was saved." in status_box(response)
    assert site.store.settings() == SET


def test_a_setting_goes_back_to_its_default(site):
    site.store.set_settings({"sip.provider_tls_port": 5161}, by="jdoe")
    assert save(site, "sip", revert="sip.provider_port").status_code == 303
    assert site.store.settings() == {"sip.provider_tls_port": 5161}  # the other setting stays
    assert re.search(r"Provider Port \(UDP and TCP\) .*?Value: default", words(site.client.get("/ui/settings/sip")))


def test_a_page_saved_over_newer_settings_is_refused_with_the_fresh_values(site):
    shown = site.client.get("/ui/settings/sip")
    site.store.set_settings({"sip.gateway_ip": "192.0.2.10"}, by="jdoe")  # another admin, meanwhile
    response = site.client.post("/ui/settings/sip/save", data={**form_of(shown), "sip-provider-port": "5260"},
                                headers=ORIGIN)
    assert response.status_code == 409
    assert "These settings were changed meanwhile by jdoe: nothing was saved." in status_box(response)
    assert 'value="192.0.2.10"' in response.text and site.store.settings() == {**SET, "sip.gateway_ip": "192.0.2.10"}
    assert save(site, "sip", **{"sip-provider-port": "5260"}).status_code == 303  # from the fresh page
    assert site.store.settings() == {"sip.provider_port": 5260, "sip.gateway_ip": "192.0.2.10"}


def test_forms_need_a_session_their_origin_and_their_tokens(site):
    shown = site.client.get("/ui/settings/sip")
    data = {**form_of(shown), "sip-provider-port": "5260"}
    save_path = "/ui/settings/sip/save"
    assert site.client.post(save_path, data=data, headers={"Origin": "https://evil.example"}).status_code == 403
    assert site.client.post(save_path, data={**data, "csrf": "nope"}, headers=ORIGIN).status_code == 403
    assert site.store.settings() == SET
    assert site.client.post(save_path, data=data, headers=ORIGIN).status_code == 303
    resent = site.client.post(save_path, data=data, headers=ORIGIN)  # a double click
    assert resent.status_code == 303 and site.store.setting_info()["sip.provider_port"][1] == "bjones"
    assert "This form was already sent" in status_box(site.client.get(resent.headers["location"]))
    site.client.cookies.clear()
    assert site.client.post(save_path, data=data, headers=ORIGIN).headers["location"] == LOGIN


def test_only_pages_with_a_form_use_up_a_form_token(site):
    """Pages without a form, shown many times, never push out the token of a settings page
    still open in another tab."""
    shown = site.client.get("/ui/settings/sip")
    for _ in range(60):
        assert site.client.get("/ui/about").status_code == 200
    saved = site.client.post("/ui/settings/sip/save", data={**form_of(shown), "sip-provider-port": "5260"},
                             headers=ORIGIN)
    assert saved.status_code == 303 and site.store.settings() == {"sip.provider_port": 5260}


def test_the_page_says_when_the_saved_settings_cannot_be_read(site):
    with site.store._write(bump=False) as db:  # by hand: no page saves this
        db.execute("INSERT INTO setting (key, value, set_at, set_by) VALUES ('sip.rtp_last', '9', '', NULL)")
    page = site.client.get("/ui/settings/sip")
    assert page.status_code == 200 and "do not give a valid configuration" in status_box(page)
    assert site.state.current().sip == site.state.cfg.sip  # the ones of the start stay in force
