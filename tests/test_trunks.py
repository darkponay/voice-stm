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

from ciscostm import generator
from ciscostm.asterisk import Asterisk, AsteriskError, Cli, Live, parse_contacts, parse_groups, parse_registrations
from ciscostm.config import SipConfig
from ciscostm.store import Store
from ciscostm.trunks import BY_IP, Trunk, TrunkError, Trunks, check, new_trunk
from tests.test_settings_web import form_of
from tests.test_web import BASE, ORIGIN, login, web  # noqa: F401 (the fixture)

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
    s = Store(tmp_path / "cisco-stm.db")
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
    cli.asterisk = Asterisk(tmp_path / "cisco-stm.db", Trunks(store), cli, run=tmp_path / "run", start_seconds=0, load_seconds=0)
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
    monkeypatch.setattr("ciscostm.asterisk.subprocess.run", lambda *a, **k: answer)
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
    monkeypatch.setattr("ciscostm.web.trunks.SETTLE_SECONDS", 0)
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


def add(client, **changes):
    shown = client.get("/ui/trunks/new?provider=generic")
    data = {**form_of(shown), "name": "Provider A", "username": "33100000000", "password": SECRET,
            "server": "sip.example.net", "main-number": "+33 1 23 45 67 89", **changes}
    return client.post("/ui/trunks/new", data=data, headers=ORIGIN)


def apply(client, **more):
    form = re.search(r'id="applyform">.*?</form>', client.get("/ui/trunks").text, re.S).group(0)
    return client.post("/ui/trunks/apply", data={**dict(re.findall(r'name="(\w+)" value="([^"]*)"', form)), **more},
                       headers=ORIGIN)


def test_add_apply_change_and_delete_a_trunk(site):
    client, state = site
    assert "No trunk yet." in client.get("/ui/trunks").text
    assert "OVHcloud" in client.get("/ui/trunks/new").text
    added = add(client)
    assert added.status_code == 303 and added.headers["location"] == f"{BASE}/trunks/1", added.text[-3000:]
    page = client.get("/ui/trunks/1").text
    assert "Add successful" in page and "Not applied yet" in page and "To Set in Cisco Unified CM Administration" in page
    assert "+33123456789" in page and "STM-Provider-A" in page
    assert apply(client).status_code == 303
    page = client.get("/ui/trunks").text
    assert "The configuration is in service." in page and "Not applied yet" not in page
    assert "Nothing to apply" in (apply(client), client.get("/ui/trunks").text)[1]
    data = {**form_of(client.get("/ui/trunks/1")), "max-calls": "7"}
    assert client.post("/ui/trunks/1/save", data=data, headers=ORIGIN).status_code == 303
    assert Trunks(state.store).get(1).max_calls == 7 and Trunks(state.store).password(1) == SECRET
    old = client.post("/ui/trunks/1/save", data=data, headers=ORIGIN)
    assert old.status_code in (303, 409)  # the page's form was used once already: nothing saved twice
    form = form_of(client.get("/ui/trunks/1"))
    asked = client.post("/ui/trunks/1/delete", data=form, headers=ORIGIN)
    assert asked.status_code == 200 and "permanently delete" in asked.text and Trunks(state.store).get(1)
    confirm = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', asked.text))
    assert client.post("/ui/trunks/1/delete", data=confirm, headers=ORIGIN).status_code == 303
    assert Trunks(state.store).all() == [] and Trunks(state.store).password(1) == ""


def test_a_password_never_follows_another_server(site):
    client, state = site
    add(client)
    data = {**form_of(client.get("/ui/trunks/1")), "server": "sip.example.org"}
    refused = client.post("/ui/trunks/1/save", data=data, headers=ORIGIN)
    assert refused.status_code == 400 and "type the password again" in refused.text
    assert Trunks(state.store).get(1).server == "sip.example.net"


def test_bad_values_are_said_under_their_field_and_nothing_is_saved(site):
    client, state = site
    refused = add(client, server="sip:x", password="", **{"main-number": "0123456789", "max-calls": "many"})
    assert refused.status_code == 400
    for text in ("Type the full international number", "without sip: or a port", "this trunk registers with it",
                 "A number of calls from 1 to 1000."):
        assert text in refused.text, text
    assert Trunks(state.store).all() == []


def test_a_restart_of_asterisk_is_asked_first(site):
    client, state = site
    state.store.set_settings({"sip.provider_port": 5160}, by="bjones")
    asked = apply(client)
    assert asked.status_code == 200 and "calls in progress on every trunk will be cut" in asked.text
    assert state.asterisk.cli.starts == 0
    confirm = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', asked.text))
    assert client.post("/ui/trunks/apply", data=confirm, headers=ORIGIN).status_code == 303
    assert state.asterisk.cli.starts == 1 and "Asterisk was started again" in client.get("/ui/trunks").text


def test_the_result_of_a_slow_apply_config_shows_on_a_later_page(site, monkeypatch):
    client, state = site
    add(client)
    monkeypatch.setattr("ciscostm.web.views.APPLY_WAIT_SECONDS", 0.1)
    gate, real = threading.Event(), state.asterisk.apply
    monkeypatch.setattr(state.asterisk, "apply", lambda cfg: gate.wait(20) and real(cfg))
    with client:  # one event loop, as the service's: the work outlives its page
        try:
            assert apply(client).status_code == 303
            assert "The configuration is in service." not in client.get("/ui/trunks").text
        finally:
            gate.set()
        for _ in range(100):
            page = client.get("/ui/trunks").text
            if "The configuration is in service." in page:
                break
            time.sleep(0.05)
    assert "The configuration is in service." in page


def test_a_refusal_of_asterisk_is_shown(site):
    client, state = site
    add(client)
    state.asterisk.cli.refuse = "trunk-1"
    apply(client)
    assert "The previous configuration is back in service" in client.get("/ui/trunks").text


def test_the_sip_settings_page_applies_too(site):
    client, state = site
    state.store.set_settings({"sip.cucm_nodes": ["192.0.2.11"]}, by="bjones")
    add(client)
    page = client.get("/ui/settings/sip").text
    assert "is not in service yet" in page
    form = re.search(r'<form method="post" action="([^"]*)" id="extraform">(.*?)</form>', page, re.S)
    assert form.group(1) == f"{BASE}/trunks/apply"
    done = client.post("/ui/trunks/apply", data=dict(re.findall(r'name="(\w+)" value="([^"]*)"', form.group(2))),
                       headers=ORIGIN)
    assert done.status_code == 303 and done.headers["location"] == f"{BASE}/settings/sip"
