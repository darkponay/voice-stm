"""The settings page (System menu): every setting of config.PAGE_SETTINGS, set from the page.

    GET  /ui/settings/sip, POST .../save       “SIP Settings”; “Apply Config” there is web/trunks.py's

CUCM's settings, the administrators and the time zone are the same for every application of the host: they are set on
Cisco Apps Administration, not here.

Each field shows its value and where it comes from: “database” (set on this page, kept in the
database) or “default” (these settings are never read from config.toml). “Save” writes only the
settings changed on the page (“Revert to the Default Value” unsets one), after checking
them as Cisco STM checks its configuration at start. A page saved over settings another admin
changed since it was shown is refused (409) with the current values. They go in service with “Apply Config”.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response

from ciscostm import config as config_mod
from ciscostm.config import Config, ConfigError
from ciscostm.store import StoreError
from ciscostm.web import fields
from ciscostm.web.fields import FIELDS
from ciscostm.web.status import UPDATE, succeeded

if TYPE_CHECKING:
    from ciscoapps_client import Session

    from ciscostm.server import State

log = logging.getLogger(__name__)

SETTINGS_BODY = 32 * 1024


@dataclass(frozen=True)
class Page:
    name: str
    path: str
    title: str
    legend: str
    keys: tuple[str, ...]


PAGES = {p.name: p for p in (
    Page("sip", "/settings/sip", "SIP Settings", "SIP Settings",
         ("sip.gateway_ip", "sip.cucm_nodes", "sip.cucm_transport", "sip.cucm_format", "sip.cucm_port_first",
          "sip.cucm_port_count", "sip.external_address", "sip.local_networks", "sip.provider_port",
          "sip.provider_tls_port", "sip.rtp_first", "sip.rtp_last", "sip.emergency_numbers")),
)}
assert sorted(k for p in PAGES.values() for k in p.keys) == sorted(config_mod.PAGE_SETTINGS), "one page per setting"

# What the pages say.
NOTHING_CHANGED = "Nothing changed."  # after CUCM's "Update successful" (web/status.py)
NOT_SAVED = "Nothing was saved."
CHANGED_MEANWHILE = ("These settings were changed meanwhile by {by}: nothing was saved. The page shows their "
                     "current values: make your changes again, then “Save”.")
SAVED = "Settings saved ({count}): they go in service with “Apply Config”."


@dataclass
class Saved:
    """The settings as saved now: what “Apply Config” puts in service."""

    cfg: Config  # the bootstrap file, with the database's settings
    settings: dict[str, Any]  # store.settings()
    info: dict[str, tuple[str, str | None]]  # store.setting_info()
    default_cfg: Config | None  # without the database's settings: the defaults (“Revert to the Default Value”)
    problem: str | None = None  # why the saved settings could not be read (the running ones are shown)


def load_saved(state: State) -> Saved:
    """The saved settings (in a worker thread: it reads the database and the file)."""
    store = state.store
    problem = None
    try:
        settings = store.settings()
    except StoreError as exc:
        settings, problem = {}, "The database's settings are not readable ({reason}).".format(reason=exc)
    info = store.setting_info()
    try:
        cfg = fields.whole(state.cfg.path, settings)
    except ConfigError as exc:
        cfg = state.cfg
        key, text = fields.whole_problem(exc)
        if key is not None:  # a rule the pages word themselves (fields.WHOLE_PROBLEMS)
            problem = ("The saved settings do not give a valid configuration: {problem} The page shows the ones in "
                       "service.").format(problem=text)
        else:
            problem = ("The saved settings do not give a valid configuration ({reason}): the page shows the ones in "
                       "service.").format(reason=exc)
    try:
        default_cfg = config_mod.load(state.cfg.path)
    except ConfigError:
        default_cfg = None
    return Saved(cfg, settings, info, default_cfg, problem)


def _log_value(key: str, value: Any) -> str:
    if value is None:
        return f"{key} back to its default"
    return f"{key} = {value!r}"


def _changed_by(page: Page, saved: Saved) -> str:
    """Who last set one of the page's settings: who changed them meanwhile."""
    changed = [saved.info[k] for k in page.keys if k in saved.info]
    by = max(changed)[1] if changed else None  # (set_at, set_by): the latest
    return by or "another admin"


class SettingsPages:
    """The System menu's settings (a mixin of AdminViews)."""

    def _page_of(self, request: Request) -> Page:
        return PAGES[request.url.path.split("/")[3]]

    def _digest(self, page: Page, saved: Saved) -> str:
        return fields.digest(saved.settings, page.keys)

    def _rows(self, page: Page, saved: Saved, values: dict[str, Any] | None, reverts: set[str]) -> list[dict]:
        rows = []
        for key in page.keys:
            spec = FIELDS[key]
            value = fields.shown(saved.cfg, key) if values is None or key not in values else values[key]
            default_cfg = saved.default_cfg
            rows.append({
                "field": fields.filled(spec),
                "text": fields.as_text(spec, value),
                "origin": saved.cfg.origins.get(key, "default"),
                "info": saved.info.get(key),
                "default_text": fields.as_text(spec, fields.shown(default_cfg, key)) if default_cfg is not None
                else None,
                "revert": key in reverts,
            })
        return rows

    def _settings_page(
        self, session: Session, page: Page, saved: Saved, status: int = 200, *, values: dict[str, Any] | None = None,
        errors: dict[str, str] | None = None, error: str | None = None,
        reverts: set[str] | None = None, digest: str | None = None,
    ) -> Response:
        if saved.problem:
            session.flash.append(("warning", saved.problem))
        return self._render(
            "settings.html",
            session,
            status,
            title=page.title,
            page=page,
            pages=PAGES,
            rows=self._rows(page, saved, values, reverts or set()),
            errors=errors or {},
            error=error,
            digest=digest or self._digest(page, saved),
        )

    async def settings_view(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        page = self._page_of(request)
        saved = await asyncio.to_thread(load_saved, self.state)
        session.flash.extend(self._trunk_warnings())
        return self._settings_page(session, page, saved)

    async def settings_save(self, request: Request) -> Response:
        """“Save” of a settings page."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        page = self._page_of(request)
        form, refused = await self._form(request, session, max_files=0, max_fields=60, back=page.path)
        if refused is not None:
            return refused
        saved = await asyncio.to_thread(load_saved, self.state)
        reverts = {k for k in form.getlist("revert") if k in page.keys and saved.cfg.origins.get(k) == "database"}
        if str(form.get("digest") or "") != self._digest(page, saved):
            log.warning("%s saved “%s” over settings changed meanwhile: refused", session.userid, page.title)
            return self._settings_page(session, page, saved, 409, error=CHANGED_MEANWHILE.format(
                by=_changed_by(page, saved)))

        # What was typed, as it would be stored; the fields the form does not have keep their value.
        values: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for key in page.keys:
            spec = FIELDS[key]
            raw = form.get(spec.name)
            if raw is None or key in reverts:
                values[key] = fields.shown(saved.cfg, key)
                continue
            try:
                values[key] = fields.parse(spec, str(raw))
            except fields.FieldProblem as problem:
                errors[key] = problem.message
                values[key] = fields.parse_lenient(spec, str(raw))

        def again(status: int, **context) -> Response:
            context.setdefault("values", values)
            context.setdefault("errors", errors)
            context.setdefault("reverts", reverts)
            return self._settings_page(session, page, saved, status, digest=str(form.get("digest") or ""), **context)

        changes = {k: v for k, v in values.items() if k not in reverts and k not in errors
                   and v != fields.shown(saved.cfg, k)}
        changes.update({k: None for k in reverts})
        errors.update(fields.problems({k: v for k, v in changes.items() if v is not None}, self.state.cfg.path))
        if errors:
            return again(400, error=fields.refused(len(errors)) + " " + NOT_SAVED)
        if not changes:
            succeeded(session.flash, UPDATE, NOTHING_CHANGED, kind="info")
            return self._redirect(page.path)
        merged = {k: v for k, v in {**saved.settings, **changes}.items() if v is not None}
        try:
            fields.whole(self.state.cfg.path, merged)
        except ConfigError as exc:
            key, text = fields.whole_problem(exc)
            return again(400, errors={key: text} if key in page.keys else {}, error=text + " " + NOT_SAVED)
        written = await asyncio.to_thread(self._write_settings, page, str(form.get("digest") or ""), changes,
                                          session.userid)
        if written is None:
            return again(500, error="The settings could not be saved (database)." + " " + NOT_SAVED)
        if not written:
            fresh = await asyncio.to_thread(load_saved, self.state)
            return self._settings_page(session, page, fresh, 409,
                                       error=CHANGED_MEANWHILE.format(by=_changed_by(page, fresh)))
        log.info("%s saved “%s”: %s", session.userid, page.title,
                 "; ".join(_log_value(k, v) for k, v in changes.items()))
        succeeded(session.flash, UPDATE, SAVED.format(count=len(changes)))
        return self._redirect(page.path)

    def _write_settings(self, page: Page, shown_digest: str, changes: dict[str, Any], by: str) -> bool | None:
        """Write, unless the page's settings changed since the check (False), in one worker
        thread right after reading them again. None: the database refused."""
        store = self.state.store
        try:
            if fields.digest(store.settings(), page.keys) != shown_digest:
                return False
            store.set_settings(changes, by)
        except (StoreError, sqlite3.Error) as exc:
            log.error("%s: saving “%s” failed: %s", by, page.title, exc)
            return None
        return True
