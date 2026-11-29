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
"""A small AG-UI client for tests, and checks that a stream follows the protocol.

The client does what the browser client does: it sends RunAgentInput, reads the
event stream, and keeps the conversation and shared state up to date from the
events, re-sending them on the next run.
"""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

import httpx

FINAL = ("RUN_FINISHED", "RUN_ERROR")
# The CUSTOM event the demo's bridge sends before a tool call it had to announce itself (app/agui/bridge.py).
RESTORED_EVENT = "demo.tool_call_restored"


def apply_patch(document: Any, operations: list[dict]) -> Any:
    """Applies the JSON Patch operations this app emits (add, replace, remove). Raises if one does not apply."""
    result = copy.deepcopy(document)
    for op in operations:
        tokens = [t.replace("~1", "/").replace("~0", "~") for t in op["path"].split("/")[1:]]
        if not tokens:
            raise ValueError("Patches must not replace the whole document.")
        parent = result
        for token in tokens[:-1]:
            parent = parent[int(token)] if isinstance(parent, list) else parent[token]
        last = tokens[-1]
        if isinstance(parent, list):
            if op["op"] == "add":
                parent.insert(len(parent) if last == "-" else int(last), op["value"])
            elif op["op"] == "replace":
                parent[int(last)] = op["value"]
            elif op["op"] == "remove":
                del parent[int(last)]
            else:
                raise ValueError(f"Unsupported op {op['op']}")
        else:
            if op["op"] == "add":
                parent[last] = op["value"]
            elif op["op"] == "replace":
                if last not in parent:
                    raise KeyError(f"replace on a missing key: {op['path']}")
                parent[last] = op["value"]
            elif op["op"] == "remove":
                del parent[last]
            else:
                raise ValueError(f"Unsupported op {op['op']}")
    return result


class AguiClient:
    """One conversation thread against the server's /agent endpoint."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        token: str,
        *,
        tools: list[dict] | None = None,
        state: dict | None = None,
        context: list[dict] | None = None,
    ) -> None:
        self.http = http
        self.token = token
        self.thread_id = f"thread-{uuid.uuid4().hex[:10]}"
        self.messages: list[dict] = []
        self.tools = tools or []
        self.state: dict = state or {}
        self.context = context or []
        self.activities: dict[str, dict] = {}
        self.runs: list[list[dict]] = []
        self.restored: list[dict] = []  # tool calls the demo's bridge announced itself, over all runs

    async def run(self, text: str | None = None, *, resume: list[dict] | None = None) -> list[dict]:
        """Sends one run and returns its events. With text, a user message is added first."""
        if text is not None:
            self.messages.append({"id": f"user-{uuid.uuid4().hex[:8]}", "role": "user", "content": text})
        payload: dict[str, Any] = {
            "threadId": self.thread_id,
            "runId": f"run-{uuid.uuid4().hex[:10]}",
            "messages": self.messages,
            "tools": self.tools,
            "context": self.context,
            "state": self.state,
            "forwardedProps": {},
        }
        if resume is not None:
            payload["resume"] = resume
        known_calls = {call["id"] for message in self.messages for call in message.get("toolCalls", [])}
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "text/event-stream"}
        events: list[dict] = []
        async with self.http.stream("POST", "/agent", json=payload, headers=headers, timeout=180) as response:
            body = await response.aread()
            assert response.status_code == 200, f"{response.status_code}: {body[:500]!r}"
            for line in body.decode().splitlines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
        # Checked on every run of every test: a client can only show a result whose call it was told about.
        unannounced = unannounced_results(events, known_calls)
        assert not unannounced, f"tool results arrived for calls this client was never told about: {unannounced}"
        self.restored += [e["value"] for e in events if e["type"] == "CUSTOM" and e.get("name") == RESTORED_EVENT]
        self._apply(events)
        self.runs.append(events)
        return events

    def answer_tool(self, tool_call_id: str, result: Any) -> None:
        """Records the result of a tool the client itself ran, to be sent with the next run."""
        self.messages.append(
            {
                "id": f"tool-{uuid.uuid4().hex[:8]}",
                "role": "tool",
                "toolCallId": tool_call_id,
                "content": json.dumps(result),
            }
        )

    def _apply(self, events: list[dict]) -> None:
        for event in events:
            kind = event["type"]
            if kind == "TEXT_MESSAGE_START":
                self.messages.append({"id": event["messageId"], "role": "assistant", "content": ""})
            elif kind == "TEXT_MESSAGE_CONTENT":
                self._message(event["messageId"])["content"] += event["delta"]
            elif kind == "TOOL_CALL_START":
                call = {
                    "id": event["toolCallId"],
                    "type": "function",
                    "function": {"name": event["toolCallName"], "arguments": ""},
                }
                parent = event.get("parentMessageId")
                target = self._message(parent, missing_ok=True) if parent else None
                if target is None:
                    target = {"id": parent or f"assistant-{event['toolCallId']}", "role": "assistant"}
                    self.messages.append(target)
                target.setdefault("toolCalls", []).append(call)
            elif kind == "TOOL_CALL_ARGS":
                self._tool_call(event["toolCallId"])["function"]["arguments"] += event["delta"]
            elif kind == "TOOL_CALL_RESULT":
                self.messages.append(
                    {
                        "id": event["messageId"],
                        "role": "tool",
                        "toolCallId": event["toolCallId"],
                        "content": event["content"],
                    }
                )
            elif kind == "STATE_SNAPSHOT":
                self.state = event["snapshot"]
            elif kind == "STATE_DELTA":
                self.state = apply_patch(self.state, event["delta"])
            elif kind == "ACTIVITY_SNAPSHOT":
                self.activities[event["messageId"]] = {
                    "type": event["activityType"],
                    "content": copy.deepcopy(event["content"]),
                }
            elif kind == "ACTIVITY_DELTA":
                activity = self.activities[event["messageId"]]
                activity["content"] = apply_patch(activity["content"], event["patch"])

    def _message(self, message_id: str, *, missing_ok: bool = False) -> dict | None:
        for message in self.messages:
            if message["id"] == message_id:
                return message
        if missing_ok:
            return None
        raise KeyError(message_id)

    def _tool_call(self, tool_call_id: str) -> dict:
        for message in self.messages:
            for call in message.get("toolCalls", []):
                if call["id"] == tool_call_id:
                    return call
        raise KeyError(tool_call_id)


def unannounced_results(events: list[dict], known_call_ids: set[str]) -> list[str]:
    """Ids of results that arrive for a call this run did not start and the client did not already have."""
    announced = set(known_call_ids)
    missing = []
    for event in events:
        if event["type"] == "TOOL_CALL_START":
            announced.add(event["toolCallId"])
        elif event["type"] == "TOOL_CALL_RESULT" and event["toolCallId"] not in announced:
            missing.append(event["toolCallId"])
    return missing


def of_type(events: list[dict], kind: str) -> list[dict]:
    return [e for e in events if e["type"] == kind]


def tool_calls(events: list[dict]) -> list[dict]:
    """Each tool call in a run: id, name, parsed arguments and result (None if none arrived in this run)."""
    calls: dict[str, dict] = {}
    for event in events:
        kind = event["type"]
        if kind == "TOOL_CALL_START":
            calls[event["toolCallId"]] = {
                "id": event["toolCallId"],
                "name": event["toolCallName"],
                "raw_args": "",
                "result": None,
            }
        elif kind == "TOOL_CALL_ARGS" and event["toolCallId"] in calls:
            calls[event["toolCallId"]]["raw_args"] += event["delta"]
        elif kind == "TOOL_CALL_RESULT" and event["toolCallId"] in calls:
            calls[event["toolCallId"]]["result"] = json.loads(event["content"])
    for call in calls.values():
        call["args"] = json.loads(call.pop("raw_args") or "{}")
    return list(calls.values())


def check_stream(events: list[dict]) -> None:
    """Asserts the ordering rules of the AG-UI specification that apply to one run."""
    kinds = [e["type"] for e in events]
    assert kinds, "the stream was empty"
    assert kinds[0] in ("RUN_STARTED", "RUN_ERROR"), f"a stream must open with RUN_STARTED or RUN_ERROR, got {kinds[0]}"
    assert kinds[-1] in FINAL, f"a run must end with RUN_FINISHED or RUN_ERROR, got {kinds[-1]}"
    assert kinds.count("RUN_STARTED") <= 1, "one run per request"
    assert sum(kinds.count(k) for k in FINAL) == 1, "exactly one final event"

    open_text: set[str] = set()
    closed_text: set[str] = set()
    open_tools: set[str] = set()
    closed_tools: set[str] = set()
    open_steps: list[str] = []
    open_reasoning = 0
    activities: dict[str, Any] = {}
    for event in events:
        kind = event["type"]
        if kind == "TEXT_MESSAGE_START":
            assert event["messageId"] not in open_text | closed_text, "a message id is started once"
            open_text.add(event["messageId"])
        elif kind == "TEXT_MESSAGE_CONTENT":
            assert event["messageId"] in open_text, "content only for an open message"
            assert event["delta"], "content deltas are not empty"
        elif kind == "TEXT_MESSAGE_END":
            assert event["messageId"] in open_text, "end only for an open message"
            open_text.remove(event["messageId"])
            closed_text.add(event["messageId"])
        elif kind == "TOOL_CALL_START":
            assert event["toolCallId"] not in open_tools | closed_tools, "a tool call id is started once"
            open_tools.add(event["toolCallId"])
        elif kind == "TOOL_CALL_ARGS":
            assert event["toolCallId"] in open_tools, "args only for an open tool call"
        elif kind == "TOOL_CALL_END":
            assert event["toolCallId"] in open_tools, "end only for an open tool call"
            open_tools.remove(event["toolCallId"])
            closed_tools.add(event["toolCallId"])
        elif kind == "STEP_STARTED":
            assert event["stepName"] not in open_steps, "a step name that is open must not be opened again"
            open_steps.append(event["stepName"])
        elif kind == "STEP_FINISHED":
            assert event["stepName"] in open_steps, "a step must be open to be finished"
            open_steps.remove(event["stepName"])
        elif kind == "REASONING_START":
            open_reasoning += 1
        elif kind == "REASONING_END":
            open_reasoning -= 1
            assert open_reasoning >= 0
        elif kind == "ACTIVITY_SNAPSHOT":
            assert isinstance(event["content"], dict), "activity content is an object"
            activities[event["messageId"]] = copy.deepcopy(event["content"])
        elif kind == "ACTIVITY_DELTA":
            assert event["messageId"] in activities, "a delta needs a snapshot first"
            activities[event["messageId"]] = apply_patch(activities[event["messageId"]], event["patch"])
            assert isinstance(activities[event["messageId"]], dict)
        elif kind == "CUSTOM":
            assert event["name"] and "value" in event, "custom events carry a name and a value"
        elif kind == "RUN_FINISHED":
            assert not open_text, f"text messages still open at RUN_FINISHED: {open_text}"
            assert not open_tools, f"tool calls still open at RUN_FINISHED: {open_tools}"
            assert not open_steps, f"steps still open at RUN_FINISHED: {open_steps}"
            assert open_reasoning == 0, "reasoning still open at RUN_FINISHED"

    for call in tool_calls(events):
        assert isinstance(call["args"], dict), "tool arguments are a JSON object"


def events_between_end_and_result(events: list[dict], tool_call_id: str) -> list[dict]:
    """The events that arrived after a call's TOOL_CALL_END and before its TOOL_CALL_RESULT."""
    kinds = [(e["type"], e.get("toolCallId")) for e in events]
    start = kinds.index(("TOOL_CALL_END", tool_call_id))
    stop = kinds.index(("TOOL_CALL_RESULT", tool_call_id))
    assert start < stop
    return events[start + 1 : stop]
