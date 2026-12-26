"""The administrators' pages. Apache maps the public address, https://<host>/stm/..., to /ui/... here.

    GET /ui/about           the page after the login
    System > SIP Settings   web/settings.py
    Device > Trunk          web/trunks.py

Two classes of Cisco Apps' library do what is the same in every application. CommonPages: the login, Logout, the inactivity
box, the security headers. PageKit: how a page looks and works, as CUCM's. The files of this folder give the data: no HTML,
except the topics of the online help (templates/help/).

Every administrator manages every trunk and sets every setting. The providers' passwords are kept in the database: they are
never shown on a page, never logged, never in an address.
"""

from __future__ import annotations

import importlib.metadata
import platform
import socket
from typing import TYPE_CHECKING, Any

import jinja2
from ciscoapps_client import Session
from ciscoapps_client.onlinehelp import Help, Section, Topic
from ciscoapps_client.pages import Entry, Menu, PageKit
from ciscoapps_client.web import CommonPages
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

import ciscostm
from ciscostm.net import parse_ip
from ciscostm.trunks import PROVIDERS, Trunks
from ciscostm.web import settings, trunks
from ciscostm.web.settings import SettingsPages
from ciscostm.web.trunks import TrunkPages

if TYPE_CHECKING:
    from ciscostm.server import State

NAME = "Cisco SIP Trunk Manager"
NOTICE = "Cisco STM registers SIP trunks to telephone providers and connects them to CUCM."  # the login page's too
HTTPS_HEADER = "x-cisco-stm-https"  # set by deploy/apache/cisco-stm-ssl.conf, and only there


def version() -> str:
    """The version that is installed, else the one of the code."""
    try:
        return importlib.metadata.version("cisco-stm")
    except importlib.metadata.PackageNotFoundError:
        return ciscostm.__version__


def system() -> str:
    """The operating system: "Debian GNU/Linux 13 (trixie)"."""
    try:
        return platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        return f"{platform.system()} {platform.release()}"


class AdminViews(SettingsPages, TrunkPages, PageKit, CommonPages):
    help = Help("Cisco STM Administration Online Help", (  # each topic is a template: templates/help/<id>.html
        Section("About this Guide", (Topic("about-guide", "About this Guide"),)),
        Section("Cisco STM Administration Overview", (
            Topic("overview", "Cisco STM Administration Overview"),
            Topic("login", "Login and Sessions"),
            Topic("about", "About Page"),
        )),
        Section("System Menu", (Topic("sip-settings", "SIP Settings"),)),
        Section("Device Menu", (Topic("trunks", "Trunk"),)),
        Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
    ))

    def __init__(self, state: State) -> None:
        self.state = state
        self.trunks = Trunks(state.store)
        self.set_up_common(state.apps, state.cfg.web.admin_base_url, name=NAME)
        self.set_up_pages(jinja2.PackageLoader("ciscostm.web"))

    def routes(self) -> list[Route]:
        return [*self.common_routes(), *self.page_routes(), Route("/ui/about", self.about),
                *self.settings_routes(), *self.trunk_routes()]

    def menus(self, session: Session) -> list[Menu]:
        """The menus. PageKit adds Help at the end."""
        return [Menu("System", [Entry("SIP Settings", settings.PATH)]), Menu("Device", [Entry("Trunk", trunks.PATH)])]

    def targets(self) -> dict[str, str]:
        """What Related Links may open."""
        return {"trunks": trunks.PATH}

    def help_context(self, topic: str) -> dict[str, Any]:
        """What the topics use: the fields, which hold their own descriptions, and the notes on the providers."""
        return {"settings": settings.GROUPS, "trunk": trunks.GROUPS, "providers": PROVIDERS.values()}

    def _https(self, request: Request) -> bool:
        """CommonPages asks: did the request come over HTTPS? Apache's header says so. Only Apache can open the Unix socket;
        over TCP, only the trusted proxies are believed."""
        if request.headers.get(HTTPS_HEADER) != "1":
            return False
        web = self.state.cfg.web
        return bool(web.listen_socket) or (request.client is not None and parse_ip(request.client.host) in web.trusted_proxies)

    async def _posted(self, request: Request, back: str) -> tuple[Any, Any, Response | None]:
        """(the session, the form, None) of a post; or (None, None, the response to send instead). A form that was already sent
        does nothing again, and leads to `back`."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return None, None, refused
        form, refused = await self.read_form(request, session, back=back)
        return session, form, refused

    async def about(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        return self.page("ciscoapps/about.html", session, topic="about", about=[NOTICE], short_name="Cisco STM", facts=[
            f"System version: {version()}",
            f"Installation: {system()}, Python {platform.python_version()}, server {socket.gethostname()}",
            f"Trunks: {self._trunk_summary()}",
        ])
