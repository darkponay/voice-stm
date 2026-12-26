"""Command line.

    voice-stm settings                   every setting the config page sets: its value, and where it comes from (the
                                         config page or the default)
    voice-stm check                      test the host's common login (voice-apps), the database and Asterisk
    voice-stm trunks                     each trunk's status, as Asterisk gives it; 1 if one needs attention (for a
                                         monitoring system)
    voice-stm asterisk-config            write Asterisk's first files (the unit voice-stm-asterisk runs it)
    voice-stm serve                      the service

Every setting but the bootstrap file's (/etc/voice-stm/config.toml) is set on the config page: no command changes one.
The login, the administrators, CUCM's settings and the time zone are voice-apps' ("voice-apps check" tests them).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sqlite3
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voiceapps_client import Unavailable, VoiceApps

from voicestm import config as config_mod
from voicestm.asterisk import UNIT, Asterisk, AsteriskError
from voicestm.config import BOOTSTRAP, PAGE_SETTINGS, SETTING_MENUS, Config, ConfigError, setting_menu
from voicestm.server import APP
from voicestm.store import Store, StoreError
from voicestm.trunks import Trunks

log = logging.getLogger("voicestm")


# ----- the config page's settings ------------------------------------------


def origin_text(cfg: Config, key: str, info: Mapping[str, tuple[str, str | None]]) -> str:
    """Where a PAGE_SETTINGS value comes from: database (when, by whom) or default."""
    origin = cfg.origins.get(key, "default")
    if origin == "database" and key in info:
        at, by = info[key]
        return f"database (set on the config page {at}" + (f" by {by})" if by else ")")
    return origin


def _printable(text: str) -> str:
    """A value for the terminal: control characters as escapes, never sent as they are."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def setting_text(cfg: Config, key: str) -> str:
    """A setting's effective value, in TOML syntax."""
    section, name = key.split(".", 1)
    value = getattr(getattr(cfg, section), name)

    def toml(value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, (tuple, list)):
            return "[" + ", ".join(toml(v) for v in value) + "]"
        if isinstance(value, (set, frozenset)):
            return "[" + ", ".join(toml(v) for v in sorted(value, key=str)) + "]"
        return json.dumps("" if value is None else str(value), ensure_ascii=False)

    return _printable(toml(value))


def settings_summary(cfg: Config) -> str:
    """One line for voice-stm check: where the settings come from."""
    counts = Counter(cfg.origins.get(key, "default") for key in PAGE_SETTINGS)
    return f"{counts['database']} set on the config page, {counts['default']} default (see \"voice-stm settings\")"


def refuse_root(database: Path) -> None:
    """As root, refuse to open a database that belongs to another user (the voice-stm user):
    files root would leave next to it (its -wal and -shm) could stop the service. Run the
    command line as that user: sudo -u voice-stm voice-stm ..."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None or geteuid() != 0:
        return
    try:
        owner = database.parent.stat().st_uid
    except OSError:
        return  # not there yet: nothing of the service's to spoil
    if owner != 0:
        raise ConfigError(f"run voice-stm as the owner of {database.parent} (sudo -u voice-stm voice-stm ...), not as "
                          "root")


def effective_config(path: str | Path | None) -> Config:
    """The bootstrap file and the settings set on the config page (kept in the database). A
    new install has no database yet: the bootstrap file and the defaults."""
    cfg = config_mod.load(path)
    database = cfg.database.path
    refuse_root(database)
    if not database.exists():
        return cfg
    store = Store(database)
    try:
        overrides = store.settings()
    finally:
        store.close()
    return config_mod.load(path, overrides) if overrides else cfg


class Context:
    """The storage and voice-apps, opened only when a command needs them."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._apps: VoiceApps | None = None
        self._store: Store | None = None

    @property
    def apps(self) -> VoiceApps:
        if self._apps is None:
            self._apps = VoiceApps(APP)
        return self._apps

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = Store(self.cfg.database.path)
        return self._store

    async def aclose(self) -> None:
        if self._apps is not None:
            await self._apps.aclose()
        if self._store is not None:
            self._store.close()


# ----- the commands ---------------------------------------------------------


def _asterisk(cfg: Config, ctx: Context) -> tuple[Asterisk, Trunks]:
    trunks = Trunks(ctx.store)
    return Asterisk(cfg.database.path, trunks), trunks


async def cmd_settings(cfg: Config, args: argparse.Namespace, ctx: Context) -> int:
    """Every setting the config page sets, its value and where it comes from. Nothing is changed:
    settings are changed on the config page only."""
    info = ctx.store.setting_info()
    print(f"Configuration file  {cfg.path}")
    for note in cfg.notes:
        print(f"WARNING: {note}")
    print("Origins: database = set on the config page; default = STM's own")
    print()
    print("In config.toml only (STM needs them before its database and pages exist; the installer writes them):")
    for key in BOOTSTRAP:
        print(f"  {key:<38} {setting_text(cfg, key)}")
    for menu in SETTING_MENUS:
        print()
        print(menu)
        for key in PAGE_SETTINGS:
            if setting_menu(key) == menu:
                print(f"  {key:<38} {setting_text(cfg, key):<32} {origin_text(cfg, key, info)}")
    print()
    print("The administrators, CUCM's settings and the time zone: voice-apps (Navigation > Voice Apps Administration).")
    return 0


async def cmd_check(cfg: Config, args: argparse.Namespace, ctx: Context) -> int:
    """Test the host's common login (voice-apps), the database and Asterisk; 1 when voice-apps or Asterisk does not
    answer."""
    print(f"Configuration  {cfg.path}")
    for note in cfg.notes:
        print(f"               WARNING: {note}")
    print(f"Settings       {settings_summary(cfg)}")
    problem = None
    try:
        shared = await ctx.apps.settings()
    except Unavailable:
        problem = f"voice-apps does not answer on {ctx.apps.socket}: nobody can log in (systemctl status voice-apps)"
    if problem:
        print(f"Login          {problem}")
    else:
        zone = shared.timezone or "the server's"
        print(f"Login          voice-apps answers on {ctx.apps.socket}: CUCM publisher "
              f"{shared.publisher or 'not set up yet'}, time zone {zone}")
    # Opened by the settings above, or here.
    print(f"Database       {ctx.store.path}: OK")
    try:
        print(f"Asterisk       {_asterisk(cfg, ctx)[0].version()}: OK (\"voice-stm trunks\" for the trunks)")
    except AsteriskError as exc:
        print(f"Asterisk       {exc} (systemctl status {UNIT})")
        return 1
    return 1 if problem else 0


async def cmd_trunks(cfg: Config, args: argparse.Namespace, ctx: Context) -> int:
    """The trunks, as Asterisk sees them now."""
    asterisk, trunks = _asterisk(cfg, ctx)
    asterisk.refresh()
    attention = 0
    for trunk in trunks.all():
        text, icon = asterisk.status(trunk)
        attention += icon in ("warning", "error")
        print(f"{trunk.name:<32} {trunk.cucm_port:<6} {text}")
    if not trunks.all():
        print("No trunk yet: add one on the config page (Device > Trunk)")
    if asterisk.changed(cfg):
        print("What is saved is not all in service: Apply Config on the config page")
    return 1 if attention else 0


async def cmd_asterisk_config(cfg: Config, args: argparse.Namespace, ctx: Context) -> int:
    """Before Asterisk starts: its folders, and its files if it has none."""
    asterisk, _trunks = _asterisk(cfg, ctx)
    if asterisk.prepare(cfg):
        print(f"wrote Asterisk's files in {asterisk.etc}")
    return 0


# ----- serve ----------------------------------------------------------------


def serve(cfg: Config) -> int:
    import uvicorn  # noqa: PLC0415 - not needed by the other commands

    from voicestm.server import State, create_app  # noqa: PLC0415
    from voicestm.web.views import AdminViews  # noqa: PLC0415

    for note in cfg.notes:
        log.warning("%s", note)
    state = State(cfg, store=Store(cfg.database.path), apps=VoiceApps(APP))
    admin = None
    if cfg.web.admin_base_url:
        admin = AdminViews(state)
        log.info("config page enabled at %s", cfg.web.admin_base_url)
    where = (
        {"uds": cfg.web.listen_socket}
        if cfg.web.listen_socket
        else {"host": cfg.web.listen_host, "port": cfg.web.listen_port}
    )
    uvicorn.Server(
        uvicorn.Config(
            create_app(state, admin=admin),
            **where,
            proxy_headers=False,  # nothing here uses the client's address
            server_header=False,
            timeout_keep_alive=75,
            timeout_graceful_shutdown=25,  # a request in progress finishes within the unit's TimeoutStopSec=30
            access_log=False,  # Apache logs requests; STM logs refusals and errors
            log_config=None,
        )
    ).run()
    return 0


# ----- argument parsing -----------------------------------------------------

COMMAND = "voice-stm"


class _HelpFormatter(argparse.HelpFormatter):
    """argparse's own, except that wrapping a help text never cuts "voice-stm" (the command,
    its user, its paths) at its hyphen: it is wrapped as one word, with a non-breaking hyphen."""

    HELD = COMMAND.replace("-", "‑")

    def _split_lines(self, text: str, width: int) -> list[str]:
        lines = super()._split_lines(text.replace(COMMAND, self.HELD), width)
        return [line.replace(self.HELD, COMMAND) for line in lines]

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        return super()._fill_text(text.replace(COMMAND, self.HELD), width, indent).replace(self.HELD, COMMAND)


class _Parser(argparse.ArgumentParser):
    """An ArgumentParser with _HelpFormatter; add_subparsers makes the subcommands' parsers
    of this class too."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("formatter_class", _HelpFormatter)
        super().__init__(*args, **kwargs)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="voice-stm", description="STM (SIP Trunk Manager)")
    parser.add_argument("-c", "--config", help="the bootstrap file (default: $VOICE_STM_CONFIG or /etc/voice-stm/config.toml)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show progress messages")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "settings", help="every setting the config page sets: its value and where it comes from"
    ).set_defaults(func=cmd_settings)
    sub.add_parser("check", help="test the host's common login, the database and Asterisk").set_defaults(func=cmd_check)
    sub.add_parser("trunks", help="each trunk's status: exit status 1 if one needs attention").set_defaults(func=cmd_trunks)
    sub.add_parser("asterisk-config", help="write Asterisk's first files (its unit runs it)").set_defaults(
        func=cmd_asterisk_config)
    sub.add_parser("serve", help="run the service").set_defaults(func=None)
    return parser


async def _run(cfg: Config, args: argparse.Namespace) -> int:
    ctx = Context(cfg)
    try:
        return await args.func(cfg, args, ctx)
    finally:
        await ctx.aclose()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose or args.command == "serve" else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s" if args.command == "serve" else "%(levelname)s %(message)s",
    )
    # httpx logs every request URL at INFO; keep that out of normal output.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        cfg = effective_config(args.config)
        if args.command == "serve":
            return serve(cfg)
        return asyncio.run(_run(cfg, args))
    except (ConfigError, StoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except sqlite3.Error as exc:
        print(f"error: database {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
