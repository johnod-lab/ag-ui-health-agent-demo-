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
"""Managed persistent MCP client (stdio or Streamable HTTP) for Health Companion.

Runs `stdio_client` (or `streamable_http_client`) and `mcp.ClientSession`
inside one dedicated asyncio owner task so anyio cancel scopes always enter and
exit inside the exact same task across FastAPI requests and lifespan shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from . import (
    DATA_SOURCES,
    DATASET_RESOURCE_URI,
    DEFAULT_DATA_SOURCE,
    DEFAULT_MCP_STORE,
    MCP_SERVER_NAME,
    MCP_STORES,
)
from .fhir_store import ensure_sqlite_db

logger = logging.getLogger("health_companion.mcp.client")


def resolve_data_source(value: str | None = None) -> str:
    """Returns where read tools fetch data: 'mcp' (default) or 'local'."""
    chosen = (
        value if value is not None else os.environ.get("HEALTH_DEMO_DATA_SOURCE") or DEFAULT_DATA_SOURCE
    ).strip().lower()
    if chosen not in DATA_SOURCES:
        raise ValueError(f"Unknown data source {chosen!r}. Choose one of: {', '.join(DATA_SOURCES)}.")
    return chosen


def resolve_mcp_store(value: str | None = None) -> str:
    """Returns which governed store the MCP server uses: 'sqlite' (default) or 'bigquery'."""
    chosen = (value if value is not None else os.environ.get("HEALTH_MCP_STORE") or DEFAULT_MCP_STORE).strip().lower()
    if chosen not in MCP_STORES:
        raise ValueError(f"Unknown MCP store {chosen!r}. Choose one of: {', '.join(MCP_STORES)}.")
    return chosen


@dataclass(frozen=True)
class McpToolResult:
    """Unwrapped tool data plus empirical wire-level governance provenance."""

    data: dict[str, Any]
    provenance: dict[str, Any]


def _extract_payload(call_result: Any) -> dict[str, Any]:
    """Parses the JSON object returned by an MCP `CallToolResult`."""
    structured = getattr(call_result, "structured_content", None)
    if structured is None:
        structured = getattr(call_result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    for item in getattr(call_result, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str) and text.strip():
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
    raise ValueError("MCP tool call returned no JSON object payload.")


def _unwrap_envelope(
    raw: dict[str, Any],
    *,
    tool_name: str,
    transport: str,
    default_store: str,
    latency_ms: float,
) -> McpToolResult:
    """Separates `{data, provenance}` returned by Health Companion's MCP server, or wraps flat external MCP dicts."""
    if isinstance(raw.get("data"), dict) and isinstance(raw.get("provenance"), dict):
        data = raw["data"]
        provenance = {
            **raw["provenance"],
            "tool": tool_name,
            "transport": transport,
            "latencyMs": round(latency_ms, 2),
        }
        return McpToolResult(data=data, provenance=provenance)
    return McpToolResult(
        data=raw,
        provenance={
            "server": MCP_SERVER_NAME,
            "store": default_store,
            "tool": tool_name,
            "transport": transport,
            "readOnly": True,
            "syntheticOnly": True,
            "fhirResources": [],
            "loincCodes": [],
            "rowsRead": 0,
            "queriesExecuted": 1,
            "serverMs": round(latency_ms, 2),
            "latencyMs": round(latency_ms, 2),
        },
    )


class HealthMcpClient:
    """Persistent async client to the governed FHIR MCP server (stdio subprocess or Streamable HTTP)."""

    def __init__(
        self,
        *,
        store: str = DEFAULT_MCP_STORE,
        sqlite_path: Path | None = None,
        mcp_url: str | None = None,
        startup_timeout_seconds: float = 20.0,
    ) -> None:
        self.store = resolve_mcp_store(store)
        self.sqlite_path = Path(sqlite_path).resolve() if sqlite_path is not None else None
        self.mcp_url = (mcp_url or "").strip() or None
        self.transport = "streamable-http" if self.mcp_url else "stdio"
        self.startup_timeout_seconds = float(startup_timeout_seconds)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner_task: asyncio.Task[None] | None = None
        self._ready: asyncio.Event | None = None
        self._stop: asyncio.Event | None = None
        self._start_lock: asyncio.Lock | None = None
        self._session: ClientSession | None = None
        self._startup_error: BaseException | None = None
        self.discovered_tools: list[str] = []

    def _stdio_params(self) -> StdioServerParameters:
        args = ["-m", "app.mcp.server", "--transport", "stdio", "--store", self.store]
        if self.store == "sqlite":
            db_path = ensure_sqlite_db(self.sqlite_path)
            args.extend(["--sqlite-path", str(db_path)])
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        return StdioServerParameters(command=sys.executable, args=args, env=env)

    async def _run_session(self) -> None:
        assert self._ready is not None and self._stop is not None
        try:
            if self.mcp_url:
                async with (
                    streamable_http_client(self.mcp_url) as (read_stream, write_stream, _),
                    ClientSession(read_stream, write_stream) as session,
                ):
                    await session.initialize()
                    listed = await session.list_tools()
                    self.discovered_tools = [tool.name for tool in listed.tools]
                    self._session = session
                    self._ready.set()
                    await self._stop.wait()
            else:
                params = self._stdio_params()
                async with (
                    stdio_client(params) as (read_stream, write_stream),
                    ClientSession(read_stream, write_stream) as session,
                ):
                    await session.initialize()
                    listed = await session.list_tools()
                    self.discovered_tools = [tool.name for tool in listed.tools]
                    self._session = session
                    self._ready.set()
                    await self._stop.wait()
        except BaseException as error:
            self._startup_error = error
            self._ready.set()
        finally:
            self._session = None

    async def start(self) -> None:
        """Starts the persistent MCP session on the current running event loop (idempotent)."""
        running_loop = asyncio.get_running_loop()
        if self._runner_task is not None and not self._runner_task.done() and self._loop is running_loop:
            if self._ready is not None:
                await asyncio.wait_for(self._ready.wait(), timeout=self.startup_timeout_seconds)
            if self._startup_error is not None:
                raise RuntimeError(f"MCP server failed to start: {self._startup_error}") from self._startup_error
            return

        if self._loop is not running_loop or self._start_lock is None:
            self._loop = running_loop
            self._start_lock = asyncio.Lock()

        async with self._start_lock:
            if self._runner_task is not None and not self._runner_task.done() and self._session is not None:
                return
            self._startup_error = None
            self._ready = asyncio.Event()
            self._stop = asyncio.Event()
            self._runner_task = running_loop.create_task(self._run_session(), name="health-mcp-client")
            await asyncio.wait_for(self._ready.wait(), timeout=self.startup_timeout_seconds)
            if self._startup_error is not None:
                error = self._startup_error
                await self.close()
                raise RuntimeError(f"MCP server failed to start: {error}") from error

    async def close(self) -> None:
        """Shuts down the MCP client session cleanly inside its owner task."""
        task = self._runner_task
        stop = self._stop
        self._runner_task = None
        self._session = None
        if stop is not None:
            stop.set()
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=10.0)
            except TimeoutError:
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> McpToolResult:
        """Executes a governed read tool over the live MCP connection and measures round-trip latency."""
        await self.start()
        if self._session is None:
            raise RuntimeError("MCP session is not connected.")
        started = time.perf_counter()
        result = await self._session.call_tool(name, arguments=arguments or {})
        latency_ms = (time.perf_counter() - started) * 1000.0
        is_error = bool(getattr(result, "is_error", False) or getattr(result, "isError", False))
        if is_error:
            text = " ".join(
                getattr(part, "text", "") for part in getattr(result, "content", None) or []
            ).strip()
            raise RuntimeError(f"MCP tool {name!r} returned an error: {text or 'unknown error'}")
        raw = _extract_payload(result)
        return _unwrap_envelope(
            raw,
            tool_name=name,
            transport=self.transport,
            default_store=f"{self.store}-fhir",
            latency_ms=latency_ms,
        )

    async def read_dataset(self) -> dict[str, Any]:
        """Reads the full synthetic dataset from the MCP server's FHIR resource URI."""
        await self.start()
        if self._session is None:
            raise RuntimeError("MCP session is not connected.")
        response = await self._session.read_resource(DATASET_RESOURCE_URI)
        for item in getattr(response, "contents", None) or []:
            text = getattr(item, "text", None)
            if isinstance(text, str) and text.strip():
                return json.loads(text)
        raise ValueError(f"MCP resource {DATASET_RESOURCE_URI} returned no JSON text.")


# --- Active runtime registry (shared by ADK tools, Antigravity tools & /api/health) ---

_active_source: str = DEFAULT_DATA_SOURCE
_active_client: HealthMcpClient | None = None


def active_data_source() -> str:
    return _active_source


def active_client() -> HealthMcpClient | None:
    return _active_client


def configure_runtime(
    *,
    data_source: str | None = None,
    client: HealthMcpClient | None = None,
) -> None:
    """Configures whether tools route through MCP or direct local files."""
    global _active_source, _active_client
    _active_source = resolve_data_source(data_source)
    _active_client = client


def ensure_client() -> HealthMcpClient:
    """Returns the active MCP client, creating a default stdio SQLite client if none was registered yet."""
    global _active_client
    if _active_client is None:
        _active_client = HealthMcpClient(
            store=resolve_mcp_store(),
            mcp_url=os.environ.get("HEALTH_MCP_URL") or None,
        )
    return _active_client


async def close_active_client() -> None:
    """Closes the currently active MCP client if one is running."""
    global _active_client
    if _active_client is not None:
        client = _active_client
        _active_client = None
        await client.close()
