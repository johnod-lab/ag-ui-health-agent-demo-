# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Access control and hardening for the local demo server.

What this covers: a per-launch bearer token on every API route, a check of the
host name each request is addressed to, a per-client rate limit, a cap on
request bodies, and response headers that lock the page down. What it does not
cover is listed where the server is assembled, as TODO(security) items.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Iterable

from fastapi import HTTPException, Request, status
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

MIN_TOKEN_CHARS = 32

# Everything the page needs is served from this origin: scripts, styles, fonts and
# API calls. No inline script or style is allowed.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

# Browsers honour Cross-Origin-Opener-Policy only on a trustworthy origin: HTTPS, or this
# machine. This server speaks plain HTTP, so under any other host name the header would be
# ignored and reported as an error in the browser's console. It is sent on loopback only.
LOOPBACK_ONLY_HEADERS = frozenset({"Cross-Origin-Opener-Policy"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_HOST_NAME = re.compile(r"^[a-z0-9_]([a-z0-9_.-]{0,251}[a-z0-9_])?$")


def host_name(host_header: str) -> str | None:
    """The host a request was addressed to: lower case, without port, brackets or a trailing dot.

    Returns None when the Host header is empty, or is not a host name or an IP address.
    What comes back holds only letters, digits and ". - _ :", so it is safe to log and to show.
    """
    value = host_header.strip().lower()
    if value.startswith("["):  # an IPv6 address, as in "[::1]:5173"
        address, bracket, rest = value[1:].partition("]")
        if not bracket or (rest and not (rest[0] == ":" and rest[1:].isdigit())):
            return None
        try:
            return str(ipaddress.IPv6Address(address))
        except ValueError:
            return None
    name, colon, port = value.partition(":")
    if colon and not port.isdigit():
        return None
    name = name.removesuffix(".")  # "example.com." and "example.com" are the same name
    return name if _HOST_NAME.match(name) else None


def is_loopback_host(host_header: str) -> bool:
    """True when a Host header names this machine itself, with or without a port."""
    return host_name(host_header) in LOOPBACK_HOSTS


def allowed_host_rules(entries: Iterable[str]) -> tuple[frozenset[str], tuple[str, ...]]:
    """Turns the host names a server may answer to into exact names and domain suffixes.

    An entry that starts with "." or "*." allows every name under that domain:
    ".preview.example.com" allows "abc.preview.example.com", but not "preview.example.com"
    itself and not "evilpreview.example.com". Raises ValueError for an entry that is not a
    host name, or that would switch the check off: "*" alone, or a domain of one label
    such as ".com".
    """
    exact: set[str] = set()
    suffixes: list[str] = []
    for entry in entries:
        value = entry.strip().lower()
        if value in ("*", "*.", "."):
            raise ValueError(f"{entry!r} would make the server answer to every host name. Name the host instead.")
        if value.startswith("*."):
            value = value[1:]
        if value.startswith("."):
            domain = host_name(value[1:])
            if domain is None or ":" in domain or "." not in domain:
                raise ValueError(
                    f"{entry!r} is not a domain this server can allow. "
                    "Give at least two labels, for example .preview.example.com"
                )
            suffixes.append(f".{domain}")
            continue
        try:
            name: str | None = str(ipaddress.ip_address(value.strip("[]").split("%")[0]))
        except ValueError:
            name = host_name(value)
        if name is None:
            raise ValueError(f"{entry!r} is not a host name.")
        exact.add(name)
    return frozenset(exact), tuple(dict.fromkeys(suffixes))


def refusal_text(host: str | None) -> str:
    """What a refused request is told. The name shown has been through host_name()."""
    if host is None:
        return "Invalid host header.\n\nThe request did not say which host it was for, or what it said is not a host name.\n"
    return (
        "Invalid host header.\n\n"
        f'This server was not started for the host name "{host}", so it did not answer.\n'
        "If that is the address you use to reach it (through a proxy or a preview address,\n"
        "for example), start the server again with this option added:\n\n"
        f"    --allow-host {host}\n"
    )


class HostCheckMiddleware:
    """Answers only requests addressed to a host name the server was started for.

    This is what stops DNS rebinding: a page on another site that points its own name at
    this server's address is turned away, because that name is not on the list. A refused
    request gets a plain-text 400 that names the host and says how to allow it, and the
    name is logged once.
    """

    MAX_LOGGED = 20  # distinct refused names that are logged; a scanner must not fill the log

    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str]) -> None:
        self.app = app
        self.exact, self.suffixes = allowed_host_rules(allowed_hosts)
        self._logged: set[str | None] = set()

    def allows(self, host: str | None) -> bool:
        return host is not None and (host in self.exact or host.endswith(self.suffixes))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        header = next((value.decode("latin-1") for name, value in scope.get("headers", []) if name == b"host"), "")
        host = host_name(header)
        if self.allows(host):
            await self.app(scope, receive, send)
            return
        self._log_once(host)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await PlainTextResponse(refusal_text(host), status_code=400)(scope, receive, send)

    def _log_once(self, host: str | None) -> None:
        if host in self._logged or len(self._logged) >= self.MAX_LOGGED:
            return
        self._logged.add(host)
        if host is None:
            logger.warning("Refused a request with a missing or malformed Host header.")
        else:
            logger.warning(
                "Refused a request addressed to the host name %s. "
                "If that is how you reach this server, start it with: --allow-host %s",
                host,
                host,
            )


def new_token() -> str:
    """A fresh access token from the operating system's random source."""
    return secrets.token_urlsafe(32)


# A second header for the same token. A proxy that signs people in, placed in front of this
# server, may keep the Authorization header for itself. The page sends the token in both.
TOKEN_HEADER = "X-Health-Demo-Token"


def require_token(token: str) -> Callable[[Request], Awaitable[None]]:
    """A FastAPI dependency that rejects requests without the right access token.

    The token is accepted as a bearer token in Authorization, or in TOKEN_HEADER.
    It is never read from the URL or from a cookie.
    """
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError(f"The access token must be at least {MIN_TOKEN_CHARS} characters.")
    expected = token.encode()

    async def dependency(request: Request) -> None:
        presented = []
        scheme, _, bearer = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer":
            presented.append(bearer.strip())
        presented.append(request.headers.get(TOKEN_HEADER, "").strip())
        if not any(secrets.compare_digest(value.encode(), expected) for value in presented):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or invalid access token.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return dependency


class RateLimiter:
    """Sliding-window limit per client address, held in memory."""

    def __init__(
        self,
        limit: int,
        window_seconds: float = 60.0,
        max_clients: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.max_clients = max_clients
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, client: str) -> float:
        """Records a request. Returns 0 if it may proceed, else the seconds to wait."""
        now = self._clock()
        hits = self._hits.get(client)
        if hits is None:
            hits = self._hits[client] = deque()
            while len(self._hits) > self.max_clients:
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(client)
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(0.1, self.window - (now - hits[0]))
        hits.append(now)
        return 0.0

    def dependency(self) -> Callable[[Request], Awaitable[None]]:
        async def check(request: Request) -> None:
            wait = self.allow(request.client.host if request.client else "unknown")
            if wait:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Try again shortly.",
                    headers={"Retry-After": str(int(wait) + 1)},
                )

        return check


class SecurityHeadersMiddleware:
    """Adds the hardening headers to every response without buffering it (safe for SSE)."""

    def __init__(self, app: ASGIApp, no_store_prefixes: tuple[str, ...] = ()) -> None:
        self.app = app
        self.no_store_prefixes = no_store_prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        no_store = scope["path"].startswith(self.no_store_prefixes) if self.no_store_prefixes else False
        host = next((value.decode("latin-1") for name, value in scope.get("headers", []) if name == b"host"), "")
        on_loopback = is_loopback_host(host)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message.get("headers", [])}
                headers = list(message.get("headers", []))
                for name, value in SECURITY_HEADERS.items():
                    if name in LOOPBACK_ONLY_HEADERS and not on_loopback:
                        continue
                    if name.lower().encode() not in present:
                        headers.append((name.lower().encode(), value.encode()))
                if no_store and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Rejects request bodies over a size limit, by declared length and by actual length.

    A body sent without Content-Length (chunked) is counted as it is read, so the
    limit holds either way. Requests without a body pass straight through.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.max_bytes):
            await _plain(send, status.HTTP_413_CONTENT_TOO_LARGE, "Request body too large.")
            return

        received = 0
        response_started = False
        rejected = False

        async def counting_receive() -> Message:
            nonlocal received, response_started, rejected
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # Answer now, then tell the app the client is gone so it stops reading.
                    rejected = True
                    if not response_started:
                        response_started = True
                        await _plain(send, status.HTTP_413_CONTENT_TOO_LARGE, "Request body too large.")
                    return {"type": "http.disconnect"}
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if rejected:
                return  # the 413 has been sent; drop whatever the app says about the aborted read
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        await self.app(scope, counting_receive, tracking_send)


async def _plain(send: Send, code: int, text: str) -> None:
    body = text.encode()
    await send(
        {
            "type": "http.response.start",
            "status": code,
            "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})
