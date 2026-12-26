"""The SIP trunks: their checks, their table, Asterisk's files (generator.py), “Apply Config” with its way back
(asterisk.py, on an Asterisk of these tests), and their pages. A trunk's password is searched for in every response
and every log record. deploy/check-asterisk.sh checks the same files with the real Asterisk."""

from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time

import pytest
from voiceapps_client import texts

from tests.test_web import BASE, ORIGIN, add_trunk, csrf_of, login, press, session_of, show, web  # noqa: F401 (the fixture)
from voicestm import generator
from voicestm.asterisk import Asterisk, AsteriskError, Cli, Live, parse_contacts, parse_groups, parse_registrations
from voicestm.config import SipConfig
from voicestm.store import Store
from voicestm.trunks import BY_IP, Trunk, TrunkError, Trunks, check, new_trunk
from voicestm.web import trunks as pages

SECRET = "Pr0vider;pass"
SIP = SipConfig(gateway_ip="192.0.2.10", cucm_nodes=("192.0.2.11", "192.0.2.12"))
GOOD = Trunk(name="Provider A", username="33100000000", server="sip.example.net", main_number="33123456789",
             numbers=("33123456700-33123456702",), cucm_port=5071)


def section(text: str, name: str) -> dict[str, list[str]]:
    """The options of the sections of this name (each a list: some are repeated)."""
    body = "\n".join(re.findall(rf"^\[{re.escape(name)}\]\n(.*?)(?=^\[|\Z)", text, re.S | re.M))
    assert body, name
    out: dict[str, list[str]] = {}
    for line in body.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            out.setdefault(key.strip(), []).append(value.lstrip(">").strip())
    return out


# ----- checks -------------------------------------------------------------------------------------


def test_a_good_trunk_has_no_error():
    assert check(GOOD, SIP) == {}
    assert GOOD.all_numbers() == ["33123456700", "33123456701", "33123456702", "33123456789"]
    assert new_trunk("ovh").server == "siptrunk.ovh.net"


@pytest.mark.parametrize("field, value", [
    ("name", ""), ("name", "a\nb"), ("name", "[x]"), ("username", ""), ("username", "a@b"), ("username", "a;b"),
    ("auth_username", "a b"), ("server", "sip:x"), ("server", "x.example.net:5060"), ("server", "999.1.1.1"),
    ("domain", "x/y"), ("outbound_proxy", "a b"), ("port", 0), ("expiration", 5), ("match_addresses", ("0.0.0.0/0",)),
    ("match_addresses", ("a b",)), ("srtp", True), ("codecs", ()), ("codecs", ("x",)), ("max_calls", 0),
    ("main_number", "0123456789"), ("main_number", ""), ("numbers", ("33123456799-33123456700",)),
    ("numbers", ("33100000000-33199999999",)), ("numbers", ("abc",)), ("blocked_prefixes", ("33x",)),
    ("country_code", "0"), ("intl_prefix", "+"), ("national_prefix", "abc"), ("cucm_port", 6000), ("dtmf", "x"),
    ("transport", "sctp"), ("provider_format", "x"), ("caller_id_method", "x"), ("did_source", "x"),
])
def test_what_would_break_a_file_or_a_call_is_refused(field, value):
    assert field in check(dataclasses.replace(GOOD, **{field: value}), SIP)


# ----- the table ----------------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "voice-stm.db")
    yield s
    s.close()


def test_a_trunk_is_kept_with_its_password_apart(store):
    trunks = Trunks(store)
    id = trunks.save(GOOD, SIP, "bjones", SECRET)
    kept = trunks.get(id)
    assert dataclasses.replace(kept, id=0, set_at="", set_by=None) == GOOD and kept.set_by == "bjones"
    assert trunks.password(id) == SECRET and SECRET not in repr(kept)
    trunks.save(dataclasses.replace(kept, name="Provider B"), SIP, "jdoe")
    assert trunks.get(id).name == "Provider B" and trunks.password(id) == SECRET  # not typed: kept
    trunks.delete(id)
    assert trunks.all() == [] and trunks.password(id) == ""


def test_each_trunk_gets_a_cucm_port_of_its_own(store):
    trunks, sip = Trunks(store), dataclasses.replace(SIP, cucm_port_count=2)
    free = dataclasses.replace(GOOD, cucm_port=None)
    assert [trunks.get(trunks.save(dataclasses.replace(free, name=n), sip, None)).cucm_port for n in "AB"] == [5071, 5072]
    with pytest.raises(TrunkError, match="Every CUCM port is taken"):
        trunks.save(dataclasses.replace(free, name="C"), sip, None)
    with pytest.raises(TrunkError, match="uses the CUCM port 5071"):
        trunks.save(dataclasses.replace(GOOD, name="C"), sip, None)
    with pytest.raises(TrunkError, match="already a trunk named"):
        trunks.save(dataclasses.replace(GOOD, name="a", cucm_port=5073), SIP, None)


# ----- Asterisk's files ---------------------------------------------------------------------------


def files(trunks, sip=SIP):
    return generator.render(sip, trunks, prefix="/opt/a", state="/var/a", run="/run/a", etc="/var/a/etc")


def test_a_registered_trunk():
    text = files([(1, GOOD, SECRET)])["trunks.conf"]
    auth = section(text, "trunk-1-auth")
    assert auth["username"] == ["33100000000"] and auth["password"] == [r"Pr0vider\;pass"]  # ";" starts a comment
    reg = section(text, "trunk-1-reg")
    assert reg["line"] == ["yes"] and reg["endpoint"] == ["trunk-1"] and reg["server_uri"][0].startswith("sip:sip.example.net")
    assert section(text, "trunk-1")["identify_by"] == ["ip"]  # never by the name a caller gives
    assert section(text, "trunk-1")["allow_transfer"] == ["no"]


def test_a_trunk_by_ip_address_does_not_register():
    text = files([(1, dataclasses.replace(GOOD, auth_mode=BY_IP, username=""), "")])["trunks.conf"]
    assert "[trunk-1-reg]" not in text and "[trunk-1-auth]" not in text and "[trunk-1]" in text


def test_only_cucms_nodes_may_call_out():
    text = files([(1, GOOD, SECRET)])["trunks.conf"]
    matches = [m for name in re.findall(r"^\[(cucm[\w-]*)\]", text, re.M) for m in section(text, name).get("match", [])]
    assert set(matches) == {"192.0.2.11", "192.0.2.12"}


def test_every_cucm_port_is_open_before_its_trunk_exists():
    """A new trunk then needs no restart of Asterisk."""
    none, one = files([]), files([(1, GOOD, SECRET)])
    assert {n for n in one if one[n] != none[n]} == {"trunks.conf", "extensions.conf"}
    assert all(f":{port}" in none["transports.conf"] for port in SIP.pool())


def test_the_next_cucm_node_is_tried_when_one_is_down_or_refuses():
    """A node just gone refuses the connection: CONGESTION, not CHANUNAVAIL (seen with tests/call_lab.sh)."""
    dialplan = files([(1, GOOD, SECRET)])["extensions.conf"]
    assert dialplan.index("@cucm-1-n1,") < dialplan.index('!= "CONGESTION"') < dialplan.index("@cucm-1-n2,")


def test_the_expected_endpoints_are_in_the_file():
    active = [(1, GOOD, SECRET), (2, dataclasses.replace(GOOD, name="B", cucm_port=5072), "")]
    text = files(active)["trunks.conf"]
    for name in generator.expected_endpoints(SIP, active):
        assert "endpoint" in {v for body in re.findall(rf"^\[{name}\]\n(.*?)(?=^\[|\Z)", text, re.S | re.M)
                              for v in re.findall(r"^type\s*=\s*(\w+)", body, re.M)}, name


def test_nothing_typed_can_add_a_line():
    with pytest.raises(ValueError):
        generator.esc("a\n[evil]")


def test_the_warnings():
    assert generator.warnings(SipConfig(), []) == []
    assert "No CUCM node" in generator.warnings(SipConfig(), [(1, GOOD, "")])[0]
    same = generator.warnings(SIP, [(1, GOOD, ""), (2, dataclasses.replace(GOOD, name="B"), "")])
    assert len(same) == 1 and "same address" in same[0]


def test_what_to_set_in_cucm():
    steps = generator.cucm_steps(SIP, GOOD)
    trunk = dict(next(v for title, _menu, v in steps if title == "SIP Trunk"))
    assert trunk["Destination Address"] == "192.0.2.10" and trunk["Destination Port"] == "5071"
    assert trunk["Device Name"] == "STM-Provider-A"


# ----- “Apply Config” -----------------------------------------------------------------------------


class FakeCli:
    """An Asterisk that loads what is in its folder, unless told to refuse a trunk."""

    def __init__(self):
        self.asterisk = None
        self.up, self.starts = True, 0
        self.comes_back = True
        self.refuse = ""
        self.commands = []

    def run(self, command):
        self.commands.append(command)
        if command == "core stop now":
            self.starts += 1
            if self.comes_back:
                self.asterisk.run.mkdir(parents=True, exist_ok=True)
                (self.asterisk.run / "asterisk.pid").write_text(str(100 + self.starts), encoding="ascii")
            return ""
        if command == "core waitfullybooted":
            return "Asterisk has fully booted.\n"
        if not self.up:
            raise AsteriskError("Asterisk is not running")
        text = self.asterisk._written("trunks.conf") or ""
        if command == "pjsip show endpoints":
            names = [n for n in re.findall(r"^\[([\w-]+)\]\ntype\s*=\s*endpoint", text, re.M) if n != self.refuse]
            return "".join(f" Endpoint:  {n}    Not in use    0 of inf\n" for n in names)
        return ""


@pytest.fixture
def lab(store, tmp_path):
    cli = FakeCli()
    cli.asterisk = Asterisk(tmp_path / "voice-stm.db", Trunks(store), cli, run=tmp_path / "run", start_seconds=0, load_seconds=0)
    return cli.asterisk


def cfg_of(sip):
    return type("Cfg", (), {"sip": sip})()


def test_the_first_files_then_only_apply_changes_them(lab):
    cfg = cfg_of(SIP)
    assert lab.prepare(cfg) and lab.changed(cfg) == set()
    id = lab.trunks.save(GOOD, SIP, "bjones", SECRET)
    trunk = lab.trunks.get(id)
    assert not lab.prepare(cfg)  # Asterisk started again: the last files applied stay
    assert lab.changed(cfg) == {"trunks.conf", "extensions.conf"} and lab.status(trunk)[0] == "Not applied yet"
    assert lab.apply(cfg) is False and lab.cli.starts == 0
    assert lab.changed(cfg) == set() and lab.in_service(trunk)


def test_a_port_starts_asterisk_again(lab):
    lab.prepare(cfg_of(SIP))
    assert lab.apply(cfg_of(dataclasses.replace(SIP, provider_port=5160))) is True and lab.cli.starts == 1


def test_the_old_asterisk_still_answering_is_not_taken_for_the_new_one(lab):
    """Seen on a real one: it answers for a moment while it stops."""
    lab.prepare(cfg_of(SIP))
    before = {n: lab._written(n) for n in lab.wanted(cfg_of(SIP))}
    lab.cli.comes_back = False
    with pytest.raises(AsteriskError, match="did not start again"):
        lab.apply(cfg_of(dataclasses.replace(SIP, provider_port=5160)))
    assert {n: lab._written(n) for n in before} == before


def test_an_asterisk_still_starting_is_not_ready(monkeypatch, tmp_path):
    answer = type("Done", (), {"returncode": 0, "stdout": "No such command 'core show version' (type ...)"})()
    monkeypatch.setattr("voicestm.asterisk.subprocess.run", lambda *a, **k: answer)
    with pytest.raises(AsteriskError, match="is starting"):
        Cli(tmp_path).run("core show version")


def test_a_refused_configuration_is_taken_back(lab):
    cfg = cfg_of(SIP)
    lab.prepare(cfg)
    before = {n: lab._written(n) for n in lab.wanted(cfg)}
    id = lab.trunks.save(GOOD, SIP, "bjones", SECRET)
    lab.cli.refuse = f"trunk-{id}"
    with pytest.raises(AsteriskError, match=f"did not load trunk-{id}. The previous configuration is back in service"):
        lab.apply(cfg)
    assert {n: lab._written(n) for n in before} == before and not lab.busy


def test_nothing_is_written_while_asterisk_is_down(lab):
    cfg = cfg_of(SIP)
    lab.prepare(cfg)
    lab.trunks.save(GOOD, SIP, "bjones", SECRET)
    lab.cli.up = False
    with pytest.raises(AsteriskError, match="not running"):
        lab.apply(cfg)
    assert "trunk-1" not in lab._written("trunks.conf")


def test_two_admins_do_not_apply_at_once(lab):
    lab.prepare(cfg_of(SIP))
    with lab._lock, pytest.raises(AsteriskError, match="Another administrator"):
        lab.apply(cfg_of(SIP))


def test_what_asterisk_says_is_read():
    regs = parse_registrations("""
 <Registration/ServerURI..............................>  <Auth....................>  <Status.......>
==========================================================================================
 trunk-1-reg/sip:sip.example.net                         trunk-1-auth      Registered        (exp. 1700s)
 trunk-2-reg/sip:sip.example.org                         trunk-2-auth      Rejected          (exp. 20s)
""")
    assert regs == {1: "Registered", 2: "Rejected"}
    assert parse_contacts("  Contact:  cucm-1-n1/sip:192.0.2.11:5071;transport=tcp  0123abcd Avail    1.234\n"
                          "  Contact:  trunk-1/sip:sip.example.net                  89abcdef Unavail  nan\n") == {
        "cucm-1-n1": "Avail", "trunk-1": "Unavail"}
    assert parse_groups("Channel  Group  Category\nPJSIP/trunk-1-0001   trunk1   stm\nPJSIP/x-2   trunk1   stm\n") == {1: 2}


@pytest.mark.parametrize("live, text, icon", [
    (Live(1, "", {1: "Registered"}, {"cucm-1-n1": "Avail"}), "Registered", "ok"),
    (Live(1, "", {1: "Registered"}, {"cucm-1-n1": "Unavail", "cucm-1-n2": "Avail"}), "Registered", "ok"),
    (Live(1, "", {1: "Registered"}, {"cucm-1-n1": "Unavail"}), "CUCM does not answer", "warning"),
    (Live(1, "", {1: "Registered"}, {}), "No CUCM node", "warning"),
    (Live(1, "", {1: "Rejected"}, {"cucm-1-n1": "Avail"}), "Refused by the provider", "error"),
    (Live(1, "", {1: "Unregistered"}, {}), "Not registered", "error"),
    (Live(1, "Asterisk is not running"), "Asterisk is not running", "error"),
])
def test_the_status_of_a_trunk(lab, live, text, icon):
    id = lab.trunks.save(GOOD, SIP, None, SECRET)
    lab.prepare(cfg_of(SIP))
    lab.live = live
    shown = lab.status(lab.trunks.get(id))
    assert shown[0].startswith(text) and shown[1] == icon


# ----- the pages ----------------------------------------------------------------------------------


@pytest.fixture
def site(web, monkeypatch, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    client, state, *_ = web
    state.asterisk.cli = FakeCli()
    state.asterisk.cli.asterisk = state.asterisk
    state.asterisk.start_seconds = state.asterisk.load_seconds = 0
    state.asterisk.run = state.asterisk.state / "run"
    monkeypatch.setattr("voicestm.web.trunks.SETTLE_SECONDS", 0)
    state.asterisk.prepare(state.current())
    seen, real = [], client.request

    def request(*args, **kwargs):
        seen.append(real(*args, **kwargs))
        return seen[-1]

    monkeypatch.setattr(client, "request", request)
    login(client)
    yield client, state
    assert not [r.request.url for r in seen if SECRET in r.text or SECRET in str(r.request.url)]
    assert not [r for r in caplog.get_records("call") if SECRET in r.getMessage() + (r.exc_text or "")]


def add(client, **typed):
    return add_trunk(client, password=typed.pop("password", SECRET), **typed)


def apply(client):
    return press(client, show(client, "/trunks"), "Apply Config")


def test_add_apply_change_and_delete_a_trunk(site):
    client, state = site
    trunks = Trunks(state.store)
    state.store.set_settings({"sip.cucm_nodes": ["192.0.2.11"]}, by="bjones")
    assert show(client, "/trunks").empty == "No trunk yet."
    page = add(client)
    assert page.url.endswith("/ui/trunks/1") and page.title == "Trunk Configuration"
    assert page.status == [("info", texts.ADDED), ("warning", pages.TO_APPLY)]
    assert page.toolbar == page.bottom == ["Save", "Delete", "Copy", "Apply Config", "Add New"]
    assert page.values["SIP Trunk Status"].endswith("Not applied yet") and page.values["Main Number"] == "+33123456789"
    assert "STM-Provider-A" in page.groups["To Set in Cisco Unified CM Administration"].text
    assert apply(client).status == [("info", pages.APPLY_SENT), ("info", pages.APPLIED)]
    assert "Not applied yet" not in show(client, "/trunks/1").values["SIP Trunk Status"]
    assert apply(client).status == [("info", pages.NOTHING_TO_APPLY)]
    # A change, sent twice: done once.
    page = show(client, "/trunks/1")
    assert press(client, page, "Save", max_calls="7").status[0] == ("info", texts.UPDATED)
    assert trunks.get(1).max_calls == 7 and trunks.password(1) == SECRET
    assert ("warning", texts.FORM_USED) in press(client, page, "Save", max_calls="8").status
    assert trunks.get(1).max_calls == 7
    # Delete asks first, and says what is lost.
    asked = press(client, show(client, "/trunks/1"), "Delete")
    assert asked.toolbar == asked.bottom == ["Delete", "Cancel"] and asked.values["Name"] == "Provider A"
    assert asked.status == [("warning", texts.delete_one("Trunk")), *pages.LOST] and trunks.get(1)
    assert press(client, asked, "Cancel").url.endswith("/ui/trunks/1") and trunks.get(1)
    done = press(client, asked, "Delete")
    assert done.status[0] == ("info", texts.DELETED) and done.title == "Find and List Trunks"
    assert trunks.all() == [] and trunks.password(1) == ""


def test_the_provider_is_chosen_first(site):
    client, _ = site
    page = show(client, "/trunks/new")
    assert page.title == "Add a New Trunk" and page.toolbar == ["Next"] and page.focus == "provider"
    refused = press(client, page, "Next")
    assert refused.problems == {"provider": texts.required("Provider")} and refused.status[0][0] == "error"
    page = press(client, page, "Next", provider="ovh")
    assert page.title == "Trunk Configuration" and page.focus == "name" and page.toolbar == page.bottom == ["Save"]
    assert page.values["Provider"] == "OVHcloud" and page.values["Server"] == "siptrunk.ovh.net"
    assert page.values["Numbers Sent to the Provider"] == "0033123456789"
    assert press(client, page, "Save", name="OVH").values["Provider"] == "OVHcloud"  # refused: still this provider
    assert "Choose one" in show(client, "/trunks/new", provider="nobody").problems["provider"]


def test_a_copy_has_every_value_but_the_name_the_password_and_the_port(site):
    client, state = site
    add(client, max_calls="7", codecs=["g722"], blocked_prefixes="33899", allow_international="1")
    page = press(client, show(client, "/trunks/1"), "Copy")
    assert page.status[0][0] == "info" and "copy of “Provider A”" in page.status[0][1] and page.focus == "name"
    assert page.values["Name"] == page.values["CUCM Port"] == page.values["Password"] == ""
    refused = press(client, page, "Save", name="Provider B")
    assert refused.problems == {"password": texts.required("Password")}
    press(client, page := show(client, "/trunks/1/copy"), "Save", name="Provider B", password="An0ther",
          password_confirm="An0ther")
    first, second = Trunks(state.store).get(1), Trunks(state.store).get(2)
    assert dataclasses.replace(second, id=1, name=first.name, cucm_port=first.cucm_port, set_at=first.set_at) == first
    assert second.cucm_port == 5072 and Trunks(state.store).password(1) == SECRET
    assert show(client, "/trunks/99/copy").status_code == 404


def test_what_does_not_change_is_not_saved(site):
    client, state = site
    add(client)
    before = Trunks(state.store).get(1)
    assert press(client, show(client, "/trunks/1"), "Save").status[0] == ("info", texts.NO_CHANGE)
    assert Trunks(state.store).get(1) == before  # its date too
    # The same password typed again is a change: nobody can see that it is the same.
    page = press(client, show(client, "/trunks/1"), "Save", password=SECRET, password_confirm=SECRET)
    assert page.status[0] == ("info", texts.UPDATED)


def test_a_password_never_follows_another_server(site):
    client, state = site
    add(client)
    for typed in ({"server": "sip.example.org"}, {"port": "5080"}, {"username": "33100000001"}, {"auth_username": "x"},
                  {"domain": "example.org"}, {"outbound_proxy": "proxy.example.org"}):
        refused = press(client, show(client, "/trunks/1"), "Save", **typed)
        assert refused.status_code == 400 and refused.problems == {"password": pages.PASSWORD_AGAIN}, typed
    assert Trunks(state.store).get(1).server == "sip.example.net"
    page = press(client, show(client, "/trunks/1"), "Save", server="sip.example.org", password="An0ther",
                 password_confirm="An0ther")
    assert page.status[0] == ("info", texts.UPDATED) and Trunks(state.store).password(1) == "An0ther"
    # Nor by way of a trunk without registration, whose server changes without a password.
    page = press(client, show(client, "/trunks/1"), "Save", auth_mode=BY_IP, server="sip.example.com")
    assert page.status[0] == ("info", texts.UPDATED)
    refused = press(client, show(client, "/trunks/1"), "Save", auth_mode="register")
    assert refused.status_code == 400 and refused.problems == {"password": pages.PASSWORD_AGAIN}


def test_numbers_may_have_spaces_and_prefixes_may_not(site):
    client, state = site
    page = add(client, numbers="+33 1 23 45 67 00\n33123456710 - 33123456719")
    assert page.status[0] == ("info", texts.ADDED)
    assert Trunks(state.store).get(1).numbers == ("33123456700", "33123456710-33123456719")
    refused = press(client, show(client, "/trunks/1"), "Save", blocked_prefixes="+33 899")  # never 33 alone: all of France
    assert refused.problems == {"blocked-prefixes": texts.not_valid("Blocked Prefixes", "One prefix per line, without spaces.")}


def test_an_id_that_no_trunk_can_have(site):
    client, _state = site
    assert client.get(f"/ui/trunks/{'9' * 30}", headers={"Accept": "text/html"}).status_code == 404


def test_a_password_is_typed_twice_and_never_comes_back(site):
    client, state = site
    refused = add(client, password_confirm="Pr0vider")
    assert refused.status_code == 400 and refused.problems == {"password": texts.not_the_same("Password")}
    assert ("warning", texts.NOT_KEPT) in refused.status and refused.values["Name"] == "Provider A"
    for wrong in (" spaces ", "a\x7fb"):
        assert "control characters, or spaces" in add(client, password=wrong).problems["password"]
    assert Trunks(state.store).all() == []
    page = add(client)
    assert dict(page.form()[2])["password"] == "" and "by bjones" in page.groups["Provider Account Information"].text


def test_bad_values_are_said_under_their_field_and_nothing_is_saved(site):
    client, state = site
    refused = add(client, server="sip:x", password="", main_number="0123456789", max_calls="many", codecs=None)
    assert refused.status_code == 400 and refused.focus == "password"
    for name, reason in (("main-number", "Type the full international number"), ("server", "without sip: or a port"),
                         ("password", "Password - is Required."), ("max-calls", "must be a number."),
                         ("codecs", "Codecs - is Required.")):
        assert reason in refused.problems[name], (name, refused.problems)
    assert len(refused.problems) == 5 and refused.values["Server"] == "sip:x"
    assert refused.status == [("error", "Add failed. Please correct the values of these fields: Password, Server, "
                                        "Main Number, Maximum Calls, Codecs.")]
    assert add(client, username="").problems == {"username": texts.required("User Name")}
    assert "Choose one" in add(client, transport="sctp").problems["transport"]
    assert Trunks(state.store).all() == []


def test_a_name_and_a_port_belong_to_one_trunk(site):
    client, state = site
    add(client)
    refused = add(client)
    assert refused.status_code == 409 and refused.problems == {"name": texts.not_unique("Name")}
    refused = add(client, name="Provider B", cucm_port="5071")
    assert refused.problems == {"cucm-port": texts.not_unique("CUCM Port")} and refused.values["Name"] == "Provider B"
    state.store.set_settings({"sip.cucm_port_count": 1})
    full = add(client, name="Provider B")
    assert full.status[0][1].startswith("Add failed. Every CUCM port is taken: raise “Number of CUCM Ports”")
    assert [t.name for t in Trunks(state.store).all()] == ["Provider A"]


@pytest.mark.parametrize("key, name", [("enabled", "Enabled"), ("allow_international", "Allow International Calls"),
                                       ("srtp", "Encrypted Media (SRTP)"), ("t38", "T.38 Fax")])
def test_a_box_is_ticked_unticked_or_not_there(site, key, name):
    client, state = site
    add(client, transport="tls")
    for typed, value in (("1", True), (None, False), ("1", True)):
        page = press(client, show(client, "/trunks/1"), "Save", **{key: typed})
        assert getattr(Trunks(state.store).get(1), key) is value and page.values[name] == ("Yes" if value else "No")
    # A form without the box changes nothing of it.
    data = [(n, v) for n, v in show(client, "/trunks/1").form()[2] if n != key.replace("_", "-")]
    data = {**dict(data), "codecs": ["", "alaw"], "max-calls": "9", "action": "save"}
    assert client.post("/ui/trunks/1/save", data=data, headers=ORIGIN).status_code == 303
    assert Trunks(state.store).get(1).max_calls == 9 and getattr(Trunks(state.store).get(1), key) is True


def test_a_trunk_saved_by_another_administrator_is_not_written_over(site):
    client, state = site
    add(client)
    page, trunks = show(client, "/trunks/1"), Trunks(state.store)
    trunks.save(dataclasses.replace(trunks.get(1), max_calls=5), state.current().sip, "jdoe")
    refused = press(client, page, "Save", max_calls="9")
    assert refused.status_code == 409 and refused.status[0] == ("error", texts.changed_meanwhile("This trunk", "jdoe"))
    assert refused.values["Maximum Calls"] == "5" and trunks.get(1).max_calls == 5


# ----- “Delete Selected” ----------------------------------------------------------------------------


def keys(client):
    """{the name of a trunk in the list: the value of its check box}"""
    return {row.first("a").text: row.first("input", name="selected").attrs["value"]
            for row in show(client, "/trunks").root.all("tr") if row.first("input", name="selected")}


def test_several_trunks_are_deleted_after_one_question(site, caplog):
    client, state = site
    for name in ("Provider A", "Provider B", "Provider C"):
        add(client, name=name)
    page, key = show(client, "/trunks"), keys(client)
    assert page.toolbar == page.bottom == ["Add New", "Select All", "Clear All", "Delete Selected", "Apply Config"]
    asked = press(client, page, "Delete Selected", tick=[key["Provider A"], key["Provider C"]])
    assert asked.status == [("warning", texts.delete_several("Trunks")), *pages.LOST]
    named = asked.groups["Trunks to Delete"].text
    assert "Provider A" in named and "Provider C" in named and "Provider B" not in named
    assert len(Trunks(state.store).all()) == 3
    done = press(client, asked, "Delete")
    assert done.status[0] == ("info", texts.records_deleted(2)) and [row[0] for row in done.rows] == ["Provider B"]
    assert Trunks(state.store).password(1) == "" and Trunks(state.store).password(2) == SECRET
    assert [r.getMessage() for r in caplog.records if "deleted the trunk" in r.getMessage()] == [
        "bjones deleted the trunk Provider A", "bjones deleted the trunk Provider C"]


def test_nothing_ticked_deletes_nothing(site):
    client, state = site
    add(client)
    page = press(client, show(client, "/trunks"), "Delete Selected")
    assert page.status[0] == ("error", texts.none_selected("Trunks")) and page.title == "Find and List Trunks"
    assert len(Trunks(state.store).all()) == 1


def test_a_new_trunk_with_the_number_of_a_deleted_one_is_not_deleted(site):
    """The database gives the number of a deleted trunk again: a page left open must not reach the new one."""
    client, state = site
    trunks = Trunks(state.store)
    add(client)
    add(client, name="Provider B")
    page, key = show(client, "/trunks"), keys(client)
    asked, one = press(client, page, "Delete Selected", tick=key.values()), show(client, "/trunks/2/delete")
    trunks.delete(2)
    add(client, name="Another one")
    assert trunks.get(2).name == "Another one"
    done = press(client, asked, "Delete")
    assert ("info", texts.records_deleted(1)) in done.status and ("error", texts.gone(2)) in done.status
    assert press(client, one, "Delete").status_code == 404
    assert [t.name for t in trunks.all()] == ["Another one"]
    # The same when the rows are ticked on an old page: the question is not asked for it.
    asked = press(client, show(client, "/trunks"), "Delete Selected", tick=[key["Provider B"]])
    assert asked.status[0] == ("error", texts.gone(2)) and asked.title == "Find and List Trunks" and trunks.get(2)


def test_every_row_of_the_longest_page_is_deleted_at_once(site):
    client, state = site
    trunks, many = Trunks(state.store), SipConfig(cucm_port_count=200)
    for i in range(200):
        trunks.save(dataclasses.replace(GOOD, name=f"trunk{i:03}", cucm_port=None), many, "test", SECRET)
    asked = press(client, show(client, "/trunks", rows="250"), "Delete Selected", tick=keys(client).values())
    assert len(asked.groups["Trunks to Delete"].all("td")) == 400
    assert press(client, asked, "Delete").status[0] == ("info", texts.records_deleted(200)) and trunks.all() == []


# ----- “Apply Config” on the pages ----------------------------------------------------------------


def test_a_restart_of_asterisk_is_asked_first(site):
    client, state = site
    state.store.set_settings({"sip.provider_port": 5160}, by="bjones")
    asked = apply(client)
    assert asked.status == [("warning", pages.RESTART_QUESTION)] and asked.values == {"Calls in Progress": "0"}
    assert asked.toolbar == ["Apply Config", "Cancel"] and state.asterisk.cli.starts == 0
    assert press(client, asked, "Cancel").title == "Find and List Trunks" and state.asterisk.cli.starts == 0
    assert press(client, asked, "Apply Config").status == [("info", pages.APPLY_SENT), ("info", pages.RESTARTED)]
    assert state.asterisk.cli.starts == 1


def test_the_result_of_a_slow_apply_config_shows_on_a_later_page(site, monkeypatch):
    client, state = site
    add(client)
    monkeypatch.setattr("voiceapps_client.pages.WAIT_SECONDS", 0.1)
    gate, real = threading.Event(), state.asterisk.apply
    monkeypatch.setattr(state.asterisk, "apply", lambda cfg: gate.wait(20) and real(cfg))
    with client:  # one event loop, as the service's: the work outlives its page
        try:
            assert ("warning", pages.APPLY_SLOW) in apply(client).status
            assert ("info", pages.APPLIED) not in show(client, "/trunks").status
        finally:
            gate.set()
        for _ in range(100):
            status = show(client, "/trunks").status
            if ("info", pages.APPLIED) in status:
                break
            time.sleep(0.05)
    assert ("info", pages.APPLIED) in status


def test_a_refusal_of_asterisk_is_shown(site):
    client, state = site
    add(client)
    state.asterisk.cli.refuse = "trunk-1"
    kind, text = apply(client).status[0]
    assert kind == "error" and "The previous configuration is back in service" in text


def test_apply_config_comes_back_to_its_page(site, web):  # noqa: F811
    client, state, _, admin = web
    state.store.set_settings({"sip.cucm_nodes": ["192.0.2.11"]}, by="bjones")
    add(client)
    for path in ("/settings/sip", "/trunks/1", "/trunks"):
        state.store.set_settings({"sip.emergency_numbers": ["112", f"11{len(path)}"]}, by="bjones")
        page = show(client, path)
        assert ("warning", pages.TO_APPLY) in page.status, path
        done = press(client, page, "Apply Config")
        assert done.url.endswith(f"/ui{path}") and ("info", pages.APPLIED) in done.status, path
    # Never an address that the form gives.
    for back in ("https://evil.example", "//evil.example", "99", "about"):
        fields = {"csrf": csrf_of(admin), "form": session_of(admin).new_form(), "back": back}
        assert client.post("/ui/trunks/apply", data=fields, headers=ORIGIN).headers["location"] == f"{BASE}/trunks", back
