"""Device > Trunk: the SIP trunks Cisco STM registers to providers and hands to CUCM.

    GET  /ui/trunks                 “Find and List Trunks”, with each one's status
    GET  /ui/trunks/new, POST       “Add New”: the provider, then its account
    GET  /ui/trunks/<id>            one; POST .../save, .../delete
    POST /ui/trunks/apply           “Apply Config”: what is saved goes to Asterisk

“Save” writes to the database; “Apply Config” puts it in service, for every trunk and the SIP settings at once. When
Asterisk must start again for it (a port, an address), the page asks first: calls in progress are cut. The password is
write-only, and never follows a change of server.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ciscostm import generator
from ciscostm.asterisk import AsteriskError
from ciscostm.config import FORMATS
from ciscostm.plural import plural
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
from ciscostm.web import findlist
from ciscostm.web.entry import (
    CHANGED_MEANWHILE,
    ENTRY_BODY,
    Action,
    EntryPages,
    Row,
    Section,
    read,
    revision,
    sentence,
    set_when,
    shown,
)
from ciscostm.web.fields import CHOOSE, YES_NO, Field
from ciscostm.web.findlist import SEARCH_OPS, matches, text_key
from ciscostm.web.status import ADD, DELETE, UPDATE, succeeded

if TYPE_CHECKING:
    from ciscoapps_client import Session

log = logging.getLogger(__name__)

PATH = "/trunks"
TITLE = "Trunk Configuration"
SMALL = 16 * 1024
SETTLE_SECONDS = 5.0  # for the providers' answers, after “Apply Config”
NOT_FOUND = "This trunk is not in the database (or no longer is)."
TO_APPLY = "What is saved is not in service yet: click “Apply Config” when your changes are done."
APPLIED = "The configuration is in service."
RESTARTED = "The configuration is in service. Asterisk was started again: the trunks register within a minute."
NOTHING_TO_APPLY = "Nothing to apply: what is saved is already in service."
APPLY_SLOW = "Asterisk is still loading the configuration. The result will show on the next page you open."
PASSWORD_AGAIN = "For another server or another user name, type the password again: a saved password is never sent elsewhere."
PASSWORD_NEEDED = "Type the password: this trunk registers with it."

SEARCH = {"name": "Name", "provider": "Provider", "number": "Number", "server": "Server"}
SORTS = {
    "name": lambda r: text_key(r["trunk"].name),
    "provider": lambda r: text_key(r["provider"]),
    "number": lambda r: r["trunk"].main_number,
    "port": lambda r: r["trunk"].cucm_port,
    "status": lambda r: text_key(r["status"][0]),
}


def _offered(values: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(values.items())


FIELD_SECTIONS: tuple[tuple[str, tuple[Field, ...]], ...] = (
    ("Trunk Information", (
        Field("name", "Name", "text", "How Cisco STM calls this trunk.", "Type a name.", required=True, size=32),
        Field("enabled", "Enabled", "bool", "No: the trunk stays here, and is taken out of service.", CHOOSE, YES_NO),
    )),
    ("Provider Account", (
        Field("auth_mode", "Provider Recognizes This Server By", "choice", "", CHOOSE, _offered(AUTH_MODES)),
        Field("username", "User Name", "text", "The SIP user name (the part before the @), often the line's number.", "",
              size=32),
        Field("password", "Password", "password", "", "", size=32),
        Field("auth_username", "Authentication Name", "text", "Only if the provider gives one besides the user name.", "",
              size=32),
        Field("server", "Server", "text", "The provider's SIP server or registrar.",
              "Type the provider's server.", required=True, placeholder="sip.example.net"),
        Field("port", "Port", "optint", "Empty: 5060 (5061 with TLS), or the one the provider publishes in DNS.",
              "A port number from 1 to 65535, or nothing.", size=6),
        Field("domain", "SIP Domain", "text", "Empty: the server.", ""),
        Field("outbound_proxy", "Outbound Proxy", "text", "Only if the provider asks for one.", ""),
        Field("transport", "Transport", "choice", "", CHOOSE, _offered(TRANSPORTS)),
        Field("srtp", "Encrypted Media (SRTP)", "bool", "With TLS only.", CHOOSE, YES_NO),
        Field("expiration", "Registration Expires (seconds)", "int", "", "A number of seconds from 60 to 86400.",
              required=True, size=6),
        Field("match_addresses", "Provider Addresses", "words",
              "Where the provider's calls come from, one address or network per line. Empty: the server's own addresses.",
              "", size=32, placeholder="192.0.2.0/24"),
    )),
    ("Numbers", (
        Field("main_number", "Main Number", "text",
              "In full international form. It is the caller's number when CUCM sends one that is not on this trunk.",
              "Type the full international number, like +33123456789.", required=True, size=20,
              placeholder="+33123456789"),
        Field("numbers", "Other Numbers", "words",
              "The other numbers of this trunk that calls may present, one number or range per line.", "", size=32,
              placeholder="33123456700-33123456799"),
        Field("country_code", "Country Code", "text", "", "1 to 3 digits, like 33.", required=True, size=4),
        Field("intl_prefix", "International Prefix", "text", "What is dialed before a foreign number.", "", size=4),
        Field("national_prefix", "National Prefix", "text", "What is dialed before a national number. Empty where there "
                                                            "is none.", "", size=4),
        Field("provider_format", "Numbers Sent to the Provider", "choice", "", CHOOSE, _offered(FORMATS)),
        Field("did_source", "Called Number Read From", "choice", "Where the provider writes the number called.", CHOOSE,
              _offered(DID_SOURCES)),
        Field("caller_id_method", "Caller's Number Sent In", "choice", "", CHOOSE, _offered(CALLER_ID)),
    )),
    ("Calls", (
        Field("max_calls", "Maximum Calls", "int", "Both ways together, as your contract allows. Emergency calls always go "
                                                   "through.", "A number of calls from 1 to 1000.", required=True, size=6),
        Field("codecs", "Codecs", "checks", "", "Choose one codec at least.", _offered(CODECS)),
        Field("dtmf", "DTMF", "choice", "", CHOOSE, _offered(DTMF)),
        Field("t38", "T.38 Fax", "bool", "", CHOOSE, YES_NO),
        Field("allow_international", "Allow International Calls", "bool",
              "No: calls to another country code are refused, which limits what toll fraud can cost.", CHOOSE, YES_NO),
        Field("blocked_prefixes", "Blocked Prefixes", "words",
              "Numbers starting with these are refused, one prefix per line, in international form (33899).", "", size=20),
    )),
    ("Cisco Unified CM", (
        Field("cucm_port", "CUCM Port", "optint",
              "CUCM's SIP trunk for this provider uses this port, both ways. Empty: a free one is chosen.",
              "A port number, or nothing.", size=6),
    )),
)
ALL_FIELDS = tuple(f for _legend, fs in FIELD_SECTIONS for f in fs)
NUMBERS = ("main_number", "country_code", "intl_prefix", "national_prefix")


class TrunkPages(EntryPages):
    """(a mixin of AdminViews)"""

    def trunk_routes(self) -> list[Route]:
        return [
            Route(f"/ui{PATH}", self.trunks_list),
            Route(f"/ui{PATH}/new", self.trunk_new, methods=["GET", "POST"], max_body_size=ENTRY_BODY),
            Route(f"/ui{PATH}/apply", self.trunks_apply, methods=["POST"], max_body_size=SMALL),
            Route(f"/ui{PATH}/{{id:int}}", self.trunk_page),
            Route(f"/ui{PATH}/{{id:int}}/save", self.trunk_save, methods=["POST"], max_body_size=ENTRY_BODY),
            Route(f"/ui{PATH}/{{id:int}}/delete", self.trunk_delete, methods=["POST"], max_body_size=SMALL),
        ]

    # ----- what is saved, what is in service --------------------------------------------

    def _to_apply(self) -> bool:
        return bool(self.state.asterisk.changed(self.state.current()))

    def _trunk_warnings(self) -> list[tuple[str, str]]:
        """Said on the list and on “SIP Settings”, under the last action's messages."""
        state = self.state
        found = [("warning", TO_APPLY)] if self._to_apply() else []
        if state.asterisk.live.problem:
            found.append(("error", sentence(state.asterisk.live.problem)))
        return found + [("warning", text) for text in generator.warnings(state.current().sip, state.asterisk.active())]

    def _trunks_summary(self) -> str:
        """The About page's line."""
        trunks = self.trunks.all()
        if not trunks:
            return "none yet"
        good = sum(self.state.asterisk.status(t)[1] == "ok" for t in trunks)
        return plural("{n} trunk, {good} in service", "{n} trunks, {good} in service", len(trunks)).format(
            n=len(trunks), good=good)

    # ----- Find and List ----------------------------------------------------------------

    async def trunks_list(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        asterisk = self.state.asterisk
        rows = [{"trunk": t, "provider": PROVIDERS[t.provider].title, "status": asterisk.status(t),
                 "calls": asterisk.live.calls.get(t.id, 0)} for t in self.trunks.all()]
        found = findlist.listing(request.query_params, session.lists, "trunks", path=PATH, fields=SEARCH,
                                 default_field="name", sorts=SORTS, default_sort="name")

        def values(row: Mapping[str, Any]) -> list[str]:
            trunk = row["trunk"]
            return {"provider": [row["provider"]], "server": [trunk.server],
                    "number": [trunk.main_number, *trunk.numbers]}.get(found.field, [trunk.name])

        session.flash.extend(self._trunk_warnings())
        return self._render("trunks.html", session, title="Find and List Trunks", listing=found, fields=SEARCH,
                            ops=SEARCH_OPS, to_apply=self._to_apply(),
                            rows=found.show(rows, lambda r: matches(values(r), found.op, found.query), SORTS))

    # ----- one trunk --------------------------------------------------------------------

    def _trunk_view(self, session: Session, trunk: Trunk, status: int = 200, *, texts: Mapping[str, Any] | None = None,
                    errors: Mapping[str, str] | None = None, error: str = "") -> Response:
        new, provider, asterisk = not trunk.id, PROVIDERS[trunk.provider], self.state.asterisk
        texts, errors = texts or {}, errors or {}

        def row(f: Field) -> Row:
            if f.kind == "password":
                info = "" if new else set_when(self.trunks.password_info(trunk.id), self._when)
                return Row(f, "", errors.get(f.key, ""), info)
            value = getattr(trunk, f.key)
            value = f"+{value}" if f.key == "main_number" and value else value
            return Row(f, texts[f.key] if f.key in texts else shown(f, value), errors.get(f.key, ""))

        sections = [Section(legend, [row(f) for f in fs], provider.note if legend == "Provider Account" else "")
                    for legend, fs in FIELD_SECTIONS]
        facts = [("Provider", provider.title, "")]
        if not new:
            text, icon = asterisk.status(trunk)
            facts += [("Status", text, icon), ("Calls in Progress", str(asterisk.live.calls.get(trunk.id, 0)), ""),
                      ("Modified", self._when(trunk.set_at) + (f" by {trunk.set_by}" if trunk.set_by else ""), "")]
            if self._to_apply():
                session.flash.append(("warning", TO_APPLY))
        return self._entry(
            session, 400 if errors else status, title=TITLE, path=f"{PATH}/new" if new else f"{PATH}/{trunk.id}",
            back="trunks", new=new, sections=sections, facts=facts, facts_legend="Trunk", errors=errors, error=error,
            digest="" if new else self._trunk_digest(trunk), hidden={"provider": trunk.provider} if new else {},
            actions=[] if new else [Action("Apply Config", icon="refresh", path=f"{PATH}/apply",
                                           hidden={"back": str(trunk.id)})],
            steps=[] if new else generator.cucm_steps(self.state.current().sip, trunk))

    def _trunk_digest(self, trunk: Trunk) -> str:
        return revision(trunk, self.trunks.password_info(trunk.id))

    async def trunk_new(self, request: Request) -> Response:
        post = request.method == "POST"
        if post:
            session, form, refused = await self._entry_form(request, PATH)
        else:
            session, refused = await self._guard(request, post=False)
            form = request.query_params
        if refused is not None:
            return refused
        code = str(form.get("provider") or "")
        if code in PROVIDERS:
            trunk = new_trunk(code)
            return await self._trunk_post(session, form, trunk) if post else self._trunk_view(session, trunk)
        return self._choose(session, title="Add a New Trunk", path=f"{PATH}/new", back="trunks", legend="Trunk",
                            label="Select the provider", name="provider",
                            groups=[("", [(code, p.title) for code, p in PROVIDERS.items()])])

    async def _trunk_of(self, request: Request, *, post: bool):
        id, form = request.path_params["id"], None
        if post:
            session, form, refused = await self._entry_form(request, f"{PATH}/{id}")
        else:
            session, refused = await self._guard(request, post=False)
        if refused is not None:
            return None, None, None, refused
        trunk = self.trunks.get(id)
        if trunk is None:
            return None, None, None, await self._missing(session, TITLE, "trunks", NOT_FOUND)
        return session, form, trunk, None

    async def trunk_page(self, request: Request) -> Response:
        session, _form, trunk, refused = await self._trunk_of(request, post=False)
        return refused if refused is not None else self._trunk_view(session, trunk)

    async def trunk_save(self, request: Request) -> Response:
        session, form, trunk, refused = await self._trunk_of(request, post=True)
        if refused is not None:
            return refused
        if form.get("digest") != self._trunk_digest(trunk):
            return self._trunk_view(session, trunk, 409,
                                    error=CHANGED_MEANWHILE.format(by=trunk.set_by or "another admin"))
        return await self._trunk_post(session, form, trunk)

    async def _trunk_post(self, session: Session, form, saved: Trunk) -> Response:
        values, texts, errors = read(ALL_FIELDS, form)
        password = values.pop("password") or ""
        for key in NUMBERS:
            values[key] = digits(values[key] or "")
        for key in ("numbers", "blocked_prefixes"):
            values[key] = [digits(v) for v in values[key] or ()]
        values = {k: tuple(v) if isinstance(v, list) else v for k, v in values.items() if k not in errors}
        trunk = dataclasses.replace(saved, **values)
        sip = self.state.current().sip
        for key, text in check(trunk, sip).items():
            errors.setdefault(key, text)
        if any(ord(c) < 32 or ord(c) == 127 for c in password) or password != password.strip():
            errors["password"] = "This password has control characters, or spaces at its ends."
        elif trunk.registers and not password:
            if not (saved.id and self.trunks.password_info(saved.id)):
                errors["password"] = PASSWORD_NEEDED
            elif any(getattr(trunk, k) != getattr(saved, k) for k in (
                    "server", "port", "username", "auth_username", "domain", "outbound_proxy")):
                errors["password"] = PASSWORD_AGAIN
        if errors:
            return self._trunk_view(session, saved, texts=texts, errors=errors)
        try:
            id = self.trunks.save(trunk, sip, session.userid, password)
        except TrunkError as exc:
            return self._trunk_view(session, saved, 409, texts=texts, error=str(exc))
        log.info("%s %s the trunk %s (%s)%s", session.userid, "changed" if saved.id else "added", trunk.name, trunk.server,
                 ", with a new password" if password else "")
        succeeded(session.flash, UPDATE if saved.id else ADD)
        return self._redirect(f"{PATH}/{id}")

    async def trunk_delete(self, request: Request) -> Response:
        session, form, trunk, refused = await self._trunk_of(request, post=True)
        if refused is not None:
            return refused
        path = f"{PATH}/{trunk.id}"
        if form.get("confirm") != "1":
            return self._confirm(session, title=TITLE, path=f"{path}/delete", button="Delete", cancel=path,
                                 legend="Trunk to Delete", hidden={"confirm": "1"},
                                 question="You are about to permanently delete this trunk and its password from Cisco STM. It "
                                          "goes out of service at the next “Apply Config”.",
                                 facts=[("Name", trunk.name, ""), ("Main Number", f"+{trunk.main_number}", "")])
        self.trunks.delete(trunk.id)
        log.info("%s deleted the trunk %s", session.userid, trunk.name)
        succeeded(session.flash, DELETE)
        return self._redirect(PATH)

    # ----- Apply Config -----------------------------------------------------------------

    async def trunks_apply(self, request: Request) -> Response:
        session, form, refused = await self._entry_form(request, PATH)
        if refused is not None:
            return refused
        back = str(form.get("back") or "")
        where = f"{PATH}/{back}" if back.isascii() and back.isdigit() and self.trunks.get(int(back)) else \
            "/settings/sip" if back == "sip" else PATH
        cfg, asterisk = self.state.current(), self.state.asterisk
        changed = asterisk.changed(cfg)
        if not changed:
            session.flash.append(("info", NOTHING_TO_APPLY))
            return self._redirect(where)
        if changed & set(generator.AT_START) and form.get("confirm") != "1":
            live = await asyncio.to_thread(asterisk.refresh)
            return self._confirm(session, title="Apply Config", path=f"{PATH}/apply", button="Apply Config", cancel=where,
                                 hidden={"confirm": "1", "back": back},
                                 question="A port, an address or the transport to CUCM changed: Asterisk must start again. The "
                                          "calls in progress on every trunk will be cut.",
                                 facts=[("Calls in Progress", str(sum(live.calls.values())), "")])
        by = session.userid

        async def work() -> bool:  # session.flash as it is then: each page shown takes the list away
            try:
                restarted = await asyncio.to_thread(asterisk.apply, cfg)
            except AsteriskError as exc:
                log.error("%s applied the configuration: %s", by, exc)
                session.flash.append(("error", sentence(exc)))
                return True
            log.info("%s applied the configuration%s", by, " (Asterisk started again)" if restarted else "")
            succeeded(session.flash, UPDATE, RESTARTED if restarted else APPLIED)
            await asyncio.to_thread(asterisk.settle, SETTLE_SECONDS)
            return True

        await self._bounded(session, work(), busy=APPLY_SLOW)
        return self._redirect(where)
