"""What the documentation says of the settings, the fields, the statuses, the messages and the commands is what the
code does. (Its layout and its links: tests/test_docs_layout.py. The installation: tests/test_cisco_apps.py.)"""

from __future__ import annotations

import html
import re
from pathlib import Path

import ciscoapps_client
from ciscoapps_client import forms, texts
from ciscoapps_client.pages import VIOLATION

from ciscostm import cli, generator
from ciscostm.asterisk import Asterisk, Live
from ciscostm.config import BOOTSTRAP, MAX_CUCM_PORTS, SipConfig
from ciscostm.store import Store
from ciscostm.trunks import BY_IP, PROVIDERS, Trunk, Trunks
from ciscostm.web import settings
from ciscostm.web import trunks as pages

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
HELP = ROOT / "src" / "ciscostm" / "web" / "templates" / "help"
SOURCES = "\n".join(path.read_text(encoding="utf-8") for path in (
    *(ROOT / "src").rglob("*.py"), *(ROOT / "deploy").glob("*.sh")))


def section(document: str, title: str) -> str:
    text = (DOCS / document).read_text(encoding="utf-8")
    return text.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


def rows(text: str) -> list[list[str]]:
    """The rows of the tables of a section, their heads aside."""
    found = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in text.split("\n")
             if line.lstrip().startswith("|")]
    return [row for n, row in enumerate(found) if not set(row[0]) <= {"-"} and not (
        n + 1 < len(found) and found[n + 1][0] and set(found[n + 1][0]) <= {"-"})]


def flat(text: str) -> str:
    """As one line, without the marks of a template or of a document."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>|\{\{.*?\}\}|\*\*", "", text)))


def test_the_reference_lists_every_setting_with_its_default():
    table = {row[1].strip("`"): row for row in rows(section("reference.md", "Settings"))}
    assert list(table) == [f.key for f in settings.FIELDS]
    for f in settings.FIELDS:
        value = forms.in_words(f, getattr(SipConfig(), f.key.split(".", 1)[1])) or "empty"
        assert table[f.key][0] == f.label and table[f.key][2] == value, f.key
    assert f"1 to {MAX_CUCM_PORTS}" in table["sip.cucm_port_count"][3]


def test_the_reference_lists_every_setting_of_the_file():
    named = [name for row in rows(section("reference.md", "Configuration file"))
             for name in re.findall(r"`([a-z_]+\.[a-z_]+)`", row[0])]
    assert sorted(named) == sorted(BOOTSTRAP)


def test_the_reference_lists_every_field_of_a_trunk_with_its_first_value():
    table = {row[0]: row[1] for row in rows(section("reference.md", "The fields of a trunk"))}
    assert list(table) == [f.label for f in pages.FIELDS]
    for f in pages.FIELDS:
        if f.kind != "password":
            value = forms.in_words(f, getattr(Trunk(), f.key))
            value = {"True": "checked", "False": "not checked"}[value] if f.kind == "bool" else value
            assert table[f.label] in ((value,) if value else ("", "empty")), f.label
    text = section("reference.md", "The fields of a trunk")
    assert f"`{PROVIDERS['ovh'].defaults['server']}`" in text and PROVIDERS["ovh"].title in text


def test_every_status_of_a_trunk_is_explained(tmp_path):
    """Each text status() can give is in the documentation, and in the online help (the short ones: without what follows)."""
    store = Store(tmp_path / "cisco-stm.db")
    try:
        asterisk = Asterisk(tmp_path / "cisco-stm.db", Trunks(store))
        trunk, by_ip = Trunk(id=1), Trunk(id=1, auth_mode=BY_IP)
        given = {asterisk.status(trunk)[0], asterisk.status(Trunk(id=1, enabled=False))[0]}
        asterisk.in_service = lambda trunk: True
        given.add(asterisk.status(trunk)[0])
        up, down = {"cucm-1-n1": "Avail"}, {"cucm-1-n1": "Unavail"}
        for which, live in ((trunk, Live(1, "", {1: "Registered"}, up)), (by_ip, Live(1, "", {}, up)),
                            (trunk, Live(1, "", {1: "Rejected"}, up)), (trunk, Live(1, "", {1: "Unregistered"}, up)),
                            (by_ip, Live(1, "", {}, {"trunk-1": "Unavail"})), (trunk, Live(1, "", {1: "Registered"}, down)),
                            (trunk, Live(1, "", {1: "Registered"}, {}))):
            asterisk.live = live
            given.add(asterisk.status(which)[0])
    finally:
        store.close()
    assert len(given) == 10
    explained = section("troubleshoot.md", "The status of a trunk").split("\n### ", 1)[0]
    online = flat((HELP / "trunks.html").read_text("utf-8") + (HELP / "troubleshooting.html").read_text("utf-8"))
    for status in given:
        assert f'"{status}"' in explained, status
        if status != "Not read yet":
            assert status.split(":")[0] in online, status
    for problem in ("Asterisk is not installed", "Asterisk does not answer", "Asterisk is not running", "Asterisk is starting"):
        assert f'"{problem}' in SOURCES and f'"{problem}"' in explained, problem


def test_the_messages_quoted_are_the_ones_of_the_pages():
    trouble = flat((DOCS / "troubleshoot.md").read_text(encoding="utf-8"))
    use = flat((DOCS / "use.md").read_text(encoding="utf-8"))
    setup = flat((DOCS / "setup.md").read_text(encoding="utf-8"))
    help_ = flat((HELP / "troubleshooting.html").read_text(encoding="utf-8"))
    assert pages.TO_APPLY in use and pages.APPLIED in use and pages.APPLIED in setup
    assert pages.TO_APPLY.split(":")[0] in setup and pages.TO_APPLY.split(":")[0] in help_
    assert pages.APPLY_SLOW in trouble and pages.PASSWORD_AGAIN in trouble
    assert pages.APPLY_SENT in use and settings.RULES[0][2] in trouble
    # The library's sentences, with a name or a number in the place of "...".
    assert VIOLATION.split(" This may")[0] in trouble and texts.FORM_USED.split(" Check")[0] in trouble
    assert texts.required("...") in trouble and texts.not_unique("CUCM Port") in trouble and texts.gone(3) in trouble
    assert texts.not_the_same("Password") in trouble and texts.UPDATED in setup and texts.ADDED in setup
    for what in ("This trunk", "This configuration"):
        by = "..." if what == "This trunk" else ""
        assert texts.changed_meanwhile(what, by).removeprefix("Update failed. ").split(" while")[0] in trouble
    names = re.search(r"Asterisk did not load ([\w-]+(?:, [\w-]+)+)\. The previous configuration is back", trouble)[1]
    assert names.split(", ") == sorted(names.split(", "))  # as asterisk.py names them
    for text in ("The previous configuration is back in service", "Asterisk did not start again",
                 "Another administrator is applying the configuration: try again in a moment",
                 "Every CUCM port is taken: raise “Number of CUCM Ports” on System > SIP Settings.",
                 "The previous configuration is back, but Asterisk does not answer: see",
                 # The installer's.
                 "the source downloaded is not the one expected", "Compiling (this takes a while)...", "the build failed",
                 "configure failed", "Asterisk did not start", "Cisco STM did not start",
                 "Apache refused Cisco STM's snippets (above): they were taken back, apache2 was not restarted"):
        assert text in SOURCES.replace('"\n                                        f"', ""), text
        assert text in trouble, text


def test_the_lines_of_asterisks_log_are_the_ones_the_calls_write():
    """“trunk3” in them is the trunk 3, whose page is /trunks/3."""
    trunk = Trunk(name="Provider A", main_number="33123456789", cucm_port=5071)
    dialplan = generator.render_dialplan(SipConfig(cucm_nodes=("192.0.2.11",)), [(3, trunk, "")])
    trouble = flat((DOCS / "troubleshoot.md").read_text(encoding="utf-8"))
    assert "Log(WARNING,trunk3: call limit of 2 reached)" in dialplan and '"trunk3: call limit of 2 reached"' in trouble
    assert "Log(WARNING,trunk3: blocked call to ${STM_NUM})" in dialplan and '"trunk3: blocked call to ' in trouble
    assert "Log(WARNING,Call from CUCM on port ${STM_PORT} matches no active trunk)" in dialplan
    assert '"Call from CUCM on port 5075 matches no active trunk"' in trouble
    causes = {int(row[0].split(",")[0]) for row in rows(section("reference.md", "How a call is handled"))
              if re.match(r"\d+, ", row[0])}
    assert causes == {int(n) for n in re.findall(r"Hangup\((\d+)\)", dialplan)}


def test_what_to_set_in_cucm_is_what_the_trunks_page_lists():
    text = section("use.md", "Add the trunk in CUCM")
    for _title, menu, _values in generator.cucm_steps(SipConfig(), Trunk(name="A", cucm_port=5071)):
        assert f"**{menu}**" in text, menu


def test_every_command_is_in_the_documentation():
    parser = cli._parser()
    commands = next(a for a in parser._actions if a.dest == "command").choices
    assert {row[0].strip("`") for row in rows(section("use.md", "Commands"))} == {f"cisco-stm {name}" for name in commands}


def test_the_fields_named_are_the_ones_of_the_pages():
    """A field renamed on a page is renamed in the documentation and in the online help too."""
    labels = {f.label for f in (*pages.FIELDS, *settings.FIELDS)}
    named = {"Provider Addresses", "Called Number Read From", "Maximum Calls", "Allow International Calls", "Other Numbers",
             "Caller's Number Sent In", "Codecs", "Emergency Numbers", "Numbers Sent to CUCM", "Public Address"}
    assert named <= labels
    online = flat((HELP / "troubleshooting.html").read_text(encoding="utf-8"))
    trouble = (DOCS / "troubleshoot.md").read_text(encoding="utf-8")
    for label in named:
        assert label in online and f"**{label}**" in trouble, label


def test_what_is_in_bold_in_the_instructions_is_on_a_page():
    """In bold in the tables and the steps: a field, a button or a menu of Cisco STM's pages, or one of CUCM's."""
    library = Path(ciscoapps_client.__file__).parent  # the buttons and the words of every application
    on_pages = "".join(path.read_text(encoding="utf-8") for folder in (ROOT / "src" / "ciscostm", library)
                       for path in folder.rglob("*.*") if path.suffix in (".html", ".py"))
    on_pages += "Confirm Password"  # the second field of a password: the library makes its label
    cucms = {"External Phone Number Mask", "Run On All Active Unified CM Nodes",  # not in the steps the trunk's page lists
             "System > Installed Applications"}  # Cisco Apps'
    sentences = {"Another program has a port", "Asterisk's files were changed by hand or damaged",
                 "the calls in progress on every trunk are cut"}
    for name in ("use.md", "troubleshoot.md"):
        text = re.sub(r"\s+", " ", re.sub(r"```.*?```", "", (DOCS / name).read_text(encoding="utf-8"), flags=re.S))
        unknown = {bold for bold in re.findall(r"\*\*(.+?)\*\*", text) if bold not in on_pages}
        assert unknown <= cucms | sentences, name
