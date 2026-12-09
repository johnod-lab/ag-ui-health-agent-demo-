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
"""Managed async A2A client supporting embedded ASGI and standalone HTTP + SSE servers.

Discovers specialist Agent Cards at `/.well-known/agent-card.json`, streams
JSON-RPC 2.0 `message/stream` SSE events, tracks cross-protocol `toolCallId -> taskId`
mappings for stateful `input-required` approval interrupts, and cancels abandoned
remote tasks via `tasks/cancel`.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from . import (
    A2A_MODES,
    A2A_PROTOCOL_VERSION,
    DEFAULT_A2A_MODE,
    SPECIALIST_IDS,
    SPECIALIST_LABELS,
)
from .protocol import AgentCard, Task, TaskStatusUpdateEvent, user_data_message
from .server import create_a2a_app


def resolve_a2a_mode(value: str | None = None, *, a2a_url: str | None = None) -> str:
    """Returns active A2A delegation mode: 'embedded' (default), 'http', or 'off'."""
    if value is None and (a2a_url or os.environ.get("HEALTH_A2A_URL")):
        return "http"
    chosen = (value if value is not None else os.environ.get("HEALTH_DEMO_A2A_MODE") or DEFAULT_A2A_MODE).strip().lower()
    if chosen not in A2A_MODES:
        raise ValueError(f"Unknown A2A mode {chosen!r}. Choose one of: {', '.join(A2A_MODES)}.")
    return chosen


@dataclass(frozen=True)
class PendingA2ATask:
    """Correlates an open AG-UI approval interrupt with its remote A2A input-required task."""

    agent_id: str
    agent_name: str
    skill: str
    task_id: str
    context_id: str


@dataclass(frozen=True)
class A2AHandoffResult:
    """Observed result and wire trace of one specialist A2A streaming invocation."""

    agent_id: str
    agent_name: str
    skill: str
    task_id: str
    context_id: str
    state: str
    status_history: list[str]
    artifacts: dict[str, dict[str, Any]]
    latency_ms: float
    transport: str
    protocol: str = f"A2A/{A2A_PROTOCOL_VERSION}"

    def handoff_event_payload(self, *, tool: str, phase: str, tool_call_id: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "tool": tool,
            "agentId": self.agent_id,
            "agentName": self.agent_name,
            "skill": self.skill,
            "protocol": self.protocol,
            "transport": self.transport,
            "taskId": self.task_id,
            "contextId": self.context_id,
            "a2aState": self.state,
            "statusHistory": list(self.status_history),
            "phase": phase,
            "latencyMs": round(self.latency_ms, 2),
        }
        if tool_call_id:
            payload["toolCallId"] = tool_call_id
        return payload


class HealthA2AClient:
    """Persistent async A2A client speaking JSON-RPC 2.0 + SSE to the three specialist agents."""

    def __init__(
        self,
        *,
        mode: str = DEFAULT_A2A_MODE,
        a2a_url: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.a2a_url = (a2a_url or "").strip().rstrip("/") or None
        self.mode = resolve_a2a_mode(mode, a2a_url=self.a2a_url)
        if self.mode == "http" and not self.a2a_url:
            raise ValueError("A2A mode 'http' requires --a2a-url or HEALTH_A2A_URL.")
        self.transport = "a2a-http-sse" if self.mode == "http" else "a2a-asgi-sse"
        self.timeout_seconds = float(timeout_seconds)

        self._app = create_a2a_app(base_url="http://a2a.local") if self.mode == "embedded" else None
        self._http: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._cards: dict[str, AgentCard] = {}
        self._skill_to_agent: dict[str, str] = {}
        self._pending_by_call: dict[str, PendingA2ATask] = {}
        self._pending_by_key: dict[str, PendingA2ATask] = {}

    def _base_url(self) -> str:
        return self.a2a_url if self.a2a_url else "http://a2a.local"

    async def _client(self) -> httpx.AsyncClient:
        running_loop = asyncio.get_running_loop()
        if self._http is not None and not self._http.is_closed and self._loop is running_loop:
            return self._http
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._loop = running_loop
        if self._app is not None:
            self._http = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self._app),
                base_url=self._base_url(),
                timeout=self.timeout_seconds,
            )
        else:
            self._http = httpx.AsyncClient(
                base_url=self._base_url(),
                timeout=self.timeout_seconds,
            )
        return self._http

    async def discover_agents(self, *, force: bool = False) -> list[AgentCard]:
        """Fetches and validates every specialist's `/.well-known/agent-card.json`."""
        if self._cards and not force:
            return list(self._cards.values())
        http = await self._client()
        cards: dict[str, AgentCard] = {}
        skill_map: dict[str, str] = {}
        for agent_id in SPECIALIST_IDS:
            resp = await http.get(f"/a2a/{agent_id}/.well-known/agent-card.json")
            resp.raise_for_status()
            card = AgentCard.model_validate(resp.json())
            if not card.capabilities.streaming:
                raise RuntimeError(f"A2A specialist {agent_id!r} does not advertise streaming capability.")
            cards[card.agentId] = card
            for skill in card.skills:
                skill_map[skill.id] = card.agentId
        self._cards = cards
        self._skill_to_agent = skill_map
        return list(self._cards.values())

    def cached_cards(self) -> list[AgentCard]:
        return list(self._cards.values())

    def remember_pending_task(
        self,
        pending: PendingA2ATask,
        *,
        tool_call_id: str | None = None,
        entity_key: str | None = None,
    ) -> None:
        if tool_call_id:
            self._pending_by_call[tool_call_id] = pending
        if entity_key:
            self._pending_by_key[entity_key] = pending

    def pop_pending_task(
        self,
        *,
        tool_call_id: str | None = None,
        entity_key: str | None = None,
    ) -> PendingA2ATask | None:
        pending = self._pending_by_call.pop(tool_call_id, None) if tool_call_id else None
        if pending is None and entity_key:
            pending = self._pending_by_key.pop(entity_key, None)
        elif pending is not None and entity_key:
            self._pending_by_key.pop(entity_key, None)
        return pending

    async def stream_skill(
        self,
        skill: str,
        arguments: dict[str, Any],
        *,
        agent_id: str | None = None,
        action: str = "execute",
        task_id: str | None = None,
        context_id: str | None = None,
        on_status: Callable[[TaskStatusUpdateEvent], None] | None = None,
    ) -> A2AHandoffResult:
        """Invokes a specialist skill over A2A JSON-RPC 2.0 `message/stream` (SSE)."""
        await self.discover_agents()
        resolved_agent_id = agent_id or self._skill_to_agent.get(skill)
        if not resolved_agent_id or resolved_agent_id not in self._cards:
            raise ValueError(f"No discovered A2A specialist advertises skill {skill!r}.")
        card = self._cards[resolved_agent_id]
        if skill not in {s.id for s in card.skills}:
            raise ValueError(f"Discovered card for {resolved_agent_id!r} does not advertise skill {skill!r}.")

        message = user_data_message(
            {"skill": skill, "action": action, "arguments": arguments},
            summary=f"Delegate {skill} ({action})",
            task_id=task_id,
            context_id=context_id,
        )
        rpc_body = {
            "jsonrpc": "2.0",
            "id": f"rpc-{uuid.uuid4().hex[:10]}",
            "method": "message/stream",
            "params": {"message": message.model_dump(exclude_none=True)},
        }

        http = await self._client()
        started = time.perf_counter()
        status_history: list[str] = []
        artifacts: dict[str, dict[str, Any]] = {}
        observed_task_id = task_id or ""
        observed_context_id = context_id or ""
        last_state = "submitted"

        async with http.stream(
            "POST",
            f"/a2a/{resolved_agent_id}",
            json=rpc_body,
            headers={"Accept": "text/event-stream"},
        ) as response:
            response.raise_for_status()
            async for raw_line in response.aiter_lines():
                line = raw_line.strip()
                if not line.startswith("data:"):
                    continue
                frame = json.loads(line[5:].strip())
                if frame.get("error"):
                    err = frame["error"]
                    raise RuntimeError(f"A2A specialist {resolved_agent_id} error ({err.get('code')}): {err.get('message')}")
                result = frame.get("result")
                if not isinstance(result, dict):
                    continue
                kind = result.get("kind")
                if kind == "status-update":
                    evt = TaskStatusUpdateEvent.model_validate(result)
                    observed_task_id = evt.taskId
                    observed_context_id = evt.contextId
                    last_state = evt.status.state
                    status_history.append(evt.status.state)
                    if on_status is not None:
                        on_status(evt)
                elif kind == "artifact-update":
                    observed_task_id = str(result.get("taskId") or observed_task_id)
                    observed_context_id = str(result.get("contextId") or observed_context_id)
                    artifact = result.get("artifact") or {}
                    name = str(artifact.get("name") or "result")
                    for part in artifact.get("parts") or []:
                        if isinstance(part, dict) and part.get("kind") == "data" and isinstance(part.get("data"), dict):
                            artifacts[name] = part["data"]

        latency_ms = (time.perf_counter() - started) * 1000.0
        return A2AHandoffResult(
            agent_id=resolved_agent_id,
            agent_name=SPECIALIST_LABELS.get(resolved_agent_id, card.name),
            skill=skill,
            task_id=observed_task_id,
            context_id=observed_context_id,
            state=last_state,
            status_history=status_history,
            artifacts=artifacts,
            latency_ms=latency_ms,
            transport=self.transport,
        )

    async def get_task(self, agent_id: str, task_id: str) -> Task:
        """Fetches the live Task snapshot and full status history via A2A `tasks/get`."""
        http = await self._client()
        rpc_body = {
            "jsonrpc": "2.0",
            "id": f"rpc-{uuid.uuid4().hex[:10]}",
            "method": "tasks/get",
            "params": {"id": task_id},
        }
        resp = await http.post(f"/a2a/{agent_id}", json=rpc_body)
        resp.raise_for_status()
        body = resp.json()
        if body.get("error"):
            raise RuntimeError(f"A2A tasks/get error: {body['error']}")
        return Task.model_validate(body["result"])

    async def cancel_task(self, agent_id: str, task_id: str) -> Task:
        """Cancels an open A2A task (for example an abandoned input-required approval)."""
        http = await self._client()
        rpc_body = {
            "jsonrpc": "2.0",
            "id": f"rpc-{uuid.uuid4().hex[:10]}",
            "method": "tasks/cancel",
            "params": {"id": task_id},
        }
        resp = await http.post(f"/a2a/{agent_id}", json=rpc_body)
        resp.raise_for_status()
        body = resp.json()
        if body.get("error"):
            raise RuntimeError(f"A2A tasks/cancel error: {body['error']}")
        return Task.model_validate(body["result"])

    async def close(self) -> None:
        self._pending_by_call.clear()
        self._pending_by_key.clear()
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._http = None


# --- Active runtime registry (shared by ADK tools, Antigravity tools & /api/a2a/agents) ---

_active_mode: str = DEFAULT_A2A_MODE
_active_client: HealthA2AClient | None = None


def active_a2a_mode() -> str:
    return _active_mode


def active_client() -> HealthA2AClient | None:
    return _active_client


def configure_runtime(
    *,
    mode: str | None = None,
    client: HealthA2AClient | None = None,
) -> None:
    """Configures whether specialist tools delegate via A2A ('embedded'/'http') or run directly ('off')."""
    global _active_mode, _active_client
    _active_mode = resolve_a2a_mode(mode)
    _active_client = client


def ensure_client() -> HealthA2AClient:
    """Returns the active A2A client, lazily creating a default embedded client if none was registered."""
    global _active_client
    if _active_client is None:
        a2a_url = os.environ.get("HEALTH_A2A_URL") or None
        _active_client = HealthA2AClient(
            mode=resolve_a2a_mode(_active_mode, a2a_url=a2a_url),
            a2a_url=a2a_url,
        )
    return _active_client


async def close_active_client() -> None:
    """Closes the currently active A2A client if one is running."""
    global _active_client
    if _active_client is not None:
        client = _active_client
        _active_client = None
        await client.close()
