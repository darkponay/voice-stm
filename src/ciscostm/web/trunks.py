"""Device > Trunk: the SIP trunks that Cisco STM registers to the providers and hands to CUCM.

    GET  /ui/trunks                     Find and List Trunks, with the status of each one
    POST /ui/trunks/delete              its button Delete Selected: the question, then the deletion
    GET  /ui/trunks/new                 Add New: the choice of the provider; then, with ?provider=<code>, a new trunk
    POST /ui/trunks/new                 its button Save
    GET  /ui/trunks/<id>                one trunk
    POST /ui/trunks/<id>/save
    GET  /ui/trunks/<id>/copy           a new trunk with the values of this one
    GET, POST /ui/trunks/<id>/delete    the question, then the deletion
    POST /ui/trunks/apply               Apply Config, on the list, on a trunk's page and on SIP Settings

Save writes to the database. Apply Config puts all that is saved in service, the trunks and the SIP settings; the page asks
first when Asterisk must start again for it: the calls in progress are cut. A password is never shown again, and never
follows a change of the provider's server.

The trunks are read and written here without a thread: nothing comes between a check and the write that depends on it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Iterable, Mapping
from typing import Any

from ciscoapps_client import Session, forms, lists, texts
from ciscoapps_client.forms import Cell, Fact, Field, Grid, Group, Row, Typed
from ciscoapps_client.lists import Column, ListRow
from ciscoapps_client.pages import SAVE, Button, add_new, delete, list_buttons
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ciscostm import generator
from ciscostm.asterisk import AsteriskError
from ciscostm.config import FORMATS
from ciscostm.trunks import (
    AUTH_MODES,
    CALLER_ID,
    CODECS,
    DID_SOURCES,
    DTMF,
    PROVIDERS,
    TRANSPORTS,
    Trunk,
    TrunkError,
    check,
    digits,
    new_trunk,
)

log = logging.getLogger(__name__)

PATH = "/trunks"
LIST_TITLE, TITLE = "Find and List Trunks", "Trunk Configuration"
BACK = [("trunks", "Back To Find/List")]
DELETE = Button("Delete", "delete")  # of the two questions
SETTLE_SECONDS = 5.0  # for the providers' answers, after Apply Config

# What the pages say, besides CUCM's own sentences (ciscoapps_client.texts).
TO_APPLY = "What is saved is not in service yet: click “Apply Config” when your changes are done."
APPLY_SENT = "Apply Config request was sent successfully."
APPLIED = "The configuration is in service."
RESTARTED = "The configuration is in service. Asterisk was started again: the trunks register within a minute."
NOTHING_TO_APPLY = "Nothing to apply: what is saved is already in service."
APPLY_SLOW = "Asterisk is still loading the configuration. The result will show on the next page you open."
RESTART_QUESTION = ("A port, an address or the transport to CUCM changed: Asterisk must start again. The calls in progress on "
                    "every trunk will be cut.")
LOST = [("warning", "The provider's password is deleted too. The calls go on until the next “Apply Config”."),
        ("warning", "CUCM keeps its own SIP trunk: delete it there too.")]
PASSWORD_AGAIN = ("For another server or another user name, or to register again, type the password again: a saved password is "
                  "never sent elsewhere.")
ACCOUNT = ("server", "port", "username", "auth_username", "domain", "outbound_proxy")  # where a password goes

# The fields of a trunk, in groups: the page, the checks of what is typed and the online help are made from them. The rules
# that need more than one line are check()'s (ciscostm/trunks.py).
GROUPS = (
    ("Trunk Information", (
        Field("name", "Name", required=True, size=32, longest=50,
              help="The name that Cisco STM gives to this trunk: letters, digits, spaces and . _ - ( ), 50 characters at most, "
                   "the first one a letter or a digit."),
        Field("enabled", "Enabled", "bool", help="Without the check mark, the trunk stays here and is taken out of service."),
    )),
    ("Provider Account Information", (
        Field("auth_mode", "Provider Recognizes This Server By", "choice", tuple(AUTH_MODES.items()),
              help="Registration: with a user name and a password, as most providers. IP address: the provider accepts this "
                   "server's public address, without registration."),
        Field("username", "User Name", size=32,
              help="The SIP user name, the part before the @: often the line's number. A trunk that registers needs it."),
        Field("password", "Password", "password", size=32, longest=512,
              help="A trunk that registers needs it. It is never shown again: leave both fields empty to keep the saved one. "
                   "For another server or another user name, or to register again, type it again."),
        Field("auth_username", "Authentication Name", size=32,
              help="Only if the provider gives one besides the user name."),
        Field("expiration", "Registration Expires", "int", required=True, size=6, low=60, high=86400, unit="seconds",
              help="The time after which the trunk registers again."),
    )),
    ("Provider Server Information", (
        Field("server", "Server", required=True, size=40,
              help="The provider's SIP server or registrar: a name or an IPv4 address, without sip: or a port."),
        Field("port", "Port", "optint", size=6, low=1, high=65535,
              help="Empty: 5060 (5061 with TLS), or the port that the provider publishes in DNS."),
        Field("domain", "SIP Domain", size=40, help="Empty: the server."),
        Field("outbound_proxy", "Outbound Proxy", size=40, help="Only if the provider asks for one."),
        Field("transport", "Transport", "choice", tuple(TRANSPORTS.items()), help="As the provider asks."),
        Field("srtp", "Encrypted Media (SRTP)", "bool", help="With the TLS transport only."),
        Field("match_addresses", "Provider Addresses", "words", size=32, after="(one per line)",
              help="Where the provider's calls come from: names, IPv4 addresses or networks (/8 at the largest), one per line. "
                   "Calls from any other address are refused. Empty: the server's own addresses."),
    )),
    ("Number Information", (
        Field("main_number", "Main Number", required=True, size=20,
              help="In full international form, like +33123456789. A call from CUCM keeps its caller's number if it is one of "
                   "the trunk's; otherwise it shows this one, because providers refuse numbers that are not yours."),
        Field("numbers", "Other Numbers", "lines", size=32, after="(one per line)",
              help="The other numbers of this trunk, in international form, one number or range per line. A range, like "
                   "33123456700-33123456799, holds 1000 numbers at most."),
        Field("country_code", "Country Code", required=True, size=4,
              help="Of the place where the trunk is: 1 to 3 digits. For France: 33."),
        Field("intl_prefix", "International Prefix", size=4,
              help="What is dialed there before a foreign number. For France: 00."),
        Field("national_prefix", "National Prefix", size=4,
              help="What is dialed there before a national number. For France: 0. Empty where there is none."),
    )),
    ("Inbound Calls", (
        Field("did_source", "Called Number Read From", "choice", tuple(DID_SOURCES.items()),
              help="Where the provider writes the number called. If incoming calls reach CUCM with the user name in its place, "
                   "choose the To header."),
    )),
    ("Outbound Calls", (
        Field("provider_format", "Numbers Sent to the Provider", "choice", tuple(FORMATS.items()),
              help="The form that the provider asks for."),
        Field("caller_id_method", "Caller's Number Sent In", "choice", tuple(CALLER_ID.items()),
              help="If the person called sees another number than the caller's, try another header."),
    )),
    ("Call Settings", (
        Field("max_calls", "Maximum Calls", "int", required=True, size=6, low=1, high=1000,
              help="Both ways together, as your contract allows. Emergency calls always go through."),
        Field("codecs", "Codecs", "checks", tuple(CODECS.items()), required=True,
              help="The provider, the trunk and CUCM must have one in common. G.729 and Opus are never converted."),
        Field("dtmf", "DTMF", "choice", tuple(DTMF.items()), help="How the keys pressed during a call are sent."),
        Field("t38", "T.38 Fax", "bool", help="Faxes go as T.38, if the provider takes it."),
    )),
    ("Call Restrictions", (
        Field("allow_international", "Allow International Calls", "bool",
              help="Without the check mark, calls to another country code are refused, which limits what toll fraud can cost."),
        Field("blocked_prefixes", "Blocked Prefixes", "lines", size=20, after="(one per line)",
              help="Calls to the numbers that begin with one of them are always refused. One per line, in international form, "
                   "digits only: 33899 blocks the French numbers in 0899."),
    )),
    ("Cisco Unified CM Information", (
        Field("cucm_port", "CUCM Port", "optint", size=6, low=1024, high=65535,
              help="CUCM's SIP trunk for this provider uses this port, both ways. It is one of the CUCM ports of System > SIP "
                   "Settings. Empty: a free one is chosen."),
    )),
)
FIELDS = tuple(f for _legend, fields in GROUPS for f in fields)
LABELS = {f.key: f.label for f in FIELDS}
PROVIDER = Field("provider", "Provider", "choice", tuple((code, p.title) for code, p in PROVIDERS.items()), required=True)

COLUMNS = (Column("name", "Name"), Column("provider", "Provider"), Column("number", "Main Number"), Column("port", "CUCM Port"),
           Column("status", "SIP Trunk Status"), Column("calls", "Calls", sort=False))


def apply_button(back: object = "") -> Button:
    """`back`: the page that has the button, a trunk's id or "sip"; else the list."""
    return Button("Apply Config", "apply", post=f"{PATH}/apply", hidden={"back": back})


def sentence(text: object) -> str:
    """A message of the core (lower case, no full stop) as the Status box says it."""
    text = str(text).rstrip(".")
    return f"{text[:1].upper()}{text[1:]}."


def key_of(trunk: Trunk) -> str:
    """The trunk that a question names, and no other: the id of a deleted trunk may be given to a new one."""
    return lists.key_of(trunk.id, trunk.name, trunk.main_number, trunk.server, trunk.username)


def rule(f: Field, value: Any) -> str | None:
    """What a stored value no longer shows. The other rules are check()'s."""
    if f.key == "password" and (value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        return "It has control characters, or spaces at its ends."
    if f.key == "blocked_prefixes" and any(" " in line for line in value):  # two prefixes, or one?
        return "One prefix per line, without spaces."
    return None


def as_stored(key: str, value: Any) -> Any:
    """A value of the page as Trunk holds it: a number without its separators, a tuple."""
    if key in ("main_number", "country_code", "intl_prefix", "national_prefix"):
        return digits(value)
    if key in ("numbers", "blocked_prefixes"):
        return tuple(digits(v) for v in value)
    return tuple(value) if isinstance(value, list) else value


class TrunkPages:
    """(a part of AdminViews)"""

    def trunk_routes(self) -> list[Route]:
        return [
            Route(f"/ui{PATH}", self.trunk_list),
            Route(f"/ui{PATH}/new", self.add_trunk),
            Route(f"/ui{PATH}/new", self.save_new_trunk, methods=["POST"]),
            Route(f"/ui{PATH}/delete", self.delete_selected, methods=["POST"]),
            Route(f"/ui{PATH}/apply", self.apply_config, methods=["POST"]),
            Route(f"/ui{PATH}/{{id:int}}", self.trunk),
            Route(f"/ui{PATH}/{{id:int}}/save", self.save_trunk, methods=["POST"]),
            Route(f"/ui{PATH}/{{id:int}}/copy", self.copy_trunk),
            Route(f"/ui{PATH}/{{id:int}}/delete", self.ask_delete),
            Route(f"/ui{PATH}/{{id:int}}/delete", self.delete_trunk, methods=["POST"]),
        ]

    # ----- what is saved, what is in service ------------------------------------------------------

    def _to_apply(self) -> list[tuple[str, str]]:
        return [("warning", TO_APPLY)] if self.state.asterisk.changed(self.state.current()) else []

    def _trunk_notices(self) -> list[tuple[str, str]]:
        """What the list and SIP Settings say as long as it is true."""
        asterisk = self.state.asterisk
        problem = [("error", sentence(asterisk.live.problem))] if asterisk.live.problem else []
        warnings = generator.warnings(self.state.current().sip, asterisk.active())
        return [*self._to_apply(), *problem, *(("warning", text) for text in warnings)]

    def _trunk_summary(self) -> str:
        """The line of the About page."""
        states = [self.state.asterisk.status(trunk)[1] for trunk in self.trunks.all()]
        n = len(states)
        return f"{n} {texts.plural('trunk', 'trunks', n)}, {states.count('ok')} in service" if n else "none yet"

    def _status(self, trunk: Trunk) -> tuple[str, str]:
        """(what Asterisk says of a trunk, its icon: only for what needs attention)"""
        text, state = self.state.asterisk.status(trunk)
        return text, state if state in ("warning", "error") else ""

    def _calls(self, trunk: Trunk) -> int:
        return self.state.asterisk.live.calls.get(trunk.id, 0)

    # ----- Find and List --------------------------------------------------------------------------

    async def trunk_list(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        listing = lists.listing(request.query_params, session.lists, "trunks", path=PATH, columns=COLUMNS,
                                search=("name", "provider", "number", "server"), words={"number": "Number", "server": "Server"})
        trunks = listing.show(self.trunks.all(), {
            "name": lambda t: t.name,
            "provider": lambda t: PROVIDERS[t.provider].title,
            "number": lambda t: [t.main_number, *t.numbers],
            "server": lambda t: t.server,
            "status": lambda t: self._status(t)[0],
        }, {"number": lambda t: t.main_number, "port": lambda t: t.cucm_port})

        def row(t: Trunk) -> ListRow:
            status, icon = self._status(t)
            return ListRow([Cell(t.name, to=f"{PATH}/{t.id}"), PROVIDERS[t.provider].title, f"+{t.main_number}", t.cucm_port,
                            Cell(status, icon=icon), self._calls(t)], key=key_of(t))

        return self.page("ciscoapps/findlist.html", session, title=LIST_TITLE, topic="trunks", listing=listing,
                         name="Trunks", object="Trunk", empty="No trunk yet.", rows=[row(t) for t in trunks],
                         selected=f"{PATH}/delete",
                         buttons=[*list_buttons(listing, add=f"{PATH}/new", select=True), apply_button()],
                         messages=listing.result, notices=self._trunk_notices())

    async def delete_selected(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        keys = lists.selected(form)
        trunks = {key_of(t): t for t in self.trunks.all()}
        found = [trunks[key] for key in keys if key in trunks]
        gone = [("error", texts.gone(lists.split_key(key)[0])) for key in keys if key not in trunks]
        if form.get("action") == "yes":  # the button of the question
            for trunk in found:
                self._delete(session, trunk)
            session.flash += [("info", texts.records_deleted(len(found))), *gone]
        elif found:
            return self.question(
                session, title=LIST_TITLE, question=texts.delete_several("Trunks"), button=DELETE,
                path=f"{PATH}/delete", back=PATH, topic="trunks", related=BACK, messages=[*LOST, *gone],
                hidden={"selected": [key_of(t) for t in found]},
                groups=[Group("Trunks to Delete", grid=Grid(("Name", "Main Number"),
                                                            [(t.name, f"+{t.main_number}") for t in found]))])
        else:
            session.flash += gone or [("error", texts.none_selected("Trunks"))]
        return self._redirect(PATH)

    # ----- one trunk ------------------------------------------------------------------------------

    def _trunk_page(self, session: Session, trunk: Trunk, status: int = 200, *, typed: Typed | None = None,
                    messages: Iterable[tuple[str, str]] = ()) -> Response:
        """The page of a trunk, or of a new one (its id is 0). `typed`: a form that is refused, shown again."""
        shown = {f.key: forms.as_text(f, getattr(trunk, f.key, "")) for f in FIELDS}
        shown["main_number"] = f"+{trunk.main_number}" if trunk.main_number else ""
        errors: Mapping[str, str] = {}
        if typed is not None:
            shown, errors = {**shown, **typed.texts}, typed.errors
            messages = [("error", forms.refused(errors, FIELDS, new=not trunk.id)), *messages]
        password = self.trunks.password_info(trunk.id)
        set_info = {"password": f"set on {self._change(*password)}"} if password else {}
        rows: dict[str, list[Row | Fact]] = {
            legend: [Row(f, shown[f.key], errors.get(f.key, ""), set_info.get(f.key, "")) for f in fields]
            for legend, fields in GROUPS}
        rows["Trunk Information"].insert(0, Fact("Provider", PROVIDERS[trunk.provider].title))
        common = {"title": TITLE, "topic": "trunks", "related": BACK, "messages": messages}
        if not trunk.id:
            return self.page("ciscoapps/form.html", session, status, new=True, buttons=[SAVE], save=f"{PATH}/new",
                             hidden={"provider": trunk.provider}, groups=[Group(*group) for group in rows.items()], **common)
        rows["Trunk Information"].append(Fact("Modified", self._change(trunk.set_at, trunk.set_by)))
        path = f"{PATH}/{trunk.id}"
        text, icon = self._status(trunk)
        live = Group("Real-time Trunk Status", [
            Fact("SIP Trunk Status", text, icon), Fact("Calls in Progress", self._calls(trunk))])
        in_cucm = Group("To Set in Cisco Unified CM Administration", grid=Grid(("Page", "Field", "Value"), [
            (Cell(what, more=menu) if i == 0 else "", field, value)
            for what, menu, values in generator.cucm_steps(self.state.current().sip, trunk)
            for i, (field, value) in enumerate(values)]))
        return self.page("ciscoapps/form.html", session, status, notices=self._to_apply(), save=f"{path}/save",
                         buttons=[SAVE, delete(f"{path}/delete"), Button("Copy", "copy", to=f"{path}/copy"),
                                  apply_button(trunk.id), add_new(f"{PATH}/new")],
                         digest=self._digest(trunk), groups=[live, *(Group(*group) for group in rows.items()), in_cucm], **common)

    def _change(self, when: str, by: str | None) -> str:
        return self.when(when) + (f" by {by}" if by else "")

    def _digest(self, trunk: Trunk) -> str:
        return forms.digest(trunk, self.trunks.password_info(trunk.id))

    def _no_trunk(self, session: Session, id: object) -> Response:
        return self.missing(session, title=TITLE, key=id, topic="trunks", related=BACK)

    async def trunk(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        trunk = self.trunks.get(id)
        return self._trunk_page(session, trunk) if trunk else self._no_trunk(session, id)

    async def add_trunk(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        typed = forms.read([PROVIDER], request.query_params)
        if typed.values:
            return self._trunk_page(session, new_trunk(typed.values["provider"]))
        return self.page("ciscoapps/form.html", session, title="Add a New Trunk", topic="trunks", related=BACK, new=True,
                         buttons=[Button("Next", "next", action="next")], save=f"{PATH}/new", method="get",
                         messages=[("error", why) for why in typed.errors.values()],
                         groups=[Group("Select the provider of the new trunk",
                                       [Row(PROVIDER, error=typed.errors.get("provider", ""))])])

    async def copy_trunk(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        trunk = self.trunks.get(id)
        if trunk is None:
            return self._no_trunk(session, id)
        said = f"This is a copy of “{trunk.name}”, without its name, its password and its CUCM port."
        return self._trunk_page(session, dataclasses.replace(trunk, id=0, name="", cucm_port=None), messages=[("info", said)])

    async def save_new_trunk(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        typed = forms.read([PROVIDER], form)  # a hidden field of the page
        if not typed.values:
            return self._redirect(f"{PATH}/new")
        return self._save(session, form, new_trunk(typed.values["provider"]))

    async def save_trunk(self, request: Request) -> Response:
        id = request.path_params["id"]
        session, form, refused = await self._posted(request, back=f"{PATH}/{id}")
        if refused is not None:
            return refused
        trunk = self.trunks.get(id)
        if trunk is None:
            return self._no_trunk(session, id)
        if form.get("digest") != self._digest(trunk):
            return self._trunk_page(session, trunk, 409,
                                    messages=[("error", texts.changed_meanwhile("This trunk", trunk.set_by or ""))])
        return self._save(session, form, trunk)

    def _save(self, session: Session, form: Any, saved: Trunk) -> Response:
        """`saved`: the trunk as it is; a new one has the provider's starting values."""
        typed = forms.read(FIELDS, form, check=rule)  # a field that the form does not have keeps its saved value
        password = typed.values.pop("password", "")
        trunk = dataclasses.replace(saved, **{key: as_stored(key, value) for key, value in typed.values.items()})
        sip = self.state.current().sip
        for key, why in check(trunk, sip).items():
            empty = getattr(trunk, key) in ("", (), None)
            typed.errors.setdefault(key, texts.required(LABELS[key]) if empty else texts.not_valid(LABELS[key], why))
        if trunk.registers and not password:
            if not (saved.id and self.trunks.password_info(saved.id)):
                typed.errors.setdefault("password", texts.required(LABELS["password"]))
            elif not saved.registers or any(getattr(trunk, key) != getattr(saved, key) for key in ACCOUNT):
                typed.errors.setdefault("password", PASSWORD_AGAIN)
        not_kept = [("warning", texts.NOT_KEPT)] if form.get("password") else []
        if typed.errors:
            return self._trunk_page(session, saved, 400, typed=typed, messages=not_kept)
        if trunk == saved and not password:
            session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(f"{PATH}/{saved.id}")
        try:
            id = self.trunks.save(trunk, sip, session.userid, password)
        except TrunkError as exc:
            typed.errors[exc.key] = texts.not_unique(LABELS[exc.key]) if exc.key else str(exc)
            return self._trunk_page(session, saved, 409, typed=typed, messages=not_kept)
        log.info("%s %s the trunk %s (%s)%s", session.userid, "changed" if saved.id else "added", trunk.name, trunk.server,
                 ", with a new password" if password else "")
        session.flash.append(("info", texts.UPDATED if saved.id else texts.ADDED))
        return self._redirect(f"{PATH}/{id}")

    async def ask_delete(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        trunk = self.trunks.get(id)
        if trunk is None:
            return self._no_trunk(session, id)
        path = f"{PATH}/{id}"
        return self.question(session, title=TITLE, question=texts.delete_one("Trunk"), button=DELETE, path=f"{path}/delete",
                             back=path, topic="trunks", related=BACK, messages=LOST, hidden={"key": key_of(trunk)},
                             legend="Trunk to Delete",
                             facts=[Fact("Name", trunk.name), Fact("Main Number", f"+{trunk.main_number}")])

    async def delete_trunk(self, request: Request) -> Response:
        id = request.path_params["id"]
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        trunk = self.trunks.get(id)
        if trunk is None or form.get("key") != key_of(trunk):
            return self._no_trunk(session, id)
        self._delete(session, trunk)
        session.flash.append(("info", texts.DELETED))
        return self._redirect(PATH)

    def _delete(self, session: Session, trunk: Trunk) -> None:
        self.trunks.delete(trunk.id)
        log.info("%s deleted the trunk %s", session.userid, trunk.name)

    # ----- Apply Config ---------------------------------------------------------------------------

    async def apply_config(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        back = str(form.get("back") or "")
        where = "/settings/sip" if back == "sip" else PATH
        if back.isascii() and back.isdigit() and self.trunks.get(int(back)):
            where = f"{PATH}/{back}"
        cfg, asterisk, by = self.state.current(), self.state.asterisk, session.userid
        changed = asterisk.changed(cfg)
        if not changed:
            session.flash.append(("info", NOTHING_TO_APPLY))
            return self._redirect(where)
        if changed & set(generator.AT_START) and form.get("action") != "yes":
            live = await asyncio.to_thread(asterisk.refresh)
            return self.question(session, title="Apply Config", question=RESTART_QUESTION, button=apply_button(),
                                 path=f"{PATH}/apply", back=where, topic="trunks", hidden={"back": back},
                                 legend="Real-time Trunk Status", facts=[Fact("Calls in Progress", sum(live.calls.values()))])

        async def work() -> None:
            # It may outlive this page: what it says goes to the session as it is then.
            try:
                restarted = await asyncio.to_thread(asterisk.apply, cfg)
            except AsteriskError as exc:
                log.error("%s applied the configuration: %s", by, exc)
                session.flash.append(("error", sentence(exc)))
                return
            log.info("%s applied the configuration%s", by, " (Asterisk started again)" if restarted else "")
            session.flash += [("info", APPLY_SENT), ("info", RESTARTED if restarted else APPLIED)]
            await asyncio.to_thread(asterisk.settle, SETTLE_SECONDS)

        await self.bounded(session, work(), APPLY_SLOW)
        return self._redirect(where)
