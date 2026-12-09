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
"""FastAPI A2A JSON-RPC 2.0 + SSE specialist server for Health Companion.

Serves all three specialist A2A agents with Agent Card discovery and streaming
JSON-RPC 2.0 task endpoints:

    GET  /.well-known/agent-card.json
    GET  /a2a/agents
    GET  /a2a/{agent_id}/.well-known/agent-card.json
    GET  /a2a/{agent_id}/.well-known/agent.json
    POST /a2a/{agent_id}   (JSON-RPC 2.0: message/stream, message/send, tasks/get, tasks/cancel)

Run standalone (in a separate process) with:
    uv run --frozen python -m app.a2a.server --port 8770
And point the AG-UI server at it with:
    uv run --frozen python -m app.server --a2a-url http://127.0.0.1:8770
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sse_starlette.sse import EventSourceResponse

from .. import security
from ..mcp import client as mcp_client
from . import A2A_PROTOCOL_VERSION
from .protocol import (
    A2AMessage,
    AgentCard,
    AgentSkill,
    JsonRpcError,
    JsonRpcRequest,
    JsonRpcResponse,
)
from .specialists import A2ATaskError, SpecialistAgent, build_specialists

logger = logging.getLogger("health_companion.a2a.server")

DEFAULT_A2A_PORT = 8770


def _rpc_error(req_id: str | int | None, code: int, message: str, *, data: Any = None) -> JSONResponse:
    body = JsonRpcResponse(id=req_id, error=JsonRpcError(code=code, message=message, data=data))
    return JSONResponse(body.model_dump(exclude_none=True), status_code=200)


def _rpc_result(req_id: str | int | None, result: Any) -> JSONResponse:
    body = JsonRpcResponse(id=req_id, result=result)
    return JSONResponse(body.model_dump(exclude_none=True), status_code=200)


def _base_url_for(request: Request, fallback: str) -> str:
    if request.base_url:
        return str(request.base_url).rstrip("/")
    return fallback.rstrip("/")


def _parse_message_params(params: dict[str, Any]) -> A2AMessage:
    raw_msg = params.get("message")
    if not isinstance(raw_msg, dict):
        raise A2ATaskError(-32602, "JSON-RPC params must contain a 'message' object.")
    try:
        return A2AMessage.model_validate(raw_msg)
    except ValidationError as error:
        raise A2ATaskError(-32602, "Invalid A2A message payload.", data=error.errors()) from error


def create_a2a_app(
    *,
    base_url: str = "http://a2a.local",
    specialists: dict[str, SpecialistAgent] | None = None,
    manage_mcp_lifespan: bool = False,
    data_source: str | None = None,
    mcp_store: str | None = None,
    mcp_url: str | None = None,
    sqlite_path: Path | None = None,
    allowed_hosts: list[str] | None = None,
) -> FastAPI:
    """Builds the FastAPI application serving the three specialist A2A agents."""
    registry = specialists if specialists is not None else build_specialists()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        mcp_conn = None
        if manage_mcp_lifespan:
            chosen_source = mcp_client.resolve_data_source(data_source)
            chosen_store = mcp_client.resolve_mcp_store(mcp_store)
            if chosen_source == "mcp":
                mcp_conn = mcp_client.HealthMcpClient(
                    store=chosen_store,
                    sqlite_path=sqlite_path,
                    mcp_url=mcp_url,
                )
            mcp_client.configure_runtime(data_source=chosen_source, client=mcp_conn)
        try:
            yield
        finally:
            if mcp_conn is not None:
                await mcp_conn.close()
                if mcp_client.active_client() is mcp_conn:
                    mcp_client.configure_runtime(data_source=mcp_client.active_data_source(), client=None)

    app = FastAPI(
        title="Health Companion A2A Specialists",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.specialists = registry

    def _specialist_or_404(agent_id: str) -> SpecialistAgent:
        agent = registry.get(agent_id)
        if agent is None:
            raise HTTPException(status_code=404, detail=f"Unknown A2A specialist {agent_id!r}.")
        return agent

    @app.get("/.well-known/agent-card.json")
    async def root_agent_card(request: Request) -> JSONResponse:
        root = _base_url_for(request, base_url)
        all_skills = [
            AgentSkill(
                id=f"{agent.agent_id}:{skill.id}",
                name=f"{agent.display_name}: {skill.name}",
                description=skill.description,
                tags=[agent.agent_id, *skill.tags],
            )
            for agent in registry.values()
            for skill in agent.skills
        ]
        card = AgentCard(
            agentId="health-companion-a2a-hub",
            name="Health Companion Specialist A2A Hub",
            description="Directory card indexing the three specialist A2A agents behind Health Companion.",
            url=f"{root}/a2a/agents",
            protocolVersion=A2A_PROTOCOL_VERSION,
            skills=all_skills,
            metadata={
                "specialists": [
                    {
                        "agentId": agent.agent_id,
                        "name": agent.display_name,
                        "cardUrl": f"{root}/a2a/{agent.agent_id}/.well-known/agent-card.json",
                        "rpcUrl": f"{root}/a2a/{agent.agent_id}",
                    }
                    for agent in registry.values()
                ]
            },
        )
        return JSONResponse(card.model_dump())

    @app.get("/a2a/agents")
    async def list_agent_cards(request: Request) -> JSONResponse:
        root = _base_url_for(request, base_url)
        return JSONResponse({"agents": [agent.card(root).model_dump() for agent in registry.values()]})

    @app.get("/a2a/{agent_id}/.well-known/agent-card.json")
    @app.get("/a2a/{agent_id}/.well-known/agent.json")
    async def specialist_agent_card(agent_id: str, request: Request) -> JSONResponse:
        agent = _specialist_or_404(agent_id)
        root = _base_url_for(request, base_url)
        return JSONResponse(agent.card(root).model_dump())

    @app.post("/a2a/{agent_id}")
    async def specialist_rpc(agent_id: str, request: Request):
        agent = _specialist_or_404(agent_id)
        try:
            raw = await request.json()
            rpc = JsonRpcRequest.model_validate(raw)
        except (ValueError, ValidationError) as error:
            return _rpc_error(None, -32700, f"Malformed JSON-RPC 2.0 request: {error}")

        method = rpc.method
        if method == "tasks/get":
            task_id = str(rpc.params.get("id") or rpc.params.get("taskId") or "")
            task = agent.get_task(task_id)
            if task is None:
                return _rpc_error(rpc.id, -32001, f"A2A task {task_id!r} was not found.")
            return _rpc_result(rpc.id, task.model_dump(exclude_none=True))

        if method == "tasks/cancel":
            task_id = str(rpc.params.get("id") or rpc.params.get("taskId") or "")
            try:
                task = agent.cancel_task(task_id)
            except A2ATaskError as error:
                return _rpc_error(rpc.id, error.code, error.message, data=error.data)
            return _rpc_result(rpc.id, task.model_dump(exclude_none=True))

        if method == "message/send":
            try:
                message = _parse_message_params(rpc.params)
                task = await agent.send_message(message)
            except A2ATaskError as error:
                return _rpc_error(rpc.id, error.code, error.message, data=error.data)
            except Exception as error:
                return _rpc_error(rpc.id, -32603, str(error))
            return _rpc_result(rpc.id, task.model_dump(exclude_none=True))

        if method == "message/stream":
            try:
                message = _parse_message_params(rpc.params)
            except A2ATaskError as error:
                return _rpc_error(rpc.id, error.code, error.message, data=error.data)

            async def event_stream() -> AsyncIterator[dict[str, str]]:
                try:
                    async for event in agent.stream_message(message):
                        frame = JsonRpcResponse(id=rpc.id, result=event.model_dump(exclude_none=True))
                        yield {"data": json.dumps(frame.model_dump(exclude_none=True), ensure_ascii=False)}
                except A2ATaskError as error:
                    frame = JsonRpcResponse(
                        id=rpc.id, error=JsonRpcError(code=error.code, message=error.message, data=error.data)
                    )
                    yield {"data": json.dumps(frame.model_dump(exclude_none=True), ensure_ascii=False)}
                except Exception as error:
                    frame = JsonRpcResponse(id=rpc.id, error=JsonRpcError(code=-32603, message=str(error)))
                    yield {"data": json.dumps(frame.model_dump(exclude_none=True), ensure_ascii=False)}

            return EventSourceResponse(event_stream())

        return _rpc_error(rpc.id, -32601, f"Unsupported A2A JSON-RPC method {method!r}.")

    if allowed_hosts:
        app.add_middleware(security.HostCheckMiddleware, allowed_hosts=allowed_hosts)
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Health Companion specialist A2A server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1 loopback only).")
    parser.add_argument("--port", type=int, default=DEFAULT_A2A_PORT, help="Bind port (default: 8770).")
    parser.add_argument("--data-source", default=None, help="mcp (default) or local.")
    parser.add_argument("--mcp-store", default=None, help="sqlite (default) or bigquery.")
    parser.add_argument("--mcp-url", default=None, help="Optional Streamable HTTP MCP endpoint.")
    parser.add_argument("--sqlite-path", type=Path, default=None, help="Optional SQLite FHIR path.")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logger.setLevel(logging.INFO)

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Refusing to bind standalone A2A demo server outside loopback.", file=sys.stderr)
        return 2

    app = create_a2a_app(
        base_url=f"http://{args.host}:{args.port}",
        manage_mcp_lifespan=True,
        data_source=args.data_source,
        mcp_store=args.mcp_store,
        mcp_url=args.mcp_url,
        sqlite_path=args.sqlite_path,
        allowed_hosts=["127.0.0.1", "localhost", "::1"],
    )
    logger.info("A2A specialist hub listening on http://%s:%s", args.host, args.port)
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="warning", access_log=False))
    asyncio.run(server.serve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
