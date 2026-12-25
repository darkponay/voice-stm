"""The config page (HTTPS, behind Apache), for the host's administrators only.

    GET  /ui/, /ui, /ui/login     Cisco STM's own address (web.admin_base_url): to About, through the host's login page
    POST /ui/logout               out of every application of the host
    GET  /ui/settings/sip, POST .../save       “SIP Settings” (web/settings.py)
    GET  /ui/trunks, ...          Device > Trunk; POST /ui/trunks/apply (web/trunks.py)
    GET  /ui/about                “About” (Help menu, header): the page after login, as CUCM's home
    GET  /ui/help/, /ui/help/<topic>   the online help: Contents, and one topic (“This Page”)
                                  (web/onlinehelp.py)
    GET  /ui/go?to=...            the "Related Links" menus (fixed targets)
    GET  /ui/session              the inactivity box: seconds left before the session ends (not a use of it)
    POST /ui/session/keepalive    the box's “Continue”: the session counts as used now
    GET  /ui/static/cisco-stm.css
    GET  /ui/static/idle.js       the inactivity box's script (every page with a session)

The login is the host's, one for all its applications: cisco-apps' service checks the passwords with CUCM, knows who is
an administrator and keeps the sessions; Cisco STM asks it at every request, through ciscoapps_client. What is the same in
every application is there too (ciscoapps_client.web, CommonPages): the header and its "Navigation" menu, the checks of
each page (_guard), Logout, the inactivity box, the security headers.

CUCM's images, <web.admin_base_url>/static/cucm/<file>, are not served here: Apache serves them from
cisco-apps' folder (deploy/apache/cisco-stm-ssl.conf; web/theme.py lists the ones the pages use).

The pages copy the look and the navigation of CUCM's administration pages
(header, menu bar, title bar, toolbar, Status box, Find and List, configuration
fieldsets): the menus open with CSS only. One script, allowed by its exact address: static/idle.js,
CUCM's inactivity box (“Your Session is about to expire.”); every page works without it.

Apache maps web.admin_base_url (e.g. https://host/stm/) to /ui/ and adds
"X-Cisco-Stm-Https: 1"; requests without it are refused, so these pages are
never served over plain HTTP.

Every administrator manages every trunk, and sets every setting. Every form posts the session's token for Cisco STM,
and the browser's Origin must be this site (Sec-Fetch-Site, when sent, must say same-origin). The passwords Cisco STM
uses (the trunks') are kept in the database, and never shown back on a page (not even in a form refused for another
field), logged or put in a URL.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable
from datetime import UTC, datetime
from importlib import resources
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import jinja2
from ciscoapps_client.web import CommonPages, common_templates
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from ciscostm.net import parse_ip
from ciscostm.plural import plural
from ciscostm.trunks import Trunks
from ciscostm.web import fields as setting_fields
from ciscostm.web.entry import ENTRY_BODY
from ciscostm.web.onlinehelp import HELP_PATH, HelpPages, long_date, topic_for
from ciscostm.web.settings import PAGES as SETTINGS_PAGES
from ciscostm.web.settings import SETTINGS_BODY, SettingsPages
from ciscostm.web.trunks import PATH as TRUNKS_PATH
from ciscostm.web.trunks import TrunkPages

if TYPE_CHECKING:
    from ciscoapps_client import Session

    from ciscostm.server import State

log = logging.getLogger(__name__)

NAME = "Cisco SIP Trunk Manager"
HTTPS_HEADER = "x-cisco-stm-https"
# The largest form a page posts: an entry's page (each route's max_body_size is
# its own limit).
MAX_UPLOAD = max(SETTINGS_BODY, ENTRY_BODY)

APPLY_WAIT_SECONDS = 20  # a page waits this long for Asterisk (Apache's proxy gives up at 30)

# Said by many forms.
# After an action, the Status box opens with CUCM's own line, "Add successful", "Update successful"
# (web/status.py): these texts are the lines that follow it.
NOTHING_CHANGED = "Nothing changed."  # after "Update successful", as CUCM's Save says it anyway
NOTHING_SAVED = "Nothing was saved."
# The pages whose form carries a single-use token (_form): only they use one up when shown.
FORM_TEMPLATES = frozenset({"settings.html", "entry.html", "confirm.html", "trunks.html"})
# The lists, by the name the "Related Links" menus give them (go()).
LISTS = {"trunks": TRUNKS_PATH}
FORM_USED = ("This form was already sent, or its page is too old: nothing was done again. Check the page as it is "
             "now, then try again if needed.")
ANOTHER_ADMIN = "another admin"  # who saved something meanwhile, when the store does not say


class AdminViews(CommonPages, SettingsPages, HelpPages, TrunkPages):
    def __init__(self, state: State) -> None:
        self.state = state
        self.set_up_common(state.apps, state.cfg.web.admin_base_url, name=NAME)
        self.trunks = Trunks(state.store)
        self._tasks: set[asyncio.Task] = set()  # operations that outlived their page (see _bounded)
        self._env = jinja2.Environment(
            loader=jinja2.ChoiceLoader([jinja2.PackageLoader("ciscostm.web", "templates"), common_templates()]),
            autoescape=True,
            undefined=jinja2.StrictUndefined,
        )
        self._env.filters["when"] = self._when
        self._env.filters["long_when"] = self._long_when
        self._env.globals["plural"] = plural  # {{ n }} {{ plural("entry", "entries", n) }}
        # A setting's value as its form field shows it (the settings pages).
        self._env.globals["as_text"] = lambda key, value: setting_fields.as_text(setting_fields.FIELDS[key], value)
        self._css = resources.files("ciscostm.web").joinpath("static/cisco-stm.css").read_bytes()
        # In the stylesheet's URL: browsers keep it an hour, a new version must not wait for that.
        self._css_url = f"{self.base}/static/cisco-stm.css?v={hashlib.sha256(self._css).hexdigest()[:12]}"

    def routes(self) -> list[Route]:
        return [
            *self.common_routes(),
            *(route for page in SETTINGS_PAGES.values() for route in (
                Route(f"/ui{page.path}", self.settings_view),
                Route(f"/ui{page.path}/save", self.settings_save, methods=["POST"], max_body_size=SETTINGS_BODY),
            )),
            Route("/ui/go", self.go),
            Route("/ui/about", self.about),
            Route(f"/ui{HELP_PATH}", self.redirect_help),
            Route(f"/ui{HELP_PATH}/", self.help_contents),
            Route(f"/ui{HELP_PATH}/{{topic}}", self.help_topic),
            Route("/ui/static/cisco-stm.css", self.css),
            *self.trunk_routes(),
        ]

    # ----- request checks -----------------------------------------------

    def _https(self, request: Request) -> bool:
        """True if Apache's HTTPS site sent the request. Only Apache (and the
        cisco-stm group) can reach the Unix socket; over TCP, only trusted proxies."""
        if request.headers.get(HTTPS_HEADER) != "1":
            return False
        if self.state.cfg.web.listen_socket:
            return True
        peer = parse_ip(request.client.host) if request.client else None
        return peer is not None and peer in self.state.cfg.web.trusted_proxies

    @property
    def _tz(self) -> ZoneInfo | None:
        """The pages' time zone, cisco-apps' (None: the server's)."""
        zone = self.state.shared.timezone
        return ZoneInfo(zone) if zone else None

    def _when(self, iso: str | None) -> str:
        """A stored time (ISO, UTC) as users read it: "2026-11-19 17:30 CET" in the pages' time zone."""
        local = self._local(iso)
        if local is None:
            return str(iso or "")
        return f"{local[0]:%Y-%m-%d %H:%M} {local[1]}"

    def _long_when(self, iso: str | None) -> str:
        """A stored time as CUCM's home page writes “last logged in … on”: "Tuesday, November
        24, 2026 2:10 AM CET" (long_date), in the pages' time zone."""
        local = self._local(iso)
        if local is None:
            return str(iso or "")
        return long_date(*local)

    def _local(self, iso: str | None) -> tuple[datetime, str] | None:
        """A stored time (ISO, UTC) in the pages' time zone, with the zone's short name (else its offset)."""
        if not iso:
            return None
        try:
            moment = datetime.fromisoformat(str(iso))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        try:
            local = moment.astimezone(self._tz)
        except (OverflowError, ValueError, OSError):  # e.g. a certificate "valid until 9999-12-31", east of UTC
            return None
        zone = local.strftime("%Z")
        if not zone or " " in zone or len(zone) > 6:  # e.g. Windows' "Paris, Madrid": the offset instead
            offset = local.strftime("%z")
            zone = f"UTC{offset[:3]}:{offset[3:]}"
        return local, zone

    def _render(self, template: str, session: Session, status: int = 200, **context) -> Response:
        flash, session.flash = session.flash, []
        # “Help > This Page”: the page's help topic (web/onlinehelp.py), unless it gives its own.
        context.setdefault("help_topic", topic_for(template, context))
        html = self._env.get_template(template).render(
            **self.common_context(session),
            css=self._css_url,
            flash=flash,
            # Only a page with a single-use form uses up one of the session's.
            form_token=session.new_form() if template in FORM_TEMPLATES else "",
            **context,
        )
        return HTMLResponse(html, status_code=status, headers=self._headers)

    # ----- pages ----------------------------------------------------------

    async def css(self, request: Request) -> Response:
        return Response(self._css, media_type="text/css", headers={"Cache-Control": "max-age=3600"})

    async def go(self, request: Request) -> Response:
        """The "Go" button of the "Related Links" menus. Only fixed targets: never a URL taken from the request.
        ("Navigation" is cisco-apps'.)"""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        target = request.query_params.get("to")
        settings = {f"settings_{name}": page.path for name, page in SETTINGS_PAGES.items()}
        return self._redirect({**settings, **LISTS}.get(target, "/about"))  # anything else: the home page

    # ----- actions ------------------------------------------------------

    async def _form(
        self, request: Request, session: Session, *, max_files: int, max_fields: int, back: str,
        max_part_size: int = 4096, keep_token: bool = False,
    ):
        """Size, CSRF and single-use token of a form post. Returns (form, None), or
        (None, the response to send): an already used form goes back to `back`.
        keep_token: the token is checked but not used up; the caller uses it right
        before writing (session.use_form), so that a refused text can be sent again."""
        length = request.headers.get("content-length")
        if length is None or not length.isdigit() or int(length) > MAX_UPLOAD:
            return None, self._refuse(413, f"Request too large (at most {MAX_UPLOAD // 1024} KB).")
        form = await request.form(max_files=max_files, max_fields=max_fields, max_part_size=max_part_size)
        if not session.check_csrf(str(form.get("csrf") or "")):
            return None, self._refuse(403, "Form refused (expired page): reload the page and try again.")
        token = str(form.get("form") or "")
        if not (token in session.forms if keep_token else session.use_form(token)):
            # This page's form was already sent (double click, back button): do nothing again.
            log.info("%s sent an already used form (%s)", session.userid, back)
            session.flash.append(("warning", FORM_USED))
            return None, self._redirect(back)
        return form, None

    async def _bounded(self, session: Session, work: Awaitable[object], busy: str) -> object | None:
        """Run an operation and wait for it within APPLY_WAIT_SECONDS, under the proxy's timeout. One
        that takes longer goes on, never cut half-way: its messages then show on a later page, and
        `busy` now. Returns its result, None if still running."""
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            return await asyncio.wait_for(asyncio.shield(task), APPLY_WAIT_SECONDS)
        except TimeoutError:
            session.flash.append(("warning", busy))
            return None
