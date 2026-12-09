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
"""The demo server: one process, one origin.

    POST /agent           the AG-UI endpoint (RunAgentInput in, an event stream out)
    GET  /api/health      the synthetic dataset, for the charts
    GET  /                the built web app (web/dist)

Run it with:  uv run python -m app.server
It listens on 127.0.0.1 only, unless you name a host with --public-host.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import logging
import os
import socket
import sys
from pathlib import Path

import uvicorn
from ag_ui.core import RunAgentInput
from ag_ui_adk import add_adk_fastapi_endpoint
from ag_ui_antigravity.endpoint import _stream as stream_antigravity
from ag_ui_antigravity.endpoint import default_capabilities as antigravity_capabilities
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse
from sse_starlette.sse import EventSourceResponse
from starlette.staticfiles import StaticFiles

from . import config, security
from .a2a import client as a2a_client
from .agent import build_agui_app
from .agui.bridge import HealthBridge
from .antigravity_agent import build_antigravity_agent
from .health import dataset as ds
from .mcp import client as mcp_client

logger = logging.getLogger("health_companion")

BACKENDS = ("adk", "antigravity")
DEFAULT_BACKEND = "adk"
DATA_SOURCES = mcp_client.DATA_SOURCES
DEFAULT_DATA_SOURCE = mcp_client.DEFAULT_DATA_SOURCE
MCP_STORES = mcp_client.MCP_STORES
DEFAULT_MCP_STORE = mcp_client.DEFAULT_MCP_STORE
A2A_MODES = a2a_client.A2A_MODES
DEFAULT_A2A_MODE = a2a_client.DEFAULT_A2A_MODE
DEFAULT_PORT = 5173
DEFAULT_STATIC_DIR = config.REPO_ROOT / "web" / "dist"
MAX_REQUEST_BYTES = 1_000_000  # a run input carries the whole conversation; 1 MB is far more than enough
AGENT_RUNS_PER_MINUTE = 30
API_CALLS_PER_MINUTE = 120
DEMO_USER_ID = "demo-user"  # one synthetic person; identity is never taken from the client


def resolve_backend(value: str | None = None) -> str:
    """Returns which agent backend to serve: 'adk' (default) or 'antigravity'."""
    chosen = (value if value is not None else os.environ.get("HEALTH_DEMO_BACKEND") or DEFAULT_BACKEND).strip().lower()
    if chosen not in BACKENDS:
        raise ValueError(f"Unknown backend {chosen!r}. Choose one of: {', '.join(BACKENDS)}.")
    return chosen


def resolve_data_source(value: str | None = None) -> str:
    """Returns where read tools and /api/health fetch data: 'mcp' (default) or 'local'."""
    return mcp_client.resolve_data_source(value)


def resolve_mcp_store(value: str | None = None) -> str:
    """Returns which governed store the MCP server queries: 'sqlite' (default) or 'bigquery'."""
    return mcp_client.resolve_mcp_store(value)


def resolve_a2a_mode(value: str | None = None, *, a2a_url: str | None = None) -> str:
    """Returns how specialist sub-agents are invoked: 'embedded' (default), 'http', or 'off'."""
    return a2a_client.resolve_a2a_mode(value, a2a_url=a2a_url)


def build_bridge() -> HealthBridge:
    """The ADK agent behind the AG-UI endpoint."""
    return HealthBridge.from_app(
        build_agui_app(),
        user_id=DEMO_USER_ID,
        use_in_memory_services=True,
        # End a run that waits for approval with RUN_FINISHED outcome "interrupt";
        # the client answers through RunAgentInput.resume.
        emit_interrupt_outcome=True,
        session_timeout_seconds=3600,
        execution_timeout_seconds=180,
        tool_timeout_seconds=60,
    )


def create_app(
    *,
    token: str,
    allowed_hosts: list[str],
    static_dir: Path | None = DEFAULT_STATIC_DIR,
    backend: str | None = None,
    data_source: str | None = None,
    mcp_store: str | None = None,
    mcp_url: str | None = None,
    sqlite_path: Path | None = None,
    a2a_mode: str | None = None,
    a2a_url: str | None = None,
) -> FastAPI:
    """Assembles the server. Every /api and /agent route needs the bearer token."""
    # TODO(security): no TLS. Fine on loopback; anything shared needs HTTPS in front.
    # TODO(security): one shared token, no user accounts. Use real sign-in (OIDC) before
    #   more than one person or any real data is involved.
    # TODO(security): run errors pass the upstream error text to the client, which helps
    #   when debugging a demo. Map them to generic messages before sharing this.
    chosen_backend = resolve_backend(backend)
    chosen_data_source = resolve_data_source(data_source)
    chosen_mcp_store = resolve_mcp_store(mcp_store)
    chosen_mcp_url = (mcp_url if mcp_url is not None else os.environ.get("HEALTH_MCP_URL")) or None
    chosen_a2a_url = (a2a_url if a2a_url is not None else os.environ.get("HEALTH_A2A_URL")) or None
    chosen_a2a_mode = resolve_a2a_mode(a2a_mode, a2a_url=chosen_a2a_url)
    antigravity = build_antigravity_agent() if chosen_backend == "antigravity" else None
    mcp_conn = (
        mcp_client.HealthMcpClient(store=chosen_mcp_store, sqlite_path=sqlite_path, mcp_url=chosen_mcp_url)
        if chosen_data_source == "mcp"
        else None
    )
    a2a_conn = (
        a2a_client.HealthA2AClient(mode=chosen_a2a_mode, a2a_url=chosen_a2a_url)
        if chosen_a2a_mode != "off"
        else None
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        prev_mcp_source = mcp_client.active_data_source()
        prev_mcp_client = mcp_client.active_client()
        prev_a2a_mode = a2a_client.active_a2a_mode()
        prev_a2a_client = a2a_client.active_client()
        mcp_client.configure_runtime(data_source=chosen_data_source, client=mcp_conn)
        a2a_client.configure_runtime(mode=chosen_a2a_mode, client=a2a_conn)
        try:
            yield
        finally:
            if antigravity is not None:
                await antigravity.close()
            if a2a_conn is not None:
                await a2a_conn.close()
            if a2a_client.active_client() is a2a_conn:
                a2a_client.configure_runtime(mode=prev_a2a_mode, client=prev_a2a_client)
            if mcp_conn is not None:
                await mcp_conn.close()
            if mcp_client.active_client() is mcp_conn:
                mcp_client.configure_runtime(data_source=prev_mcp_source, client=prev_mcp_client)

    app = FastAPI(
        title="Health Companion (AG-UI demo)",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.backend = chosen_backend
    app.state.data_source = chosen_data_source
    app.state.mcp_store = chosen_mcp_store if chosen_data_source == "mcp" else None
    app.state.mcp_client = mcp_conn
    app.state.a2a_mode = chosen_a2a_mode
    app.state.a2a_client = a2a_conn

    authenticated = Depends(security.require_token(token))
    agent_limit = Depends(security.RateLimiter(AGENT_RUNS_PER_MINUTE).dependency())
    api_limit = Depends(security.RateLimiter(API_CALLS_PER_MINUTE).dependency())

    @app.get("/api/health", dependencies=[authenticated, api_limit])
    async def health_data() -> JSONResponse:
        """The synthetic dataset the charts draw from (served via MCP resource when --data-source mcp)."""
        if mcp_conn is not None:
            return JSONResponse(await mcp_conn.read_dataset())
        return JSONResponse(ds.load())

    @app.get("/api/a2a/agents", dependencies=[authenticated, api_limit])
    async def a2a_agents() -> JSONResponse:
        """Discovered A2A specialist Agent Cards behind the host orchestrator."""
        if a2a_conn is None:
            return JSONResponse({"mode": "off", "agents": []})
        cards = await a2a_conn.discover_agents()
        return JSONResponse(
            {
                "mode": chosen_a2a_mode,
                "transport": a2a_conn.transport,
                "agents": [card.model_dump() for card in cards],
            }
        )

    if antigravity is not None:

        @app.post("/agent", dependencies=[authenticated, agent_limit])
        async def antigravity_run(input_data: RunAgentInput) -> EventSourceResponse:
            return EventSourceResponse(stream_antigravity(antigravity, input_data))

        @app.get("/agent/capabilities", dependencies=[authenticated, api_limit])
        async def antigravity_caps() -> dict:
            return antigravity_capabilities(antigravity)

    else:
        add_adk_fastapi_endpoint(app, build_bridge(), path="/agent", dependencies=[authenticated, agent_limit])

    if static_dir is not None and (static_dir / "index.html").is_file():
        # The page itself holds no data and no secrets, so it is served without the token.
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="web")
    else:

        @app.get("/")
        def not_built() -> PlainTextResponse:
            return PlainTextResponse(
                "The web app is not built yet. Run: npm --prefix web ci && npm --prefix web run build\n"
            )

    # The last one added is the outermost. The headers go on everything that comes back,
    # a refusal from the host check included, and the host check runs before a body is read.
    app.add_middleware(security.BodyLimitMiddleware, max_bytes=MAX_REQUEST_BYTES)
    app.add_middleware(security.HostCheckMiddleware, allowed_hosts=allowed_hosts)
    app.add_middleware(security.SecurityHeadersMiddleware, no_store_prefixes=("/api", "/agent"))
    return app


def hosts_to_answer(public_host: str | None, bound: list[str], extra: list[str]) -> list[str]:
    """The host names the server answers to.

    This machine's own names, the public host if one was given, the addresses the server
    listens on (a request sent to one of those by number is not a rebinding attack), and
    whatever was named with --allow-host.
    """
    names = ["127.0.0.1", "localhost", "::1", *([public_host] if public_host else []), *bound, *extra]
    return list(dict.fromkeys(name for name in names if name))


def bind_sockets(port: int, public_host: str | None) -> tuple[list[socket.socket], list[str]]:
    """Opens listening sockets on loopback, plus the addresses of public_host if given.

    Never binds a wildcard address: the server is reachable only on the addresses listed.
    """
    targets: list[tuple[socket.AddressFamily, tuple]] = [(socket.AF_INET, ("127.0.0.1", port))]
    if public_host:
        for family, _, _, _, sockaddr in socket.getaddrinfo(public_host, port, type=socket.SOCK_STREAM):
            if ipaddress.ip_address(sockaddr[0].split("%")[0]).is_unspecified:
                raise SystemExit("Refusing to listen on all interfaces. Name a specific host.")
            if (family, sockaddr) not in targets:
                targets.append((family, sockaddr))
    sockets, bound = [], []
    for family, sockaddr in targets:
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        try:
            sock.bind(sockaddr)
        except OSError as error:
            sock.close()
            for opened in sockets:
                opened.close()
            raise SystemExit(f"Could not listen on {sockaddr[0]} port {port}: {error}") from error
        sock.set_inheritable(True)
        sockets.append(sock)
        bound.append(sockaddr[0])
    return sockets, bound


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Health Companion AG-UI demo server.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("HEALTH_DEMO_PORT", DEFAULT_PORT)))
    parser.add_argument(
        "--public-host",
        default=os.environ.get("HEALTH_DEMO_PUBLIC_HOST") or None,
        help="Also listen on this host's addresses (for example your workstation's hostname). Default: loopback only.",
    )
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="Also answer to this host name. Needed when a proxy or a preview address reaches the server "
        "under another name; the 'Invalid host header' page says which. A leading dot allows every name "
        "under a domain, as in .preview.example.com. Can be given more than once.",
    )
    parser.add_argument(
        "--backend",
        default=None,
        help="Agent framework behind POST /agent: adk (default) or antigravity. Also read from HEALTH_DEMO_BACKEND.",
    )
    parser.add_argument(
        "--data-source",
        default=None,
        help="Where read tools fetch health data: mcp (default) or local. Also read from HEALTH_DEMO_DATA_SOURCE.",
    )
    parser.add_argument(
        "--mcp-store",
        default=None,
        help="Governed store behind the MCP server: sqlite (default) or bigquery. Also read from HEALTH_MCP_STORE.",
    )
    parser.add_argument(
        "--mcp-url",
        default=None,
        help="Optional Streamable HTTP MCP server URL (e.g., MCP Toolbox for Databases). Also read from HEALTH_MCP_URL.",
    )
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=None,
        help="Optional path to the synthetic FHIR SQLite DB. Also read from HEALTH_MCP_SQLITE_PATH.",
    )
    parser.add_argument(
        "--a2a-mode",
        default=None,
        help="Specialist A2A delegation mode: embedded (default), http, or off. Also read from HEALTH_DEMO_A2A_MODE.",
    )
    parser.add_argument(
        "--a2a-url",
        default=None,
        help="Optional standalone A2A specialist server URL (e.g., http://127.0.0.1:8770). Also read from HEALTH_A2A_URL.",
    )
    parser.add_argument("--static-dir", type=Path, default=DEFAULT_STATIC_DIR)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logger.setLevel(logging.INFO)

    try:
        chosen_backend = resolve_backend(args.backend)
    except ValueError as error:
        print(f"--backend: {error}", file=sys.stderr)
        return 2

    try:
        chosen_data_source = resolve_data_source(args.data_source)
    except ValueError as error:
        print(f"--data-source: {error}", file=sys.stderr)
        return 2

    try:
        chosen_mcp_store = resolve_mcp_store(args.mcp_store)
    except ValueError as error:
        print(f"--mcp-store: {error}", file=sys.stderr)
        return 2

    try:
        chosen_a2a_mode = resolve_a2a_mode(args.a2a_mode, a2a_url=args.a2a_url)
    except ValueError as error:
        print(f"--a2a-mode: {error}", file=sys.stderr)
        return 2

    token = os.environ.get("HEALTH_DEMO_TOKEN") or security.new_token()
    if len(token) < security.MIN_TOKEN_CHARS:
        print(f"HEALTH_DEMO_TOKEN must be at least {security.MIN_TOKEN_CHARS} characters.", file=sys.stderr)
        return 2

    from_environment = os.environ.get("HEALTH_DEMO_ALLOWED_HOSTS", "").split(",")
    extra_hosts = [name.strip() for name in [*from_environment, *args.allow_host] if name.strip()]
    try:
        security.allowed_host_rules(extra_hosts)  # before any socket is opened
    except ValueError as error:
        print(f"--allow-host: {error}", file=sys.stderr)
        return 2

    sockets, bound = bind_sockets(args.port, args.public_host)
    allowed_hosts = hosts_to_answer(args.public_host, bound, extra_hosts)
    app = create_app(
        token=token,
        allowed_hosts=allowed_hosts,
        static_dir=args.static_dir,
        backend=chosen_backend,
        data_source=chosen_data_source,
        mcp_store=chosen_mcp_store,
        mcp_url=args.mcp_url,
        sqlite_path=args.sqlite_path,
        a2a_mode=chosen_a2a_mode,
        a2a_url=args.a2a_url,
    )

    open_host = args.public_host or "127.0.0.1"
    data_label = f"mcp ({chosen_mcp_store})" if chosen_data_source == "mcp" else "local"
    logger.info(
        "Listening on %s, port %s. Backend: %s. Data source: %s. A2A: %s. Model: %s.",
        ", ".join(bound),
        args.port,
        chosen_backend,
        data_label,
        chosen_a2a_mode,
        config.model_name(),
    )
    logger.info("Answering to the host names: %s.", ", ".join(allowed_hosts))
    # The token goes in the URL fragment, which browsers do not send to servers or log in requests.
    print(f"\n  Open:  http://{open_host}:{args.port}/#token={token}\n", flush=True)

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    asyncio.run(server.serve(sockets=sockets))
    return 0


if __name__ == "__main__":
    sys.exit(main())
