"""The running service: the trunks' status, and the pages over HTTP.

Background jobs:
- asterisk: what Asterisk says of the trunks (asterisk.py), every 15 seconds, whether cisco-apps answers or not. When
            it keeps failing, it is logged when it starts failing, when the failure changes, and then once an hour
            (LOG_REPEAT_SECONDS), never at every try
- settings: what cisco-apps shares with the applications of this host. The last ones are kept in the database, for a
            start without cisco-apps. (The pages' time zone comes with each session.)

Everything the pages set is read again from the database each time it is used (State.current): nothing needs a restart.
The calls go through Asterisk, a service of its own: they need neither this one nor cisco-apps.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from typing import TYPE_CHECKING

from ciscoapps_client import CiscoApps, Settings
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ciscostm.asterisk import Asterisk
from ciscostm.config import PAGE_SECTIONS, Config, ConfigError
from ciscostm.config import parse as parse_settings
from ciscostm.store import Store, StoreError
from ciscostm.trunks import Trunks

if TYPE_CHECKING:
    from ciscostm.web.views import AdminViews

log = logging.getLogger(__name__)

APP = "cisco-stm"  # its name for cisco-apps: its product file, system user and service
ASTERISK_SECONDS = 15  # between two readings of the trunks' status
LOG_REPEAT_SECONDS = 3600  # a job failing the same way all along: logged again this often


def kept_settings(store: Store) -> Settings:
    """What cisco-apps last gave; before its first answer, or not readable any more: nothing."""
    text = store.shared_settings()
    try:
        return Settings.load(text) if text else Settings()
    except (ValueError, TypeError, AttributeError) as exc:
        log.warning("cisco-apps' settings kept in the database are not readable (%s): asked again", exc)
        return Settings()


class State:
    def __init__(self, cfg: Config, *, store: Store, apps: CiscoApps, asterisk: Asterisk | None = None) -> None:
        self.cfg = cfg  # the bootstrap file's settings; the pages' ones as they were at the start: see current()
        self.store = store
        self.apps = apps
        self.shared = kept_settings(store)
        self.asterisk = asterisk or Asterisk(store.path, Trunks(store))
        self.jobs: dict[str, dict[str, object]] = {}

    # ----- what is in force ---------------------------------------------------

    def current(self) -> Config:
        """The configuration in force: the settings of the pages as saved now."""
        try:
            fresh = parse_settings({}, self.cfg.path, self.store.settings())
        except (ConfigError, StoreError) as exc:  # never saved by the pages: the database was changed by hand
            log.error("the SIP settings saved are not usable (%s): those of the start are kept", exc)
            return self.cfg
        return replace(self.cfg, **{name: getattr(fresh, name) for name in PAGE_SECTIONS})

    async def take_settings(self, settings: Settings) -> None:
        """cisco-apps' settings, at the start and each time they change."""
        self.shared = settings
        await asyncio.to_thread(self.store.keep_shared_settings, settings.dump())
        log.info("cisco-apps' settings: time zone %s", settings.timezone or "the server's")

    # ----- the trunks -----------------------------------------------------

    async def read_asterisk(self) -> None:
        """What Asterisk says of the trunks; its silence is said once, then when it answers again."""
        if self.asterisk.busy:
            return
        before = self.asterisk.live
        live = await asyncio.to_thread(self.asterisk.refresh)
        if live.problem and live.problem != before.problem:
            log.error("trunks: %s", live.problem)
        elif before.problem and not live.problem:
            log.info("trunks: Asterisk answers again")

    # ----- background jobs ----------------------------------------------

    async def run(self) -> None:
        """Run the jobs until cancelled."""
        async with asyncio.TaskGroup() as group:
            group.create_task(self._watch_asterisk())
            group.create_task(self.apps.watch(self.take_settings, self.shared if self.shared.ready else None))

    async def _watch_asterisk(self) -> None:
        """read_asterisk every ASTERISK_SECONDS; one that fails keeps what was last read, and is tried again."""
        failing: tuple[tuple[str, object], float] | None = None  # what it fails with, and when that was last logged
        while True:
            started = time.monotonic()
            try:
                await self.read_asterisk()
            except Exception as exc:
                failures = int(self.jobs.get("asterisk", {}).get("failures", 0)) + 1
                # The same failure is told by its class, not its text: texts carry numbers that change at every try.
                key = type(exc).__name__
                now = time.monotonic()
                if failing is None or failing[0] != key:
                    log.warning("asterisk refresh failed: %s", exc)
                    failing = (key, now)
                elif now - failing[1] >= LOG_REPEAT_SECONDS:
                    log.warning("asterisk refresh still failing (%d times): %s", failures, exc)
                    failing = (key, now)
                self.jobs["asterisk"] = {
                    **self.jobs.get("asterisk", {}), "error": str(exc), "failed_at": time.time(), "failures": failures}
            else:
                failing = None
                self.jobs["asterisk"] = {"ok_at": time.time(), "seconds": round(time.monotonic() - started, 2)}
            await asyncio.sleep(ASTERISK_SECONDS)

    async def aclose(self) -> None:
        await self.apps.aclose()
        await asyncio.to_thread(self.store.close)

    def health(self) -> dict[str, object]:
        """Ready: the pages can be opened, and Asterisk answers. The calls go on without cisco-apps."""
        now = time.time()
        answering = self.apps.answering
        return {
            "ready": answering is True and not self.asterisk.live.problem,
            "login (cisco-apps)": "not asked yet" if answering is None else "answers" if answering else "does not answer",
            "asterisk": self.asterisk.live.problem or ("running" if self.asterisk.live.at else "not read yet"),
            "jobs (seconds ago)": {
                name: {k: (round(now - v) if k.endswith("_at") else v) for k, v in info.items()}
                for name, info in self.jobs.items()
            },
        }


def create_app(state: State, *, run_jobs: bool = True, admin: AdminViews | None = None) -> Starlette:
    """/health and, when `admin` is given, the config page (/ui/)."""
    admin_routes = admin.routes() if admin is not None else []

    async def health(request: Request) -> JSONResponse:
        info = state.health()
        return JSONResponse(info, status_code=200 if info["ready"] else 503)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        task = asyncio.create_task(state.run()) if run_jobs else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await state.aclose()

    # Starlette's own answers (404, 405, 500...) are the pages' too, with their security headers.
    errors = {HTTPException: admin.http_error, Exception: admin.server_error} if admin is not None else None
    app = Starlette(routes=[*admin_routes, Route("/health", health)], lifespan=lifespan, exception_handlers=errors)
    # No "add/remove the trailing slash" redirects: behind Apache they would point
    # browsers to the backend's own address (http://cisco-stm/..., Apache's name for it).
    app.router.redirect_slashes = False
    return app
