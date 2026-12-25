"""Load and validate the configuration: the TOML file, and the settings set on the config page.

The file holds only what Cisco STM needs before its database and pages exist (BOOTSTRAP: the
database, where the service listens, the config page's own address); the installer writes
it. Every other setting (PAGE_SETTINGS) is set on the config page only: it is kept in the
database (store.settings), else it has its default. parse() takes those as `overrides` and
validates everything the same way, and Config.origins says where each value comes from
("database" or "default"). The login, the administrators, CUCM's settings and the time zone are
cisco-apps', the same for every application of the host: none of them is here. A page setting
written in the file is ignored and reported (Config.notes). Passwords and keys are never in the file
(the config page keeps them in the database). Unknown or misspelled settings are errors, so a typo
never falls back to a default silently.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ciscostm.net import IPAddress, parse_ip

DEFAULT_PATH = Path("/etc/cisco-stm/config.toml")

SECTIONS = ("sip", "web", "database")
SHARED = "set on Cisco Apps Administration, for every application of this server"
# Sections of older versions: accepted, ignored, and reported (Config.notes).
OBSOLETE_SECTIONS: dict[str, str] = {
    "cucm": f"config.toml still has a [cucm] section: ignored, CUCM's settings are {SHARED}. Remove it from config.toml.",
}

# The settings the config page sets (kept in the database; never read from the file). The
# others (BOOTSTRAP) stay in the file: Cisco STM needs them before its database and pages exist.
PAGE_SETTINGS = (
    "sip.gateway_ip", "sip.cucm_nodes", "sip.cucm_transport", "sip.cucm_format", "sip.cucm_port_first",
    "sip.cucm_port_count", "sip.external_address", "sip.local_networks", "sip.provider_port", "sip.provider_tls_port",
    "sip.rtp_first", "sip.rtp_last", "sip.emergency_numbers",
)
# Their section: read again from the database each time Asterisk's files are written (server.State.current), so that
# "Apply Config" puts a change in service, without a restart of Cisco STM.
PAGE_SECTIONS = ("sip",)
BOOTSTRAP = (
    "database.path", "web.listen_socket", "web.listen_host", "web.listen_port", "web.trusted_proxies",
    "web.admin_base_url",
)
# The config page's menu entries that set the settings (PAGE_SETTINGS).
SIP_MENU = "System > SIP Settings"
SETTING_MENUS = (SIP_MENU,)
# Settings older versions read from the file that no page setting takes as they are: accepted,
# ignored, and reported (Config.notes; {value}: what the file sets).
OLD_SETTINGS: dict[str, str] = {
    f"web.{name}": f"config.toml still sets web.{name} = {{value}}: ignored, it is {SHARED}. Remove it from config.toml."
    for name in ("timezone", "admin_groups", "admin_users", "admin_refresh_seconds")
}
# How a number is written towards CUCM (sip.cucm_format) and each provider.
FORMATS = {"e164plus": "+33123456789", "e164": "33123456789", "intl": "0033123456789", "national": "0123456789"}
MAX_CUCM_PORTS = 200

_MISSING = object()


class ConfigError(Exception):
    """The configuration file is missing, unreadable or invalid."""


@dataclass(frozen=True)
class SipConfig:
    """What every trunk shares: this server's addresses and ports, and CUCM's nodes."""

    gateway_ip: str = ""  # this server's address as CUCM sees it: only shown, in what to set in CUCM
    cucm_nodes: tuple[str, ...] = ()  # CUCM's call processing nodes, tried in this order
    cucm_transport: str = "tcp"
    cucm_format: str = "e164plus"
    cucm_port_first: int = 5071  # one port per trunk, from this one
    cucm_port_count: int = 20
    external_address: str = ""  # the public address, behind NAT
    local_networks: tuple[str, ...] = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    provider_port: int = 5060
    provider_tls_port: int = 5061
    rtp_first: int = 10000
    rtp_last: int = 10999
    emergency_numbers: tuple[str, ...] = ("112", "15", "17", "18", "114", "115", "119")

    def pool(self) -> range:
        """The ports CUCM's trunks use."""
        return range(self.cucm_port_first, self.cucm_port_first + self.cucm_port_count)


@dataclass(frozen=True)
class WebConfig:
    listen_host: str
    listen_port: int
    listen_socket: str  # Unix socket path; when set, it replaces listen_host/listen_port
    trusted_proxies: frozenset[IPAddress]  # over TCP: where Apache connects from
    # The users' config page, e.g. https://svc.example.net/stm (empty = no config page).
    admin_base_url: str = ""


@dataclass(frozen=True)
class DatabaseConfig:
    path: Path


@dataclass(frozen=True)
class Config:
    path: Path
    sip: SipConfig
    web: WebConfig
    database: DatabaseConfig
    notes: tuple[str, ...] = ()  # worth telling an administrator (an obsolete section, a setting ignored...)
    # Where each PAGE_SETTINGS value comes from: "database" (the config page) or "default".
    origins: Mapping[str, str] = field(default_factory=dict)


class _Section:
    """Typed access to one [section] of the file, with clear error messages."""

    def __init__(self, data: dict[str, Any], name: str) -> None:
        raw = data.get(name, {})
        if not isinstance(raw, dict):
            raise ConfigError(f"[{name}] must be a table")
        self._data = raw
        self._name = name
        self._used: set[str] = set()

    def _get(self, key: str, default: Any) -> Any:
        self._used.add(key)
        if key in self._data:
            return self._data[key]
        if default is _MISSING:
            raise ConfigError(f"missing setting {self._name}.{key}")
        return default

    def unknown_keys(self) -> list[str]:
        return sorted(set(self._data) - self._used)

    def str(self, key: str, default: Any = _MISSING) -> str:
        value = self._get(key, default)
        if not isinstance(value, str):
            raise ConfigError(f"{self._name}.{key} must be a string")
        return value.strip()

    def int(self, key: str, default: Any = _MISSING, *, minimum: int = 0) -> int:
        value = self._get(key, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{self._name}.{key} must be an integer")
        if value < minimum:
            raise ConfigError(f"{self._name}.{key} must be at least {minimum}")
        return value

    def bool(self, key: str, default: Any = _MISSING) -> bool:
        value = self._get(key, default)
        if not isinstance(value, bool):
            raise ConfigError(f"{self._name}.{key} must be true or false")
        return value

    def str_list(self, key: str, default: Any = _MISSING) -> tuple[str, ...]:
        value = self._get(key, default)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ConfigError(f"{self._name}.{key} must be a list of strings")
        return tuple(v.strip() for v in value if v.strip())

    def choice(self, key: str, choices: tuple[str, ...], default: Any = _MISSING) -> str:
        value = self.str(key, default)
        if value not in choices:
            raise ConfigError(f"{self._name}.{key} must be one of: {', '.join(choices)}")
        return value


_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)


def _host(value: str, setting: str) -> str:
    """A bare host name or IP address (no scheme, port, path or IPv6 zone)."""
    if value and "%" not in value and parse_ip(value) is not None:
        return value
    if _HOSTNAME_RE.match(value):
        return value
    raise ConfigError(f"{setting}: {value!r} must be a host name or IP address, without scheme, port or path")


def _admin_url(url: str) -> None:
    """https://, an ASCII host name or IP (browsers send IDN hosts in punycode),
    a valid port, no user name, query or fragment."""
    message = (
        "web.admin_base_url must be an https:// address such as https://host.example.net/stm "
        "(the login's cookie is never sent over plain HTTP)"
    )
    if not re.match(r"^https://[^/?#\s@]+(/[^?#\s]*)?$", url):
        raise ConfigError(message)
    parts = urlsplit(url)
    try:
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        raise ConfigError(f"{message}: bad port") from None
    host = parts.hostname or ""
    if not host or not host.isascii():
        raise ConfigError(f"{message}; write an international host name in its xn-- (punycode) form")
    if parse_ip(host) is None and not _HOSTNAME_RE.match(host):
        raise ConfigError(message)


def _web(web: _Section) -> WebConfig:
    host = web.str("listen_host", "127.0.0.1")
    if parse_ip(host) is None:
        raise ConfigError("web.listen_host must be an IP address (normally 127.0.0.1, behind Apache)")
    proxies = []
    for value in web.str_list("trusted_proxies", ["127.0.0.1", "::1"]):
        ip = parse_ip(value)
        if ip is None:
            raise ConfigError(f"web.trusted_proxies: not an IP address: {value!r}")
        proxies.append(ip)
    port = web.int("listen_port", 8088, minimum=1)
    if port > 65535:
        raise ConfigError("web.listen_port must be at most 65535")
    socket_path = web.str("listen_socket", "")
    if socket_path and not socket_path.startswith("/"):
        raise ConfigError("web.listen_socket must be an absolute path, e.g. /run/cisco-stm/http.sock")
    admin_url = web.str("admin_base_url", "").rstrip("/")
    if admin_url:
        _admin_url(admin_url)
    return WebConfig(
        listen_host=host,
        listen_port=port,
        listen_socket=socket_path,
        trusted_proxies=frozenset(proxies),
        admin_base_url=admin_url,
    )


def _port(sip: _Section, key: str, default: int) -> int:
    port = sip.int(key, default, minimum=1024)
    if port > 65535:
        raise ConfigError(f"sip.{key} must be at most 65535")
    return port


def _ipv4(value: str, setting: str) -> str:
    ip = parse_ip(value)
    if ip is None or ip.version != 4:
        raise ConfigError(f"{setting}: {value!r} is not an IPv4 address")
    return str(ip)


def _sip(sip: _Section) -> SipConfig:
    default = SipConfig()
    gateway, external = sip.str("gateway_ip", ""), sip.str("external_address", "")
    networks = []
    for value in sip.str_list("local_networks", list(default.local_networks)):
        try:
            networks.append(str(ipaddress.IPv4Network(value, strict=False)))
        except ValueError:
            raise ConfigError(f"sip.local_networks: {value!r} is not an IPv4 network") from None
    numbers = sip.str_list("emergency_numbers", list(default.emergency_numbers))
    for value in numbers:
        if not re.fullmatch(r"[0-9]{2,6}", value):
            raise ConfigError(f"sip.emergency_numbers: {value!r} is not a number of 2 to 6 digits")
    count = sip.int("cucm_port_count", default.cucm_port_count, minimum=1)
    if count > MAX_CUCM_PORTS:
        raise ConfigError(f"sip.cucm_port_count must be at most {MAX_CUCM_PORTS}")
    cfg = SipConfig(
        gateway_ip=_ipv4(gateway, "sip.gateway_ip") if gateway else "",
        cucm_nodes=tuple(dict.fromkeys(_ipv4(v, "sip.cucm_nodes") for v in sip.str_list("cucm_nodes", []))),
        cucm_transport=sip.choice("cucm_transport", ("tcp", "udp"), default.cucm_transport),
        cucm_format=sip.choice("cucm_format", tuple(FORMATS), default.cucm_format),
        cucm_port_first=_port(sip, "cucm_port_first", default.cucm_port_first),
        cucm_port_count=count,
        external_address=_host(external, "sip.external_address") if external else "",
        local_networks=tuple(networks),
        provider_port=_port(sip, "provider_port", default.provider_port),
        provider_tls_port=_port(sip, "provider_tls_port", default.provider_tls_port),
        rtp_first=_port(sip, "rtp_first", default.rtp_first),
        rtp_last=_port(sip, "rtp_last", default.rtp_last),
        emergency_numbers=numbers,
    )
    if len(cfg.cucm_nodes) > 8:
        raise ConfigError("sip.cucm_nodes: 8 nodes at most")
    if cfg.pool()[-1] > 65535:
        raise ConfigError("the ports of sip.cucm_port_first and sip.cucm_port_count go past 65535")
    if cfg.rtp_last - cfg.rtp_first < 3:
        raise ConfigError("sip.rtp_last must be after sip.rtp_first")
    sides = {cfg.provider_port, cfg.provider_tls_port}
    media = range(cfg.rtp_first, cfg.rtp_last + 1)
    if len(sides) < 2 or sides & set(cfg.pool()) or any(p in media for p in (*sides, *cfg.pool())):
        raise ConfigError("the SIP ports overlap")
    return cfg


def setting_menu(key: str) -> str:
    """The config page's menu entry that sets a PAGE_SETTINGS key ("sip.cucm_nodes")."""
    return {"sip": SIP_MENU}[key.split(".", 1)[0]]


def default_path() -> Path:
    return Path(os.environ.get("CISCO_STM_CONFIG", DEFAULT_PATH))


def load(path: str | Path | None = None, overrides: Mapping[str, Any] | None = None) -> Config:
    """Read and validate the configuration file, with the config page's settings
    (`overrides`: {"section.key": value}, store.settings())."""
    path = Path(path) if path else default_path()
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"configuration file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path}: not UTF-8 text") from None
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror or exc}") from None
    return parse(data, path, overrides)


def _shown(value: Any) -> str:
    """An ignored value, for a note: as it is if it is printable text, else escaped."""
    return value if isinstance(value, str) and value.isprintable() else repr(value)


def _ignored_note(keys: list[str]) -> str:
    """What to tell an admin whose config.toml still sets page settings (ignored)."""
    menus = [menu for menu in SETTING_MENUS if any(setting_menu(key) == menu for key in keys)]
    them = "it" if len(keys) == 1 else "them"
    return (f"config.toml still sets {', '.join(keys)}: ignored, {'it is' if len(keys) == 1 else 'they are'} set on "
            f"the config page only ({'; '.join(menus)}). Remove {them} from config.toml (set {them} there first if "
            f"{'it is' if len(keys) == 1 else 'they are'} not set yet).")


def _merged(data: dict[str, Any], overrides: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    """The file's settings less the ones it may no longer set (page settings, OLD_SETTINGS),
    plus the config page's; where each page setting comes from; and the notes on what the
    file still sets in vain."""
    unknown = sorted(set(overrides) - set(PAGE_SETTINGS))
    if unknown:
        raise ConfigError(f"settings that the config page may not set: {', '.join(unknown)}")
    merged = {name: dict(value) if isinstance(value, dict) else value for name, value in data.items()}
    ignored = {}  # known keys only, and their values: a misspelled one stays an error
    for key in (*PAGE_SETTINGS, *OLD_SETTINGS):
        section, name = key.split(".", 1)
        if isinstance(merged.get(section), dict) and name in merged[section]:
            ignored[key] = merged[section].pop(name)
    for key, value in overrides.items():
        section, name = key.split(".", 1)
        merged.setdefault(section, {})
        if not isinstance(merged[section], dict):
            raise ConfigError(f"[{section}] must be a table")
        merged[section][name] = value
    origins = {key: "database" if key in overrides else "default" for key in PAGE_SETTINGS}
    pages = [key for key in ignored if key in PAGE_SETTINGS]
    notes = [_ignored_note(pages)] if pages else []
    notes += [OLD_SETTINGS[key].format(value=_shown(value)) for key, value in ignored.items() if key in OLD_SETTINGS]
    return merged, origins, notes


def parse(data: dict[str, Any], path: Path, overrides: Mapping[str, Any] | None = None) -> Config:
    data, origins, ignored = _merged(data, overrides or {})
    unknown = sorted(set(data) - set(SECTIONS) - set(OBSOLETE_SECTIONS))
    if unknown:
        raise ConfigError(f"unknown section or setting at top level: {', '.join(unknown)}")
    sip = _Section(data, "sip")
    web = _Section(data, "web")
    database = _Section(data, "database")

    cfg = Config(
        path=path,
        sip=_sip(sip),
        web=_web(web),
        database=DatabaseConfig(path=Path(database.str("path", "/var/lib/cisco-stm/cisco-stm.db"))),
        notes=(*(note for name, note in OBSOLETE_SECTIONS.items() if name in data), *ignored),
        origins=origins,
    )

    for section in (sip, web, database):
        extra = section.unknown_keys()
        if extra:
            raise ConfigError(f"unknown setting(s) in [{section._name}]: {', '.join(extra)}")
    return cfg
