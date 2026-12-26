"""System > SIP Settings: what every trunk shares (config.PAGE_SETTINGS).

    GET  /ui/settings/sip
    POST /ui/settings/sip/save    its buttons Save and Set to Default; Apply Config is the trunks' (web/trunks.py)

The database keeps only the values that are not the default. A page saved over settings that somebody changed since it was
shown is refused, with the current values.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ciscoapps_client import Session, forms, texts
from ciscoapps_client.forms import Field, Group, Row
from ciscoapps_client.pages import SAVE, SET_TO_DEFAULT, Button
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ciscostm import config
from ciscostm.config import FORMATS, MAX_CUCM_PORTS, ConfigError, SipConfig
from ciscostm.store import StoreError

log = logging.getLogger(__name__)

PATH = "/settings/sip"
TITLE = "SIP Settings"


def values_of(sip: SipConfig) -> dict[str, Any]:
    """{"sip.<name>": the value}, as the database keeps it: a list, never a tuple."""
    return {f"sip.{name}": list(value) if isinstance(value, tuple) else value
            for name, value in dataclasses.asdict(sip).items()}


DEFAULTS = values_of(SipConfig())


def _port(key: str, label: str, help: str) -> Field:
    return Field(key, label, "int", required=True, size=6, low=1024, high=65535, default=DEFAULTS[key], help=help)


# The addresses of this server and of CUCM have no default: Set to Default leaves them as they are.
GROUPS = (
    ("Cisco Unified CM Information", (
        Field("sip.gateway_ip", "This Server's Address", size=20, error="Type an IPv4 address, or nothing.",
              help="The IPv4 address where CUCM reaches this server. It is only shown on a trunk's page, in what to set in "
                   "CUCM."),
        Field("sip.cucm_nodes", "CUCM Nodes", "words", size=20, after="(one per line)",
              error="One IPv4 address per line, 8 at most.",
              help="The IPv4 addresses of the nodes that run the Cisco CallManager service, one per line, 8 at most. Incoming "
                   "calls go to the first one; if it does not answer, to the next. Calls to the providers are taken from "
                   "these addresses only."),
        Field("sip.cucm_transport", "Transport to CUCM", "choice", (("tcp", "TCP"), ("udp", "UDP")),
              default=DEFAULTS["sip.cucm_transport"],
              help="The same as in the SIP Trunk Security Profile in CUCM."),
        Field("sip.cucm_format", "Numbers Sent to CUCM", "choice", tuple(FORMATS.items()), default=DEFAULTS["sip.cucm_format"],
              help="How the called and the calling numbers are written on incoming calls. CUCM's own calls may be written in "
                   "any of these forms: Cisco STM recognizes them."),
    )),
    ("Cisco Unified CM Port Information", (
        _port("sip.cucm_port_first", "First CUCM Port",
              "Each trunk has a port of its own on CUCM's side, from this one: it is how Cisco STM knows which provider CUCM "
              "chose."),
        Field("sip.cucm_port_count", "Number of CUCM Ports", "int", required=True, size=6, low=1, high=MAX_CUCM_PORTS,
              default=DEFAULTS["sip.cucm_port_count"], help="There are as many trunks at most."),
    )),
    ("Network Address Translation (NAT) Information", (
        Field("sip.external_address", "Public Address", size=30, error="Type an address or a name, or nothing.",
              help="Behind NAT, the site's public address or name: the providers send their calls and the sound there. The "
                   "firewall must send the provider ports and the media ports to this server, from the providers' addresses "
                   "only. Empty: no NAT."),
        Field("sip.local_networks", "Local Networks", "words", size=20, after="(one per line)",
              default=DEFAULTS["sip.local_networks"], error="One IPv4 network per line, like 10.0.0.0/8.",
              help="The networks that this server reaches without NAT, one per line. They count only with a Public Address."),
    )),
    ("Provider Port Information", (
        _port("sip.provider_port", "Provider Port (UDP and TCP)", "Where this server takes the providers' calls."),
        _port("sip.provider_tls_port", "Provider Port (TLS)", "The same, for the trunks over TLS."),
    )),
    ("Media Port Information", (
        _port("sip.rtp_first", "First Media Port", "The sound of the calls uses the UDP ports from this one."),
        _port("sip.rtp_last", "Last Media Port", "To this one. A call uses 4 ports."),
    )),
    ("Emergency Number Information", (
        Field("sip.emergency_numbers", "Emergency Numbers", "words", size=20, after="(one per line)",
              default=DEFAULTS["sip.emergency_numbers"], error="Numbers of 2 to 6 digits, one per line.",
              help="They always go through, whatever a trunk's number of calls and blocked prefixes. The list holds France's at "
                   "first: in another country, replace them with that country's, one per line, of 2 to 6 digits. A number that "
                   "is not in the list is refused when the trunk already has its Maximum Calls."),
    )),
)
FIELDS = tuple(field for _legend, fields in GROUPS for field in fields)

# The rules between several settings: (what config.py says, the field that it concerns, what the page says).
RULES = (
    ("the SIP ports overlap", "sip.provider_port",
     "The provider ports, the CUCM ports and the media ports must all be different."),
    ("sip.rtp_last must be after", "sip.rtp_last", "The last media port must come after the first one."),
    ("go past 65535", "sip.cucm_port_count", "The CUCM ports go past 65535."),
)
RESTART = ("A change of a port, of the transport to CUCM, of the public address or of the local networks makes Asterisk start "
           "again: Apply Config asks first, because the calls in progress are cut.")


def broken_rule(exc: ConfigError) -> dict[str, str]:
    """{the field, or "" for the whole configuration: what the page says}"""
    for fragment, key, sentence in RULES:
        if fragment in str(exc):
            return {key: sentence}
    return {"": f"The configuration is refused ({exc})."}


@dataclass
class Saved:
    """The settings as they are saved now."""

    stored: dict[str, Any]  # what the database holds
    values: dict[str, Any]  # every setting, with the defaults
    problem: str = ""  # why the database's cannot be used: somebody changed it by hand


class SettingsPages:
    """(a part of AdminViews)"""

    def settings_routes(self) -> list[Route]:
        return [Route(f"/ui{PATH}", self.settings),
                Route(f"/ui{PATH}/save", self.save_settings, methods=["POST"])]

    async def settings(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        return self._settings_page(session, await asyncio.to_thread(self._saved))

    def _settings_page(self, session: Session, saved: Saved, status: int = 200, *, shown: Mapping[str, Any] | None = None,
                       errors: Mapping[str, str] | None = None, messages: Iterable[tuple[str, str]] = ()) -> Response:
        """`shown`: what the fields hold instead of the saved values; `errors`: what is wrong with it."""
        shown, errors = shown or {}, errors or {}

        def row(f: Field) -> Row:
            return Row(f, shown.get(f.key, forms.as_text(f, saved.values[f.key])), errors.get(f.key, ""))

        problem = [("error", saved.problem)] if saved.problem else []
        return self.page(
            "ciscoapps/form.html", session, status, title=TITLE, topic="sip-settings", related=[("trunks", "Trunks")],
            buttons=[SAVE, SET_TO_DEFAULT, Button("Apply Config", "apply", post="/trunks/apply", hidden={"back": "sip"})],
            messages=[("error", forms.refused(errors, FIELDS))] if errors else messages,
            notices=[*problem, *self._trunk_notices()], notes=[RESTART],
            groups=[*(Group(legend, [row(f) for f in fields], parameters=True) for legend, fields in GROUPS),
                    *(forms.unusable(FIELDS, saved.stored, saved.values) if saved.problem else [])],
            save=f"{PATH}/save", digest=forms.digest(saved.stored))

    async def save_settings(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        saved = await asyncio.to_thread(self._saved)
        if form.get("digest") != forms.digest(saved.stored):
            return self._settings_changed(session, saved)
        typed = forms.read(FIELDS, form, check=self._why_not)
        if form.get("action") == SET_TO_DEFAULT.action:  # nothing is saved
            defaults = {f.key: forms.as_text(f, f.default) for f in FIELDS if f.has_default}
            return self._settings_page(session, saved, shown={**typed.texts, **defaults},
                                       messages=[("warning", texts.SUGGESTED)])
        if typed.errors:
            return self._settings_page(session, saved, 400, shown=typed.texts, errors=typed.errors)
        changes = forms.to_write(typed.values, saved.stored, DEFAULTS)
        if not changes:
            session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(PATH)
        try:
            self._parse({**saved.stored, **changes})
        except ConfigError as exc:
            return self._settings_page(session, saved, 400, shown=typed.texts, errors=broken_rule(exc))
        try:
            written = await asyncio.to_thread(self._write_settings, saved.stored, changes, session.userid)
        except (StoreError, sqlite3.Error) as exc:
            log.error("%s: saving “%s” failed: %s", session.userid, TITLE, exc)
            return self._settings_page(session, saved, 500, shown=typed.texts,
                                       errors={"": "The database could not be written."})
        if not written:
            return self._settings_changed(session, await asyncio.to_thread(self._saved))
        log.info("%s saved “%s”: %s", session.userid, TITLE, "; ".join(
            f"{key} back to its default" if value is None else f"{key} = {value!r}" for key, value in changes.items()))
        session.flash.append(("info", texts.UPDATED))
        return self._redirect(PATH)

    def _settings_changed(self, session: Session, saved: Saved) -> Response:
        """Somebody else saved the settings while the page was open: the page again, with their values. It does not say who:
        a value put back to its default leaves no trace of it."""
        log.warning("%s saved “%s” over settings changed meanwhile: refused", session.userid, TITLE)
        return self._settings_page(session, saved, 409,
                                   messages=[("error", texts.changed_meanwhile("This configuration"))])

    def _why_not(self, f: Field, value: Any) -> str | None:
        """What config.py refuses in one value. Not in a number: its field has its limits, and the rules between the ports
        need them all."""
        if f.kind != "int":
            try:
                self._parse({f.key: value})
            except ConfigError:
                return f.error
        return None

    def _parse(self, stored: Mapping[str, Any]) -> SipConfig:
        """The settings that these values give, as the service would use them. Raises ConfigError."""
        return config.parse({}, self.state.cfg.path, {k: v for k, v in stored.items() if v is not None}).sip

    # ----- the database: in a thread, the other pages do not wait for it --------------------------

    def _saved(self) -> Saved:
        store, stored = self.state.store, {}
        try:
            stored = store.settings()
            return Saved(stored, values_of(self._parse(stored)))
        except (StoreError, ConfigError) as exc:
            return Saved(stored, values_of(self.state.current().sip),
                         f"The settings saved in the database cannot be used ({exc}): the page shows those in service.")

    def _write_settings(self, shown: Mapping[str, Any], changes: Mapping[str, Any], by: str) -> bool:
        """Nothing is written (False) when somebody saved since `shown` was read."""
        store = self.state.store
        if store.settings() != shown:
            return False
        store.set_settings(changes, by)
        return True
