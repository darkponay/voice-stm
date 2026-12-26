"""The SIP trunks Cisco STM registers to providers, in its database: their checks (the words of their page),
their reads and writes, and the providers' starting values.

A trunk's password is a secret of the store ("trunk.<id>.password"): it is never in the dataclass, only in what
password() returns to the code that writes Asterisk's files. Everything else here ends up in those files too, so
each text is checked narrowly enough that it cannot add a line or a section to them.
"""

from __future__ import annotations

import ipaddress
import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields

from ciscostm.config import FORMATS, SipConfig
from ciscostm.store import Store, _now

REGISTER, BY_IP = "register", "ip"
AUTH_MODES = {REGISTER: "Registration (user name and password)", BY_IP: "IP address (no registration)"}
TRANSPORTS = {"udp": "UDP", "tcp": "TCP", "tls": "TLS"}
CODECS = {"alaw": "G.711 A-law", "ulaw": "G.711 mu-law", "g722": "G.722", "g729": "G.729", "opus": "Opus"}
DTMF = {"rfc4733": "RFC 2833 / 4733", "info": "SIP INFO", "inband": "In band", "auto": "Automatic"}
DID_SOURCES = {"request": "The request (Request-URI)", "to": "The To header"}
CALLER_ID = {"from": "From header", "pai": "P-Asserted-Identity header", "rpid": "Remote-Party-ID header"}
MAX_RANGE = 1000  # numbers in one range
MAX_ITEMS = 200

NAME_RULE = "Letters, digits, spaces and . _ - ( ), 50 characters at most, starting with a letter or a digit."
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9 ._()-]{0,48}[A-Za-z0-9.)])?$")
_USER = re.compile(r"^[A-Za-z0-9._+@-]{0,80}$")
_HOST = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}"
                   r"[A-Za-z0-9])?)*$")
_NUMBER = re.compile(r"[1-9][0-9]{6,14}")


class TrunkError(Exception):
    """A trunk cannot be written: the message says why, for the page. `key`: the field whose value another trunk has."""

    def __init__(self, message: str, key: str = "") -> None:
        super().__init__(message)
        self.key = key


@dataclass(frozen=True)
class Trunk:
    name: str = ""
    provider: str = "generic"
    enabled: bool = True
    # The provider's account.
    auth_mode: str = REGISTER
    username: str = ""
    auth_username: str = ""
    server: str = ""
    port: int | None = None
    domain: str = ""
    outbound_proxy: str = ""
    transport: str = "udp"
    srtp: bool = False
    expiration: int = 1800
    match_addresses: tuple[str, ...] = ()
    # Calls.
    codecs: tuple[str, ...] = ("alaw", "ulaw")
    dtmf: str = "rfc4733"
    t38: bool = False
    max_calls: int = 2
    allow_international: bool = False
    blocked_prefixes: tuple[str, ...] = ()
    # Numbers, as international digits without "+" (33123456789).
    main_number: str = ""
    numbers: tuple[str, ...] = ()
    country_code: str = "33"
    intl_prefix: str = "00"
    national_prefix: str = "0"
    provider_format: str = "e164plus"
    did_source: str = "request"
    caller_id_method: str = "from"
    # The port CUCM's own SIP trunk uses for this provider; None: a free one is chosen.
    cucm_port: int | None = None
    id: int = 0
    set_at: str = ""
    set_by: str | None = None

    @property
    def registers(self) -> bool:
        return self.auth_mode == REGISTER

    def all_numbers(self) -> list[str]:
        out = {self.main_number} if self.main_number else set()
        for item in self.numbers:
            first, _, last = item.partition("-")
            out.update(str(n) for n in range(int(first), int(last or first) + 1))
        return sorted(out)


@dataclass(frozen=True)
class Provider:
    title: str
    note: str
    defaults: Mapping[str, object]


PROVIDERS = {
    "ovh": Provider(
        "OVHcloud",
        "The user name, the password and the server are in the OVHcloud control panel, with the SIP trunk's line. How this "
        "provider sends the number called and takes the caller's number are starting values: check them with a call each way.",
        {"server": "siptrunk.ovh.net", "provider_format": "intl"}),
    "generic": Provider("Other SIP Provider", "The values are in the provider's documentation of its SIP trunk.", {}),
}


def new_trunk(provider: str) -> Trunk:
    return Trunk(provider=provider, **PROVIDERS[provider].defaults)


def is_host(value: str) -> bool:
    """A host name, or an IPv4 address (Asterisk's side is IPv4 only)."""
    if re.fullmatch(r"[0-9.]+", value):
        return is_ipv4(value)
    return bool(_HOST.match(value))


def is_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def digits(value: str) -> str:
    """A number as typed, without the separators people write."""
    return re.sub(r"[\s.()+]", "", value)


def check(t: Trunk, sip: SipConfig) -> dict[str, str]:
    """{field: what is wrong with it}, in the words of the trunk's page."""
    errors: dict[str, str] = {}
    if not _NAME.match(t.name):
        errors["name"] = NAME_RULE
    if t.registers and not t.username:
        errors["username"] = "Type the user name the provider gave: this trunk registers with it."
    for key in ("username", "auth_username"):
        if not _USER.match(getattr(t, key)):
            errors[key] = "Letters, digits and . _ + @ - only."
    if "@" in t.username:
        errors["username"] = "Type the part before the @ here, and the domain in “SIP Domain”."
    if not is_host(t.server):
        errors["server"] = "Type a host name or an IPv4 address, without sip: or a port."
    for key in ("domain", "outbound_proxy"):
        if getattr(t, key) and not is_host(getattr(t, key)):
            errors[key] = "Type a host name or an IPv4 address, or nothing."
    if t.port is not None and not 1 <= t.port <= 65535:
        errors["port"] = "A port number from 1 to 65535, or nothing."
    if not 60 <= t.expiration <= 86400:
        errors["expiration"] = "A number of seconds from 60 to 86400."
    for value in t.match_addresses:
        if "/" in value:
            try:
                network = ipaddress.IPv4Network(value, strict=False)
            except ValueError:
                errors["match_addresses"] = f"“{value[:60]}” is not an IPv4 network."
                break
            if network.prefixlen < 8:
                errors["match_addresses"] = f"“{value[:60]}” would accept calls from too much of the Internet."
        elif not is_host(value):
            errors["match_addresses"] = f"“{value[:60]}” is not a host name, an IPv4 address or a network."
    if t.srtp and t.transport != "tls":
        errors["srtp"] = "SRTP needs the TLS transport: otherwise its keys travel in clear text."
    if not t.codecs:
        errors["codecs"] = "Choose one codec at least."
    if not 1 <= t.max_calls <= 1000:
        errors["max_calls"] = "A number of calls from 1 to 1000."
    if not _NUMBER.fullmatch(t.main_number):
        errors["main_number"] = "Type the full international number, like +33123456789."
    for value in t.numbers:
        first, dash, last = value.partition("-")
        if not _NUMBER.fullmatch(first) or (dash and not _NUMBER.fullmatch(last)):
            errors["numbers"] = f"“{value[:40]}” is not an international number, or a range like 33123456700-33123456799."
        elif dash and (len(first) != len(last) or not 0 <= int(last) - int(first) < MAX_RANGE):
            errors["numbers"] = f"“{value[:40]}”: a range goes up, and holds {MAX_RANGE} numbers at most."
    if any(not re.fullmatch(r"[0-9]{1,15}", p) for p in t.blocked_prefixes):
        errors["blocked_prefixes"] = "Digits only, one prefix per line, in international form (33899)."
    for key in ("numbers", "blocked_prefixes", "match_addresses"):
        if len(getattr(t, key)) > MAX_ITEMS:
            errors[key] = f"{MAX_ITEMS} lines at most."
    for key, pattern, text in (("country_code", r"[1-9][0-9]{0,2}", "1 to 3 digits, like 33."),
                               ("intl_prefix", r"[0-9]{0,4}", "4 digits at most, like 00."),
                               ("national_prefix", r"[0-9]{0,2}", "2 digits at most, like 0.")):
        if not re.fullmatch(pattern, getattr(t, key)):
            errors[key] = text
    if t.cucm_port is not None and t.cucm_port not in sip.pool():
        errors["cucm_port"] = (f"A port from {sip.cucm_port_first} to {sip.pool()[-1]} (System > SIP Settings), or nothing.")
    for key, allowed in (("auth_mode", AUTH_MODES), ("transport", TRANSPORTS), ("dtmf", DTMF), ("did_source", DID_SOURCES),
                         ("caller_id_method", CALLER_ID), ("provider_format", FORMATS), ("provider", PROVIDERS)):
        if getattr(t, key) not in allowed:
            errors[key] = "Choose one of the values offered."
    if any(c not in CODECS for c in t.codecs):
        errors["codecs"] = "Choose one of the values offered."
    return errors


_KNOWN = {f.name for f in fields(Trunk)}
_APART = ("id", "set_at", "set_by", "name", "cucm_port")  # columns of their own


class Trunks:
    def __init__(self, store: Store) -> None:
        self.store = store

    def all(self) -> list[Trunk]:
        return [_trunk(r) for r in self.store._read("SELECT * FROM trunk ORDER BY name")]

    def get(self, id: int) -> Trunk | None:
        if id >= 2**63:  # typed in the address: more than SQLite takes
            return None
        rows = self.store._read("SELECT * FROM trunk WHERE id = ?", (id,))
        return _trunk(rows[0]) if rows else None

    def save(self, trunk: Trunk, sip: SipConfig, by: str | None, password: str = "") -> int:
        """Add (id 0) or update; the caller has checked it (check)."""
        data = json.dumps({k: v for k, v in asdict(trunk).items() if k not in _APART})
        try:
            with self.store._write() as db:
                port = trunk.cucm_port
                if port is None:
                    used = {r[0] for r in db.execute("SELECT cucm_port FROM trunk WHERE id != ?", (trunk.id,))}
                    port = next((p for p in sip.pool() if p not in used), None)
                    if port is None:
                        raise TrunkError("Every CUCM port is taken: raise “Number of CUCM Ports” on System > SIP Settings.")
                values = (trunk.name, port, data, _now(), by)
                if trunk.id:
                    if not db.execute("UPDATE trunk SET name = ?, cucm_port = ?, data = ?, set_at = ?, set_by = ? WHERE id = ?",
                                      (*values, trunk.id)).rowcount:
                        raise TrunkError("It was deleted meanwhile: nothing was saved.")
                    id = trunk.id
                else:
                    id = db.execute("INSERT INTO trunk (name, cucm_port, data, set_at, set_by) VALUES (?, ?, ?, ?, ?)",
                                    values).lastrowid
                if password:
                    db.execute("INSERT OR REPLACE INTO secret (name, value, set_at, set_by) VALUES (?, ?, ?, ?)",
                               (_secret(id), password, _now(), by))
        except sqlite3.IntegrityError as problem:
            if "cucm_port" in str(problem):
                raise TrunkError(f"Another trunk uses the CUCM port {trunk.cucm_port}.", "cucm_port") from None
            raise TrunkError(f"There is already a trunk named “{trunk.name}”.", "name") from None
        return id

    def delete(self, id: int) -> None:
        with self.store._write() as db:
            db.execute("DELETE FROM trunk WHERE id = ?", (id,))
            db.execute("DELETE FROM secret WHERE name = ?", (_secret(id),))

    def password(self, id: int) -> str:
        """Only for Asterisk's files. Never log or show it."""
        return self.store.secret(_secret(id)) or ""

    def password_info(self, id: int) -> tuple[str, str | None] | None:
        return self.store.secret_info(_secret(id))


def _secret(id: int) -> str:
    return f"trunk.{id}.password"


def _trunk(row: sqlite3.Row) -> Trunk:
    data = {k: tuple(v) if isinstance(v, list) else v for k, v in json.loads(row["data"]).items() if k in _KNOWN}
    return Trunk(**{**data, **{k: row[k] for k in _APART}})
