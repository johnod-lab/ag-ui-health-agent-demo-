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
"""Unit and loopback-HTTP tests for Episode 3: AG-UI + A2A multi-agent handoffs & approvals.

No model calls are made here. Every A2A Agent Card, JSON-RPC 2.0 SSE stream,
stateful `input-required` approval task, cancellation, and MCP-backed specialist
read runs against the real FastAPI A2A server and real SQLite FHIR store.
"""

from __future__ import annotations

import asyncio
import math
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from ag_ui_antigravity import UIBridge
from ag_ui_antigravity.ui_bridge import _CURRENT_BRIDGE, _CURRENT_TOOL_CALL_ID
from fastapi.testclient import TestClient
from google.adk.agents.invocation_context import InvocationContext
from google.adk.sessions import InMemorySessionService
from google.adk.tools import ToolContext
from google.adk.tools.tool_confirmation import ToolConfirmation

from app import antigravity_agent as ag
from app import security, server, tools
from app.a2a import (
    A2A_HANDOFF_EVENT,
    CARDIO_MEDICATION_AGENT,
    CARE_PLAN_COACH_AGENT,
    SLEEP_RECOVERY_AGENT,
    SPECIALIST_IDS,
)
from app.a2a import client as a2a_client
from app.a2a import protocol as a2a_protocol
from app.a2a import server as a2a_server
from app.agent import root_agent
from app.agui import side_channel
from app.health import analysis
from app.mcp import MCP_PROVENANCE_EVENT


async def _adk_context(
    state: dict | None = None, *, call_id: str = "call-a2a-1", confirmation: ToolConfirmation | None = None
) -> ToolContext:
    service = InMemorySessionService()
    session = await service.create_session(app_name="app", user_id="test-user", state=state or {})
    invocation = InvocationContext(session_service=service, invocation_id="inv-a2a", agent=root_agent, session=session)
    return ToolContext(invocation, function_call_id=call_id, tool_confirmation=confirmation)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# --- Agent Card discovery & JSON-RPC 2.0 wire compliance ---------------------


def test_a2a_server_exposes_well_known_agent_cards_for_all_three_specialists():
    app = a2a_server.create_a2a_app(base_url="http://127.0.0.1:8770")
    with TestClient(app, base_url="http://127.0.0.1:8770") as client:
        root_card = client.get("/.well-known/agent-card.json")
        assert root_card.status_code == 200
        root_body = root_card.json()
        assert root_body["protocolVersion"] == "0.3.0"
        assert len(root_body["metadata"]["specialists"]) == 3

        listed = client.get("/a2a/agents")
        assert listed.status_code == 200
        ids = [card["agentId"] for card in listed.json()["agents"]]
        assert ids == list(SPECIALIST_IDS)

        for agent_id in SPECIALIST_IDS:
            card_resp = client.get(f"/a2a/{agent_id}/.well-known/agent-card.json")
            alias_resp = client.get(f"/a2a/{agent_id}/.well-known/agent.json")
            assert card_resp.status_code == 200 and alias_resp.status_code == 200
            card = a2a_protocol.AgentCard.model_validate(card_resp.json())
            assert card.agentId == agent_id
            assert card.capabilities.streaming is True
            assert card.capabilities.stateTransitionHistory is True
            assert card.metadata["syntheticOnly"] is True
            assert card.metadata["nonMedicalDemo"] is True
            assert len(card.skills) >= 3

        assert client.get("/a2a/does-not-exist/.well-known/agent-card.json").status_code == 404


def test_a2a_jsonrpc_error_codes_for_malformed_unknown_method_and_missing_task():
    app = a2a_server.create_a2a_app()
    with TestClient(app) as client:
        malformed = client.post(
            f"/a2a/{SLEEP_RECOVERY_AGENT}",
            content="{not json",
            headers={"Content-Type": "application/json"},
        )
        assert malformed.json()["error"]["code"] == -32700

        bad_method = client.post(
            f"/a2a/{SLEEP_RECOVERY_AGENT}",
            json={"jsonrpc": "2.0", "id": 1, "method": "tasks/unknown", "params": {}},
        )
        assert bad_method.json()["error"]["code"] == -32601

        missing_task = client.post(
            f"/a2a/{CARE_PLAN_COACH_AGENT}",
            json={"jsonrpc": "2.0", "id": 2, "method": "tasks/get", "params": {"id": "task-missing"}},
        )
        assert missing_task.json()["error"]["code"] == -32001

        bad_skill = client.post(
            f"/a2a/{SLEEP_RECOVERY_AGENT}",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "message/send",
                "params": {
                    "message": {
                        "role": "user",
                        "parts": [{"kind": "data", "data": {"skill": "prescribe_drug", "arguments": {}}}],
                    }
                },
            },
        )
        assert bad_skill.json()["error"]["code"] == -32602


async def test_a2a_client_discovers_cards_and_streams_domain_checks_matching_analysis():
    client = a2a_client.HealthA2AClient(mode="embedded")
    try:
        cards = await client.discover_agents()
        assert [c.agentId for c in cards] == list(SPECIALIST_IDS)

        seen_states: list[str] = []
        handoff = await client.stream_skill(
            "check_heart_domain",
            {"domain": "heart", "days": 30},
            on_status=lambda evt: seen_states.append(evt.status.state),
        )
        assert handoff.agent_id == CARDIO_MEDICATION_AGENT
        assert handoff.state == "completed"
        assert handoff.status_history == ["submitted", "working", "completed"]
        assert seen_states == ["submitted", "working", "completed"]
        assert handoff.artifacts["result"] == analysis.check_domain("heart", 30)
        assert handoff.artifacts["mcp_provenance"]["readOnly"] is True

        persisted = await client.get_task(CARDIO_MEDICATION_AGENT, handoff.task_id)
        assert persisted.id == handoff.task_id
        assert [entry.state for entry in persisted.history] == ["submitted", "working", "completed"]
    finally:
        await client.close()


async def test_a2a_message_send_returns_completed_task_and_cannot_cancel_terminal_task():
    app = a2a_server.create_a2a_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://a2a.local") as http:
        send_resp = await http.post(
            f"/a2a/{CARDIO_MEDICATION_AGENT}",
            json={
                "jsonrpc": "2.0",
                "id": "req-1",
                "method": "message/send",
                "params": {
                    "message": {
                        "role": "user",
                        "parts": [
                            {
                                "kind": "data",
                                "data": {"skill": "medication_adherence_review", "arguments": {"days": 28}},
                            }
                        ],
                    }
                },
            },
        )
        task = a2a_protocol.Task.model_validate(send_resp.json()["result"])
        assert task.status.state == "completed"
        assert [s.state for s in task.history] == ["submitted", "working", "completed"]

        cancel_resp = await http.post(
            f"/a2a/{CARDIO_MEDICATION_AGENT}",
            json={"jsonrpc": "2.0", "id": "req-2", "method": "tasks/cancel", "params": {"id": task.id}},
        )
        assert cancel_resp.json()["error"]["code"] == -32002


# --- Cross-protocol A2A input-required <-> AG-UI interrupt round trips -------


async def test_adk_goal_approval_bridges_a2a_input_required_and_resumes_same_task_id():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    side_channel.bind(channel)
    prev_mode = a2a_client.active_a2a_mode()
    prev_client = a2a_client.active_client()
    client = a2a_client.HealthA2AClient(mode="embedded")
    try:
        a2a_client.configure_runtime(mode="embedded", client=client)

        # Phase 1: proposal -> A2A enters `input-required`, ADK requests confirmation.
        asking = await _adk_context(call_id="call-goal-xproto")
        first = await tools.update_goal("steps", 9000, asking)
        channel.release("call-goal-xproto")
        assert first["status"] == "awaiting_approval"
        assert "goals" not in asking.actions.state_delta

        phase1_events = []
        while not out.empty():
            phase1_events.append(out.get_nowait())
        assert [e.name for e in phase1_events] == [A2A_HANDOFF_EVENT]
        h1 = phase1_events[0].value
        assert (h1["agentId"], h1["skill"], h1["a2aState"], h1["phase"]) == (
            CARE_PLAN_COACH_AGENT,
            "propose_goal_change",
            "input-required",
            "input_required",
        )
        assert h1["statusHistory"] == ["submitted", "working", "input-required"]

        # Verify the remote A2A specialist actually parked the task in `input-required`.
        parked = await client.get_task(CARE_PLAN_COACH_AGENT, h1["taskId"])
        assert parked.status.state == "input-required"

        # Phase 2: user edits 9,000 -> 8,500 and approves -> resumes the EXACT same A2A taskId!
        approved = await _adk_context(
            call_id="call-goal-xproto",
            confirmation=ToolConfirmation(confirmed=True, payload={"target": 8500}),
        )
        second = await tools.update_goal("steps", 9000, approved)
        channel.release("call-goal-xproto")
        assert (second["status"], second["target"], second["adjusted_by_user"]) == ("updated", 8500, True)
        assert approved.actions.state_delta["goals"]["steps"] == 8500

        phase2_events = []
        while not out.empty():
            phase2_events.append(out.get_nowait())
        assert [e.name for e in phase2_events] == [A2A_HANDOFF_EVENT]
        h2 = phase2_events[0].value
        assert h2["taskId"] == h1["taskId"] and h2["contextId"] == h1["contextId"]
        assert (h2["a2aState"], h2["phase"]) == ("completed", "resumed")
        assert h2["statusHistory"] == ["working", "completed"]

        # Remote specialist's TaskStore now records the full 5-step cross-protocol history.
        finished = await client.get_task(CARE_PLAN_COACH_AGENT, h1["taskId"])
        assert [entry.state for entry in finished.history] == [
            "submitted",
            "working",
            "input-required",
            "working",
            "completed",
        ]

        # Double-resuming a completed task is rejected by the specialist.
        with pytest.raises(RuntimeError, match="-32002"):
            await client.stream_skill(
                "propose_goal_change",
                {"goal": "steps", "target": 9000, "confirmed": True},
                agent_id=CARE_PLAN_COACH_AGENT,
                action="resolve",
                task_id=h1["taskId"],
                context_id=h1["contextId"],
            )
    finally:
        await client.close()
        a2a_client.configure_runtime(mode=prev_mode, client=prev_client)
        side_channel.bind(None)


async def test_adk_decline_transitions_remote_a2a_task_to_canceled():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    side_channel.bind(channel)
    prev_mode = a2a_client.active_a2a_mode()
    prev_client = a2a_client.active_client()
    client = a2a_client.HealthA2AClient(mode="embedded")
    try:
        a2a_client.configure_runtime(mode="embedded", client=client)
        asking = await _adk_context(call_id="call-decline-1")
        assert (await tools.add_reminder("Take pill", "08:00", "daily", asking))["status"] == "awaiting_approval"
        channel.release("call-decline-1")
        h1 = out.get_nowait().value
        assert h1["a2aState"] == "input-required"

        declined = await _adk_context(call_id="call-decline-1", confirmation=ToolConfirmation(confirmed=False))
        res = await tools.add_reminder("Take pill", "08:00", "daily", declined)
        channel.release("call-decline-1")
        assert res["status"] == "declined"
        assert "reminders" not in declined.actions.state_delta

        h2 = out.get_nowait().value
        assert h2["taskId"] == h1["taskId"] and h2["a2aState"] == "canceled"
        final_task = await client.get_task(CARE_PLAN_COACH_AGENT, h1["taskId"])
        assert [s.state for s in final_task.history] == [
            "submitted",
            "working",
            "input-required",
            "working",
            "canceled",
        ]
    finally:
        await client.close()
        a2a_client.configure_runtime(mode=prev_mode, client=prev_client)
        side_channel.bind(None)


async def test_antigravity_abandon_cancels_remote_a2a_input_required_task():
    prev_mode = a2a_client.active_a2a_mode()
    prev_client = a2a_client.active_client()
    client = a2a_client.HealthA2AClient(mode="embedded")
    bridge = UIBridge()
    bridge.adopt_client_state({})
    b_tok = _CURRENT_BRIDGE.set(bridge)
    c_tok = _CURRENT_TOOL_CALL_ID.set("call-ag-abandon")
    try:
        a2a_client.configure_runtime(mode="embedded", client=client)
        task = asyncio.create_task(ag.add_reminder("Take pill", "08:00", "daily"))
        while not bridge.pending_interrupts():
            await asyncio.sleep(0.005)
        bridge.abandon_pending()
        result = await task
        assert result["status"] == "abandoned"

        events = bridge.drain()
        handoffs = [e.value for e in events if e.type.value == "CUSTOM" and e.name == A2A_HANDOFF_EVENT]
        assert len(handoffs) == 2
        assert handoffs[0]["a2aState"] == "input-required"
        assert handoffs[1]["taskId"] == handoffs[0]["taskId"]
        assert handoffs[1]["a2aState"] == "canceled" and handoffs[1]["phase"] == "canceled"

        remote = await client.get_task(CARE_PLAN_COACH_AGENT, handoffs[0]["taskId"])
        assert remote.status.state == "canceled"
        assert [s.state for s in remote.history] == ["submitted", "working", "input-required", "canceled"]
    finally:
        _CURRENT_TOOL_CALL_ID.reset(c_tok)
        _CURRENT_BRIDGE.reset(b_tok)
        await client.close()
        a2a_client.configure_runtime(mode=prev_mode, client=prev_client)


async def test_tampered_browser_edit_fails_inside_a2a_specialist_without_mutating_state():
    prev_mode = a2a_client.active_a2a_mode()
    prev_client = a2a_client.active_client()
    client = a2a_client.HealthA2AClient(mode="embedded")
    try:
        a2a_client.configure_runtime(mode="embedded", client=client)
        asking = await _adk_context(call_id="call-tamper")
        await tools.update_goal("steps", 9000, asking)
        tampered = await _adk_context(
            call_id="call-tamper",
            confirmation=ToolConfirmation(confirmed=True, payload={"target": 99_999}),
        )
        res = await tools.update_goal("steps", 9000, tampered)
        assert res["status"] == "error" and "Nothing was changed" in res["error"]
        assert "goals" not in tampered.actions.state_delta
    finally:
        await client.close()
        a2a_client.configure_runtime(mode=prev_mode, client=prev_client)


# --- JSON sanitization & least-privilege state scoping -----------------------


def test_sanitize_json_value_replaces_non_finite_floats():
    dirty = {"revision": float("inf"), "neg": float("-inf"), "nan": math.nan, "ok": 42, "nested": [1.5, float("inf")]}
    clean = a2a_protocol.sanitize_json_value(dirty)
    assert clean == {"revision": None, "neg": None, "nan": None, "ok": 42, "nested": [1.5, None]}


def test_state_slice_strips_internal_adk_keys_before_a2a_forwarding():
    raw_state = {
        "goals": {"steps": 8000},
        "plan": {"revision": 1},
        "_ag_ui_thread_id": "thread-secret",
        "_ag_ui_context": [{"description": "Chart", "value": "Sleep"}],
    }
    assert tools._state_slice(raw_state, "goals") == {"goals": {"steps": 8000}}
    assert tools._state_slice(raw_state, "reminders") == {}


# --- Real loopback TCP HTTP + SSE standalone A2A server test -----------------


async def test_standalone_http_a2a_server_works_over_real_loopback_tcp():
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    a2a_app = a2a_server.create_a2a_app(
        base_url=base_url,
        allowed_hosts=["127.0.0.1", "localhost"],
    )
    uv_server = uvicorn.Server(uvicorn.Config(a2a_app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=uv_server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5.0
    while not uv_server.started and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert uv_server.started, "Standalone A2A uvicorn server failed to start"

    client = a2a_client.HealthA2AClient(mode="http", a2a_url=base_url)
    try:
        assert client.transport == "a2a-http-sse"
        cards = await client.discover_agents()
        assert len(cards) == 3

        sleep_res = await client.stream_skill("check_sleep_domain", {"domain": "sleep", "days": 30})
        assert sleep_res.agent_id == SLEEP_RECOVERY_AGENT
        assert sleep_res.state == "completed"
        assert sleep_res.artifacts["result"] == analysis.check_domain("sleep", 30)
        assert sleep_res.artifacts["mcp_provenance"]["store"] == "sqlite-fhir"

        # Two-phase HITL over real TCP HTTP + SSE
        prop = await client.stream_skill(
            "propose_goal_change",
            {"goal": "steps", "target": 9500, "state": {}},
            agent_id=CARE_PLAN_COACH_AGENT,
            action="propose",
        )
        assert prop.state == "input-required"
        resumed = await client.stream_skill(
            "propose_goal_change",
            {"goal": "steps", "target": 9500, "confirmed": True, "edited_payload": {"target": 8800}, "state": {}},
            agent_id=CARE_PLAN_COACH_AGENT,
            action="resolve",
            task_id=prop.task_id,
            context_id=prop.context_id,
        )
        assert resumed.task_id == prop.task_id
        assert resumed.state == "completed"
        assert resumed.artifacts["approval_outcome"]["result"]["target"] == 8800
    finally:
        await client.close()
        uv_server.should_exit = True
        thread.join(timeout=5.0)


# --- Server API endpoint, modes & CLI flags ----------------------------------


def test_api_a2a_agents_requires_token_and_honors_embedded_and_off_modes(tmp_path):
    token = security.new_token()
    (tmp_path / "index.html").write_text("<!doctype html><title>Health Companion</title>")

    app = server.create_app(token=token, allowed_hosts=["127.0.0.1"], static_dir=tmp_path, a2a_mode="embedded")
    with TestClient(app, base_url="http://127.0.0.1") as http:
        assert http.get("/api/a2a/agents").status_code == 401
        resp = http.get("/api/a2a/agents", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["mode"] == "embedded"
        assert body["transport"] == "a2a-asgi-sse"
        assert [a["agentId"] for a in body["agents"]] == list(SPECIALIST_IDS)

    app_off = server.create_app(token=token, allowed_hosts=["127.0.0.1"], static_dir=tmp_path, a2a_mode="off")
    with TestClient(app_off, base_url="http://127.0.0.1") as http_off:
        resp_off = http_off.get("/api/a2a/agents", headers={"Authorization": f"Bearer {token}"})
        assert resp_off.status_code == 200
        assert resp_off.json() == {"mode": "off", "agents": []}


def test_cli_rejects_bad_a2a_mode_and_non_loopback_standalone_a2a_host(capsys):
    assert server.main(["--port", "0", "--a2a-mode", "carrier-pigeon"]) == 2
    assert "--a2a-mode:" in capsys.readouterr().err
    assert a2a_server.main(["--host", "0.0.0.0"]) == 2
    assert "loopback" in capsys.readouterr().err


async def test_a2a_off_mode_emits_no_a2a_handoff_events():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    side_channel.bind(channel)
    prev_mode = a2a_client.active_a2a_mode()
    prev_client = a2a_client.active_client()
    try:
        a2a_client.configure_runtime(mode="off", client=None)
        ctx = await _adk_context(call_id="call-off-1")
        result = await tools.check_health_domain("sleep", 30, ctx)
        channel.release("call-off-1")
        assert result == analysis.check_domain("sleep", 30)
        events = []
        while not out.empty():
            events.append(out.get_nowait())
        custom_names = [e.name for e in events if e.type.value == "CUSTOM"]
        assert A2A_HANDOFF_EVENT not in custom_names
        assert MCP_PROVENANCE_EVENT in custom_names
    finally:
        a2a_client.configure_runtime(mode=prev_mode, client=prev_client)
        side_channel.bind(None)
