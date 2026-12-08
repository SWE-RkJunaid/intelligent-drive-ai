"""Access guard for HTTP and WebSocket connections.

With a token configured, every path needs it except the health check and the dashboard's
own files, which hold no data. A browser cannot set headers on a WebSocket, so there the
token may come as the subprotocol "bearer.<base64url token>"; it is never put in a URL.
Without one, only loopback clients using a loopback Host name are served, which
still holds if someone starts uvicorn by hand on 0.0.0.0, and blocks DNS rebinding.
A browser also sends the page's Origin; it must be local too, otherwise any web site
could open the live stream, camera images included, from the user's own browser.
"""

import base64
import binascii
import secrets
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.errors import error_response
from app.core.config import LOOPBACK_HOSTS

PUBLIC_PATHS = frozenset({"/api/v1/health"})
SOCKET_TOKEN_PREFIX = "bearer."


class AccessGuard:
    def __init__(self, app: ASGIApp, token: str | None) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        refusal = self._refusal(scope)
        if refusal is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await error_response(*refusal)(scope, receive, send)

    def _refusal(self, scope: Scope) -> tuple[int, str] | None:
        headers = Headers(scope=scope)
        if self.token:
            if scope["path"] in PUBLIC_PATHS or _is_dashboard_file(scope):
                return None
            scheme, _, supplied = headers.get("authorization", "").partition(" ")
            if scheme.lower() != "bearer":
                supplied = _socket_token(scope)
            if supplied and secrets.compare_digest(supplied.encode(), self.token.encode()):
                return None
            return 401, "A valid bearer token is required"

        client = scope.get("client")
        origin = headers.get("origin")
        if (
            client
            and _is_loopback_ip(client[0])
            and _host_name(headers.get("host", "")) in LOOPBACK_HOSTS
            and (origin is None or _origin_name(origin) in LOOPBACK_HOSTS)
        ):
            return None
        return 403, "Only local access is allowed unless an API token is configured"


def _is_dashboard_file(scope: Scope) -> bool:
    path = scope["path"]
    return (
        scope["type"] == "http"
        and scope["method"] in ("GET", "HEAD")
        and (path in ("/", "/index.html") or path.startswith("/assets/"))
    )


def _socket_token(scope: Scope) -> str:
    if scope["type"] != "websocket":
        return ""
    for protocol in scope.get("subprotocols", []):
        if protocol.startswith(SOCKET_TOKEN_PREFIX):
            encoded = protocol[len(SOCKET_TOKEN_PREFIX) :]
            try:
                return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
            except (binascii.Error, ValueError):
                return ""
    return ""


def _is_loopback_ip(value: str) -> bool:
    try:
        return ip_address(value).is_loopback
    except ValueError:
        return False


def _host_name(host: str) -> str | None:
    try:
        return urlsplit("//" + host).hostname
    except ValueError:
        return None


def _origin_name(origin: str) -> str | None:
    try:
        return urlsplit(origin).hostname
    except ValueError:
        return None
