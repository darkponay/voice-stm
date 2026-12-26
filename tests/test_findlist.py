"""Device > Trunk: the columns of the list, what sorts it and what is searched in it. How every list works (the pages, "Rows
per Page", the memory of the session, the rows that are ticked) is tested with the library, in voice-apps. "Delete Selected":
tests/test_trunks.py."""

from __future__ import annotations

from tests.test_web import BASE, login, show, web  # noqa: F401 (the fixture)
from voicestm.asterisk import Live
from voicestm.config import SipConfig
from voicestm.trunks import Trunk, Trunks


def add_trunks(state, *names, provider="generic"):
    """Trunks with these names, their servers, numbers and CUCM ports in this order."""
    trunks, sip = Trunks(state.store), SipConfig(cucm_port_count=40)
    start = len(trunks.all())
    for i, name in enumerate(names, start):
        trunks.save(Trunk(name=name, provider=provider, username="33100000000", server=f"sip{i:02}.example.net",
                          main_number=f"331234567{i:02}", numbers=(f"3347200{i:02}00",)), sip, "test", "Pr0vider")


def shown(page):
    """The names in the list, from top to bottom."""
    return [row[0] for row in page.rows]


def test_the_columns_and_the_buttons(web):  # noqa: F811
    client, state, *_ = web
    login(client)
    page = show(client, "/trunks")
    assert page.title == "Find and List Trunks" and page.empty == "No trunk yet." and page.related == []
    assert page.toolbar == page.bottom == ["Add New", "Apply Config"]  # nothing to select
    add_trunks(state, "Paris")
    state.asterisk.live = Live(1, "", {}, {}, {1: 3})
    page = show(client, "/trunks")
    assert page.headings == ["Name", "Provider", "Main Number", "CUCM Port", "SIP Trunk Status", "Calls"]
    assert page.rows == [["Paris", "Other SIP Provider", "+33123456700", "5071", "Not applied yet", "3"]]
    assert page.link("Paris") == f"{BASE}/trunks/1"


def test_the_trunks_sort_by_every_column_but_the_calls(web):  # noqa: F811
    client, state, *_ = web
    add_trunks(state, "Bravo", "alpha")
    add_trunks(state, "Charlie", provider="ovh")
    login(client)
    assert shown(show(client, "/trunks")) == ["alpha", "Bravo", "Charlie"]  # by name, without case
    for column, up in (("name", ["alpha", "Bravo", "Charlie"]), ("number", ["Bravo", "alpha", "Charlie"]),
                       ("port", ["Bravo", "alpha", "Charlie"])):
        assert shown(show(client, "/trunks", sort=column, dir="asc")) == up, column
        assert shown(show(client, "/trunks", sort=column, dir="desc")) == up[::-1], column
    assert shown(show(client, "/trunks", sort="provider", dir="desc"))[0] == "Charlie"  # OVHcloud, after Other
    assert len(shown(show(client, "/trunks", sort="status", dir="asc"))) == 3
    assert f"{BASE}/trunks?sort=calls" not in str([a.attrs["href"] for a in show(client, "/trunks").root.all("a", href=True)])


def test_the_ports_sort_as_numbers(web):  # noqa: F811
    client, state, *_ = web
    sip = SipConfig(cucm_port_first=9999, cucm_port_count=3)
    for name in ("a", "b", "c"):  # 9999, 10000, 10001
        Trunks(state.store).save(Trunk(name=name, server="sip.example.net", main_number="33123456789"), sip, "test")
    login(client)
    assert shown(show(client, "/trunks", sort="port", dir="asc")) == ["a", "b", "c"]


def test_the_trunks_can_be_searched(web):  # noqa: F811
    client, state, *_ = web
    add_trunks(state, "line-a", "line-b", "fax")
    add_trunks(state, "ovh-main", provider="ovh")
    login(client)

    def found(field, op, text):
        return shown(show(client, "/trunks", field=field, op=op, q=text))

    assert found("name", "begins", "LINE") == ["line-a", "line-b"]
    assert found("server", "contains", "sip02") == ["fax"]
    assert found("number", "ends", "00") == ["fax", "line-a", "line-b", "ovh-main"]  # the other numbers too
    assert found("number", "exact", "33123456700") == ["line-a"]
    assert found("provider", "contains", "ovh") == ["ovh-main"]
    page = show(client, "/trunks", field="name", op="contains", q="line")
    assert ("info", "2 records found") in page.status
    assert shown(show(client, "/trunks")) == ["line-a", "line-b"]  # as last seen, "Back To Find/List" too
    assert show(client, "/trunks", field="name", op="begins", q="zzz").rows == []
