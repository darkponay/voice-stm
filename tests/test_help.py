"""Help > About (the page after the login) and the online help: Help > Contents, and This Page, each page's own topic. Their
look is the library's, tested in cisco-apps."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from ciscoapps_client.reading import read

from ciscostm.web import settings, trunks, views
from ciscostm.web.views import AdminViews
from tests.test_web import BASE, LOGIN, login, show, web  # noqa: F401 - pytest fixture

HELP = Path(views.__file__).parent / "templates" / "help"
SECTIONS = AdminViews.help.sections
TOPICS = {topic.id: topic for section in SECTIONS for topic in section.topics}


# ----- About: the page after login --------------------------------------------------------------


def test_login_lands_on_about_as_cucms_home_page(web, monkeypatch):  # noqa: F811
    client, *_ = web
    monkeypatch.setattr(views, "version", lambda: "9.8.7")
    monkeypatch.setattr(views, "system", lambda: "Debian GNU/Linux 13 (trixie)")
    monkeypatch.setattr(views.socket, "gethostname", lambda: "svc1")
    monkeypatch.setattr(views.platform, "python_version", lambda: "3.13.5")
    about = read(login(client))
    assert client.get("/ui/").headers["location"] == f"{BASE}/about"  # Cisco STM's own address
    assert about.status_code == 200 and about.tab == "Cisco SIP Trunk Manager" and about.toolbar == []
    assert about.root.first(class_="cuesLoginProductName").text == "Cisco SIP Trunk Manager"
    assert [fact.text for fact in about.root.all(class_="cuesLoginVersionInfo")] == [
        "System version: 9.8.7", "Installation: Debian GNU/Linux 13 (trixie), Python 3.13.5, server svc1",
        "Trunks: none yet"]
    # The same two lines as on cisco-apps' login page (its preset, share/products/cisco-stm.toml).
    assert [p.text for p in about.root.first(class_="home-notice").all("p")] == [
        "Cisco STM registers SIP trunks to telephone providers and connects them to CUCM.",
        "Not a Cisco product. The Cisco images come from the CUCM publisher.",
        "For information about Cisco STM please see its Online Help."]


def test_the_version_is_the_one_of_the_code_when_nothing_is_installed(monkeypatch):
    def missing(name):
        raise views.importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(views.importlib.metadata, "version", missing)
    assert views.version() == views.ciscostm.__version__


# ----- the online help ---------------------------------------------------------------------------


def test_contents_lists_every_topic_by_menu(web):  # noqa: F811
    client, *_ = web
    assert client.get("/ui/help/").headers["location"] == LOGIN  # a session, as every page
    login(client)
    assert client.get("/ui/help").headers["location"] == f"{BASE}/help/"
    page = show(client, "/help/")
    assert page.tab == "Contents - Cisco STM Administration Online Help" and page.menus == {}  # a window of its own
    # CUCM's order: About this Guide, the overview, then one part per menu. Last, what to do when something is wrong.
    assert [(s.title, [t.id for t in s.topics]) for s in SECTIONS] == [
        ("About this Guide", ["about-guide"]), ("Cisco STM Administration Overview", ["overview", "login", "about"]),
        ("System Menu", ["sip-settings"]), ("Device Menu", ["trunks"]), ("Troubleshooting", ["troubleshooting"])]
    for topic in TOPICS.values():
        assert page.link(topic.title) == f"{BASE}/help/{topic.id}"


@pytest.mark.parametrize("topic", sorted(TOPICS))
def test_each_topic_has_its_page_and_its_links_lead_somewhere(web, topic):  # noqa: F811
    client, *_ = web
    login(client)
    page = show(client, f"/help/{topic}")
    assert page.status_code == 200 and page.tab == f"{TOPICS[topic].title} - Cisco STM Administration Online Help"
    links = {a.attrs["href"].split("#")[0] for a in page.root.all("a", href=True)}
    for linked in (link.removeprefix(f"{BASE}/help/") for link in links if link.startswith(f"{BASE}/help/")):
        assert linked in ("", *TOPICS), (topic, linked)  # a topic links only to topics that exist
    for linked in re.findall(r"https://testserver/cisco-apps/help/(\S*?)'", str(links)):
        assert linked in ("login", "administrators", "cucm-settings"), (topic, linked)  # topics of cisco-apps' help


def test_every_topic_is_a_template_of_help():
    """help/<topic>.html, one per topic (English only: no folder per language), and nothing else."""
    assert sorted(p.name for p in HELP.iterdir()) == sorted(f"{t}.html" for t in TOPICS)


def test_every_field_is_described(web):  # noqa: F811
    """A field has its description in the online help only: none may be without one."""
    client, *_ = web
    login(client)
    for topic, fields in (("trunks", trunks.FIELDS), ("sip-settings", settings.FIELDS)):
        text = show(client, f"/help/{topic}").root.text
        for f in fields:
            assert f.help and f.help in text and f"{f.label}:" in text, f.key


@pytest.mark.parametrize("path", [
    "/ui/help/nope", "/ui/help/en", "/ui/help/..%2Fabout.html", "/ui/help/about.html", "/ui/help/%2E%2E",
    "/ui/help/en%2Fabout", "/ui/help/en/about", "/ui/help/en/login", "/ui/help/ABOUT",
    # the library's templates are never topics
    "/ui/help/help", "/ui/help/page", "/ui/help/ciscoapps%2Fpage", "/ui/help/..%2Fciscoapps%2Fpage",
    "/ui/help/help%2Fabout", "/ui/help/%2E%2E%2Flogin",
])
def test_an_unknown_topic_is_404_never_a_file(web, path):  # noqa: F811
    client, *_ = web
    login(client)
    response = client.get(path)
    assert response.status_code == 404 and "The band at the top" not in response.text


# ----- “Help > This Page” on every page --------------------------------------------------------


def test_every_page_opens_its_own_help_topic(web):  # noqa: F811
    client, _, _, admin = web
    login(client)
    seen = {}
    for route in [*admin.settings_routes(), *admin.trunk_routes()]:
        if "GET" in route.methods:
            path = route.path.removeprefix("/ui").replace("{id:int}", "1")  # none exists: the 404 page has its topic too
            seen[path] = dict(show(client, path).menus["Help"])["This Page"].removeprefix(f"{BASE}/help/")
    assert seen == {"/settings/sip": "sip-settings", **dict.fromkeys((
        "/trunks", "/trunks/new", "/trunks/1", "/trunks/1/copy", "/trunks/1/delete"), "trunks")}
    assert dict(show(client, "/about").menus["Help"])["This Page"] == f"{BASE}/help/about"
