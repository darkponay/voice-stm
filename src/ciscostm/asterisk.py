"""Asterisk, the SIP engine Cisco STM runs: its files, its commands and what it says of the trunks.

It is Cisco STM's own build (deploy/build-asterisk.sh), run by the unit cisco-stm-asterisk as the cisco-stm user,
from files Cisco STM writes in its own folder. "Apply Config" writes them and loads them; if Asterisk does not take
them, the previous ones come back. Cisco STM needs no right on the unit: to start Asterisk again, it asks Asterisk to
stop, and systemd starts it (Restart=always).
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ciscostm import generator
from ciscostm.config import Config
from ciscostm.trunks import Trunk, Trunks

log = logging.getLogger(__name__)

PREFIX = Path("/opt/cisco-stm/asterisk")
RUN = Path("/run/cisco-stm-asterisk")
UNIT = "cisco-stm-asterisk"
RELOAD = ("module reload res_pjsip.so", "module reload res_pjsip_endpoint_identifier_ip.so",
          "module reload res_pjsip_outbound_registration.so", "dialplan reload")
START_SECONDS = 40.0  # Asterisk started again: systemd's pause, then its modules
LOAD_SECONDS = 8.0
REGISTERED, REJECTED = "Registered", "Rejected"


class AsteriskError(Exception):
    """Asterisk does not answer, or refused a configuration. The message is for the page."""


class Cli:
    """Asterisk's command line, through its control socket."""

    def __init__(self, etc: Path, prefix: Path = PREFIX) -> None:
        self.command = [str(prefix / "sbin" / "asterisk"), "-C", str(etc / "asterisk.conf"), "-rx"]
        self.env = {**os.environ, "LD_LIBRARY_PATH": str(prefix / "lib")}

    def run(self, command: str) -> str:
        try:
            done = subprocess.run([*self.command, command], capture_output=True, text=True, errors="replace", timeout=15,
                                  stdin=subprocess.DEVNULL, env=self.env)
        except FileNotFoundError:
            raise AsteriskError("Asterisk is not installed") from None
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AsteriskError(f"Asterisk does not answer ({type(exc).__name__})") from None
        if done.returncode:
            raise AsteriskError("Asterisk is not running")
        if "No such command" in done.stdout:  # it answers before its commands are there, and says all is well
            raise AsteriskError("Asterisk is starting")
        return done.stdout


@dataclass(frozen=True)
class Live:
    """What Asterisk said when it was last asked."""

    at: float = 0.0
    problem: str = ""  # why it could not be asked
    registrations: Mapping[int, str] = field(default_factory=dict)
    contacts: Mapping[str, str] = field(default_factory=dict)
    calls: Mapping[int, int] = field(default_factory=dict)


def parse_registrations(text: str) -> dict[int, str]:
    out = {}
    for line in text.splitlines():
        found = re.match(r"\s*trunk-(\d+)-reg/", line)
        if found:
            state = re.search(r"\s(Registered|Unregistered|Rejected|Stopped)\b", line)
            out[int(found[1])] = state[1] if state else "Unknown"
    return out


def parse_contacts(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        found = re.match(r"\s*Contact:\s+([\w-]+)/", line)
        if found:
            state = re.search(r"\s(Avail|Unavail|NonQual|Unknown|Created|Removed)\b", line)
            out[found[1]] = state[1] if state else "Unknown"
    return out


def parse_groups(text: str) -> dict[int, int]:
    out: dict[int, int] = {}
    for line in text.splitlines():
        found = re.search(r"\s+trunk(\d+)\s+stm\s*$", line)
        if found:
            out[int(found[1])] = out.get(int(found[1]), 0) + 1
    return out


class Asterisk:
    def __init__(self, database: Path, trunks: Trunks, cli: Cli | None = None, *, prefix: Path = PREFIX, run: Path = RUN,
                 start_seconds: float = START_SECONDS, load_seconds: float = LOAD_SECONDS) -> None:
        self.state = Path(database).parent / "asterisk"  # its database, spool...
        self.etc = self.state / "etc"
        self.trunks = trunks
        self.prefix, self.run = prefix, run
        self.cli = cli or Cli(self.etc, prefix)
        self.start_seconds, self.load_seconds = start_seconds, load_seconds
        self.live = Live()
        self._lock = threading.Lock()

    @property
    def busy(self) -> bool:
        """Is a configuration being applied?"""
        return self._lock.locked()

    # ----- the files -------------------------------------------------------------------

    def active(self) -> generator.Active:
        return [(t.id, t, self.trunks.password(t.id)) for t in self.trunks.all() if t.enabled]

    def wanted(self, cfg: Config) -> dict[str, str]:
        """The files the settings and the trunks saved give."""
        return generator.render(cfg.sip, self.active(), prefix=self.prefix.as_posix(), state=self.state.as_posix(),
                                run=self.run.as_posix(), etc=self.etc.as_posix())

    def _written(self, name: str) -> str | None:
        try:
            return (self.etc / name).read_text("utf-8")
        except FileNotFoundError:
            return None

    def changed(self, cfg: Config) -> set[str]:
        """The files that "Apply Config" would change; empty: what is saved is in service."""
        return {name for name, text in self.wanted(cfg).items() if self._written(name) != text}

    def prepare(self, cfg: Config) -> bool:
        """Before Asterisk starts (the unit's ExecStartPre): its folders, and its files if it has none yet. The ones
        already there are the last ones it accepted, and stay. True if it wrote them."""
        for folder in (self.state, self.etc, *(self.state / n for n in ("cache", "agi", "spool", "log"))):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._written("asterisk.conf") is not None:
            return False
        self._write(self.wanted(cfg))
        return True

    def _write(self, files: Mapping[str, str | None]) -> None:
        self.etc.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name, text in files.items():
            target, new = self.etc / name, self.etc / f".{name}.new"
            if text is None:
                target.unlink(missing_ok=True)
                continue
            new.unlink(missing_ok=True)
            with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8",
                           newline="\n") as fh:  # it holds the trunks' passwords
                fh.write(text)
            os.replace(new, target)

    # ----- Apply Config ----------------------------------------------------------------

    def apply(self, cfg: Config) -> bool:
        """Write what is saved and load it. True if Asterisk was started again for it. AsteriskError: the previous
        files are back."""
        if not self._lock.acquire(blocking=False):
            raise AsteriskError("Another administrator is applying the configuration: try again in a moment")
        try:
            wanted = self.wanted(cfg)
            previous = {name: self._written(name) for name in wanted}
            changed = {name for name in wanted if wanted[name] != previous[name]}
            restart = bool(changed & set(generator.AT_START))
            expected = generator.expected_endpoints(cfg.sip, self.active())
            self.cli.run("core show uptime")  # not running: nothing is written, and the message says so
            try:
                self._write({n: wanted[n] for n in changed})
                self._load(restart)
                missing = self._missing(expected)
                if missing:
                    raise AsteriskError(f"Asterisk did not load {', '.join(sorted(missing))}")
            except (AsteriskError, OSError) as exc:
                self._write({n: previous[n] for n in changed})
                try:
                    self._load(restart)
                except AsteriskError:
                    raise AsteriskError(f"{exc}. The previous configuration is back, but Asterisk does not answer: see "
                                        f"journalctl -u {UNIT}") from None
                raise AsteriskError(f"{exc}. The previous configuration is back in service") from None
            return restart
        finally:
            self._lock.release()

    def _load(self, restart: bool) -> None:
        if not restart:
            for command in RELOAD:
                self.cli.run(command)
            return
        before = self._pid()
        try:
            self.cli.run("core stop now")
        except AsteriskError:
            pass  # it closes the connection as it stops, or was already stopping
        deadline = time.monotonic() + self.start_seconds
        time.sleep(min(1.0, self.start_seconds))
        while True:
            try:
                # The one that stops still answers for a moment: wait for another process.
                if self._pid() not in (None, before) and "fully booted" in self.cli.run("core waitfullybooted"):
                    return
            except AsteriskError:
                pass
            if time.monotonic() >= deadline:
                raise AsteriskError("Asterisk did not start again")
            time.sleep(0.5)

    def _pid(self) -> str | None:
        """Asterisk's process, from the file it writes when it starts."""
        try:
            return (self.run / "asterisk.pid").read_text("ascii").strip() or None
        except (OSError, UnicodeDecodeError):
            return None

    def _missing(self, expected: set[str]) -> set[str]:
        deadline = time.monotonic() + self.load_seconds
        while True:
            loaded = set(re.findall(r"Endpoint:\s+([\w-]+)", self.cli.run("pjsip show endpoints")))
            if expected <= loaded or time.monotonic() >= deadline:
                return expected - loaded
            time.sleep(0.5)

    # ----- what it says ----------------------------------------------------------------

    def refresh(self) -> Live:
        try:
            self.live = Live(time.time(), "", parse_registrations(self.cli.run("pjsip show registrations")),
                             parse_contacts(self.cli.run("pjsip show contacts")),
                             parse_groups(self.cli.run("group show channels")))
        except AsteriskError as exc:
            self.live = Live(time.time(), str(exc))
        return self.live

    def settle(self, seconds: float) -> Live:
        """After “Apply Config”: read the status once the providers have answered, or after `seconds`."""
        deadline = time.monotonic() + seconds
        waiting = {t.id for t in self.trunks.all() if t.enabled and t.registers}
        while True:
            live = self.refresh()
            if live.problem or time.monotonic() >= deadline or all(
                    live.registrations.get(id) in (REGISTERED, REJECTED) for id in waiting):
                return live
            time.sleep(0.5)

    def version(self) -> str:
        return self.cli.run("core show version").split(" built by", 1)[0].strip()

    def in_service(self, trunk: Trunk) -> bool:
        """Is this trunk in the files Asterisk has?"""
        return f"[trunk-{trunk.id}]\n" in (self._written("trunks.conf") or "")

    def status(self, trunk: Trunk) -> tuple[str, str]:
        """(what the pages say of a trunk, the icon: "ok", "warning", "error" or "")."""
        live = self.live
        if not self.in_service(trunk):
            return ("Disabled", "") if not trunk.enabled else ("Not applied yet", "warning")
        if live.problem:
            return f"{live.problem}", "error"
        if not live.at:
            return "Not read yet", ""
        provider = live.contacts.get(f"trunk-{trunk.id}")
        if trunk.registers:
            state = live.registrations.get(trunk.id, "Unknown")
            if state != REGISTERED:
                return ("Refused by the provider: check the user name and the password", "error") if state == REJECTED else (
                    "Not registered: the provider does not answer", "error")
        elif provider == "Unavail":
            return "The provider does not answer", "error"
        nodes = [state for name, state in live.contacts.items() if name.startswith(f"cucm-{trunk.id}-n")]
        if nodes and "Avail" not in nodes:
            return "CUCM does not answer on this trunk's port", "warning"
        if not nodes:
            return "No CUCM node is set", "warning"
        return ("Registered" if trunk.registers else "In service"), "ok"
