"""The settings the config page sets (config.PAGE_SETTINGS), as its pages show and read them.

Each setting has a label, a kind of field, what the page says when a value is refused (its
placeholders filled where shown: filled(), field_text()), and three conversions that agree
with each other:
    shown(cfg, key)      the value a Config holds, as stored in the database (JSON)
    as_text(field, v)    that value as the form shows it
    parse(field, text)   what was typed, as it would be stored (FieldProblem if it cannot be)
so that parse(as_text(shown(...))) gives the same value back: a setting the admin did not
touch is never seen as changed. check() then validates a value as config.py does (with the
page's own message), and whole() the complete configuration it would give.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ciscostm import config as config_mod
from ciscostm.config import Config, ConfigError
from ciscostm.plural import plural

TEXT_MAX = 255
LIST_MAX = 100  # names, addresses or prefixes in one list
SHOWN_MAX = 128 * 1024  # what was typed in a refused field, shown again
CR, LF, CRLF = "\r", "\n", "\r\n"
LIMITS = {"max_ports": config_mod.MAX_CUCM_PORTS}  # placeholders of the texts


def refused(count: int) -> str:
    """What a page says when `count` values are refused."""
    return plural("{count} value to correct (marked under the fields).",
                  "{count} values to correct (marked under the fields).", count).format(count=count)


class FieldProblem(Exception):
    """A value typed on a page cannot be used: `message` says why."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key
        self.message = message


@dataclass(frozen=True)
class Field:
    key: str  # "section.name", as config.PAGE_SETTINGS
    label: str
    kind: str  # "text", "int", "lines" (one per line), "words" (spaces, commas or lines), "choice", "bool";
    # on web/entry.py's pages also "optint" (or nothing), "checks" (several choices), "password" and "secret"
    note: str  # under the field: what it is ({max_ports}: LIMITS)
    error: str  # when a value is refused (as the note)
    choices: tuple[tuple[str, str], ...] = ()  # (value, as the page names it)
    required: bool = False
    size: int = 40
    placeholder: str = ""

    @property
    def name(self) -> str:
        """The form field's name ("sip.gateway_ip" -> "sip-gateway-ip")."""
        return self.key.replace(".", "-").replace("_", "-")


YES_NO = (("1", "Yes"), ("0", "No"))
CHOOSE = "Choose one of the values offered."

FIELDS: dict[str, Field] = {f.key: f for f in (
    Field("sip.gateway_ip", "This Server's Address", "text",
          "The IPv4 address CUCM reaches this server at. Only shown on a trunk's page, in what to set in CUCM.",
          "Type an IPv4 address, or nothing.", size=20, placeholder="192.0.2.10"),
    Field("sip.cucm_nodes", "CUCM Nodes", "words",
          "The IPv4 addresses of the nodes that run Cisco CallManager, one per line: incoming calls go to the first one "
          "that answers, and only these addresses may call out.", "One IPv4 address per line, 8 at most.", size=20,
          placeholder="192.0.2.11"),
    Field("sip.cucm_transport", "Transport to CUCM", "choice", "As the SIP Trunk Security Profile's in CUCM.", CHOOSE,
          (("tcp", "TCP"), ("udp", "UDP"))),
    Field("sip.cucm_format", "Numbers Sent to CUCM", "choice", "How called and calling numbers are written.", CHOOSE,
          tuple(config_mod.FORMATS.items())),
    Field("sip.cucm_port_first", "First CUCM Port", "int",
          "Each trunk has a port of its own on CUCM's side, from this one.", "A port number from 1024 to 65535.",
          required=True, size=6),
    Field("sip.cucm_port_count", "Number of CUCM Ports", "int", "As many trunks at most (1 to {max_ports}).",
          "A number from 1 to {max_ports}.", required=True, size=6),
    Field("sip.external_address", "Public Address", "text",
          "This site's public address or name, if this server is behind NAT. Empty: no NAT.",
          "Type an address or a name, or nothing.", size=30),
    Field("sip.local_networks", "Local Networks", "words",
          "The networks reached without NAT, one per line.", "One IPv4 network per line, like 10.0.0.0/8.", size=20),
    Field("sip.provider_port", "Provider Port (UDP and TCP)", "int", "Where this server takes the providers' calls.",
          "A port number from 1024 to 65535.", required=True, size=6),
    Field("sip.provider_tls_port", "Provider Port (TLS)", "int", "The same, for trunks over TLS.",
          "A port number from 1024 to 65535.", required=True, size=6),
    Field("sip.rtp_first", "First Media Port", "int", "The calls' media uses UDP ports from this one.",
          "A port number from 1024 to 65535.", required=True, size=6),
    Field("sip.rtp_last", "Last Media Port", "int", "To this one: 4 ports per call.",
          "A port number from 1024 to 65535.", required=True, size=6),
    Field("sip.emergency_numbers", "Emergency Numbers", "words",
          "Your country's, one per line: always let through, whatever a trunk's limits.",
          "Numbers of 2 to 6 digits, one per line.", size=20),
)}
assert set(FIELDS) == set(config_mod.PAGE_SETTINGS), "every page setting has a field"


def field_text(message: str) -> str:
    """One of a field's texts (its note or error), LIMITS filled in."""
    return message.format(**LIMITS) if message else message


def filled(field: Field) -> Field:
    """`field` as a page shows it: its texts with LIMITS filled in."""
    return dataclasses.replace(field, note=field_text(field.note), error=field_text(field.error))


def shown(cfg: Config, key: str) -> Any:
    """The value `cfg` holds for this setting, as the database would keep it."""
    section, name = key.split(".", 1)
    value = getattr(getattr(cfg, section), name)
    if isinstance(value, tuple):
        return list(value)
    return value


def as_text(field: Field, value: Any) -> str:
    """A stored value as its form field shows it."""
    if field.kind in ("lines", "words"):
        return "\n".join(str(v) for v in value or ())
    if field.kind == "bool":
        return "1" if value else "0"
    return "" if value is None else str(value)


def parse(field: Field, text: str) -> Any:
    """What was typed in a field, as it would be stored. FieldProblem if it cannot be."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if field.kind in ("lines", "words"):
        parts = text.split("\n") if field.kind == "lines" else re.split(r"[\s,;]+", text)
        values: list[str] = []
        for part in parts:
            part = _clean(part)
            if part and part.casefold() not in {v.casefold() for v in values}:
                values.append(part)
        if len(values) > LIST_MAX:
            raise FieldProblem(field.key, "{max} values at most.".format(max=LIST_MAX))
        return values
    value = _clean(text)
    if len(value) > TEXT_MAX:
        raise FieldProblem(field.key, "{max} characters at most.".format(max=TEXT_MAX))
    if field.kind == "optint" and not value:
        return None
    if field.kind in ("int", "optint"):
        if not re.fullmatch(r"[0-9]{1,8}", value):
            raise FieldProblem(field.key, field_text(field.error))
        return int(value)
    if field.kind in ("choice", "bool"):
        if value not in {c for c, _name in field.choices}:
            raise FieldProblem(field.key, field_text(field.error))
        return value == "1" if field.kind == "bool" else value
    return value


def parse_lenient(field: Field, text: str) -> Any:
    """What was typed in a refused field, to show it again as typed (not stored)."""
    text = text.replace(CRLF, LF).replace(CR, LF)
    if field.kind in ("lines", "words"):
        return [_clean(p)[:TEXT_MAX] for p in text.split(LF) if _clean(p)][:LIST_MAX * 2]
    return _clean(text)[:TEXT_MAX]


def _clean(text: str) -> str:
    """One value as typed: no control characters, white space at its ends dropped."""
    return "".join(c for c in text if ord(c) >= 32 and ord(c) != 127).strip()


def check(field: Field, value: Any, path: Path) -> None:
    """Validate one value as config.py does, with the page's own message (FieldProblem)."""
    if field.required and value in ("", [], None):
        raise FieldProblem(field.key, field_text(field.error))
    try:
        config_mod.parse({}, path, {field.key: value})
    except ConfigError as exc:
        if whole_problem(exc)[0] is None:  # else a rule between several settings: whole() says it
            raise FieldProblem(field.key, field_text(field.error)) from None


def problems(values: Mapping[str, Any], path: Path) -> dict[str, str]:
    """{key: the page's message} for the values that cannot be used, each checked on its own."""
    out = {}
    for key, value in values.items():
        try:
            check(FIELDS[key], value, path)
        except FieldProblem as problem:
            out[key] = problem.message
    return out


def whole(path: Path, overrides: Mapping[str, Any]) -> Config:
    """The configuration the file and these settings give, validated as at start (ConfigError)."""
    return config_mod.load(path, {k: v for k, v in overrides.items() if v is not None})


# Problems of the configuration as a whole, as the pages say them (and the field they concern).
WHOLE_PROBLEMS = (
    ("the SIP ports overlap", "sip.provider_port",
     "The provider ports, the CUCM ports and the media ports must all be different."),
    ("sip.rtp_last must be after", "sip.rtp_last", "The last media port must come after the first one."),
    ("go past 65535", "sip.cucm_port_count", "The CUCM ports go past 65535."),
)


def whole_problem(exc: ConfigError) -> tuple[str | None, str]:
    """(the field it concerns or None, the page's message) for a refused configuration."""
    text = str(exc)
    for fragment, key, message in WHOLE_PROBLEMS:
        if fragment in text:
            return key, message
    return None, "The complete configuration is refused ({reason}).".format(reason=text)


def digest(settings: Mapping[str, Any], keys: Iterable[str], extra: object = None) -> str:
    """A short digest of the settings a page shows (and of `extra`, e.g. when the password
    was set): a page saved over settings changed since it was shown is refused."""
    shown_now = {k: settings.get(k) for k in sorted(keys)}
    text = json.dumps([shown_now, extra], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:20]
