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
"""Pydantic models for the Agent2Agent (A2A) JSON-RPC 2.0 + SSE protocol."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from . import A2A_PROTOCOL_VERSION

TaskState = Literal["submitted", "working", "input-required", "completed", "canceled", "failed"]
TERMINAL_STATES: frozenset[str] = frozenset({"completed", "canceled", "failed"})


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class TextPart(BaseModel):
    kind: Literal["text"] = "text"
    text: str


class DataPart(BaseModel):
    kind: Literal["data"] = "data"
    data: dict[str, Any]


Part = Annotated[TextPart | DataPart, Field(discriminator="kind")]


class A2AMessage(BaseModel):
    kind: Literal["message"] = "message"
    messageId: str = Field(default_factory=lambda: f"msg-{uuid.uuid4().hex[:12]}")
    role: Literal["user", "agent"]
    parts: list[Part]
    taskId: str | None = None
    contextId: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskStatus(BaseModel):
    state: TaskState
    message: A2AMessage | None = None
    timestamp: str = Field(default_factory=utc_now_iso)


class Artifact(BaseModel):
    artifactId: str = Field(default_factory=lambda: f"art-{uuid.uuid4().hex[:10]}")
    name: str
    description: str | None = None
    parts: list[Part]
    metadata: dict[str, Any] = Field(default_factory=dict)


class Task(BaseModel):
    kind: Literal["task"] = "task"
    id: str
    contextId: str
    status: TaskStatus
    history: list[TaskStatus] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskStatusUpdateEvent(BaseModel):
    kind: Literal["status-update"] = "status-update"
    taskId: str
    contextId: str
    status: TaskStatus
    final: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskArtifactUpdateEvent(BaseModel):
    kind: Literal["artifact-update"] = "artifact-update"
    taskId: str
    contextId: str
    artifact: Artifact
    append: bool = False
    lastChunk: bool = True


class AgentSkill(BaseModel):
    id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)
    inputModes: list[str] = Field(default_factory=lambda: ["application/json", "text/plain"])
    outputModes: list[str] = Field(default_factory=lambda: ["application/json", "text/plain"])


class AgentCapabilities(BaseModel):
    streaming: bool = True
    pushNotifications: bool = False
    stateTransitionHistory: bool = True


class AgentProvider(BaseModel):
    organization: str = "Health Companion Reference Demo"
    url: str = "https://github.com/johnod-lab/ag-ui-health-agent-demo-"


class AgentCard(BaseModel):
    agentId: str
    name: str
    description: str
    url: str
    version: str = "0.3.0"
    protocolVersion: str = A2A_PROTOCOL_VERSION
    capabilities: AgentCapabilities = Field(default_factory=AgentCapabilities)
    defaultInputModes: list[str] = Field(default_factory=lambda: ["application/json", "text/plain"])
    defaultOutputModes: list[str] = Field(default_factory=lambda: ["application/json", "text/plain"])
    skills: list[AgentSkill]
    provider: AgentProvider = Field(default_factory=AgentProvider)
    metadata: dict[str, Any] = Field(default_factory=dict)


class JsonRpcRequest(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class JsonRpcError(BaseModel):
    code: int
    message: str
    data: Any = None


class JsonRpcResponse(BaseModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int | None = None
    result: Any = None
    error: JsonRpcError | None = None


def agent_text_message(text: str, *, task_id: str, context_id: str) -> A2AMessage:
    return A2AMessage(role="agent", parts=[TextPart(text=text)], taskId=task_id, contextId=context_id)


def sanitize_json_value(value: Any) -> Any:
    """Converts arbitrary Python structures (such as untrusted browser state) into strict RFC 8259 JSON values.

    Non-finite floats (NaN, +/-Infinity) are rejected by strict JSON-RPC encoders (`allow_nan=False`),
    so they are normalized to None before crossing an A2A wire boundary.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_json_value(item) for item in value]
    return str(value)


def user_data_message(
    data: dict[str, Any],
    *,
    summary: str | None = None,
    task_id: str | None = None,
    context_id: str | None = None,
) -> A2AMessage:
    clean_data = sanitize_json_value(data)
    parts: list[Part] = [DataPart(data=clean_data)]
    if summary:
        parts.insert(0, TextPart(text=summary))
    return A2AMessage(role="user", parts=parts, taskId=task_id, contextId=context_id)


def extract_data_part(message: A2AMessage) -> dict[str, Any]:
    for part in message.parts:
        if isinstance(part, DataPart):
            return part.data
    raise ValueError("A2A message must carry a structured DataPart payload.")


def data_artifact(name: str, data: dict[str, Any], *, description: str | None = None) -> Artifact:
    return Artifact(name=name, description=description, parts=[DataPart(data=data)])
