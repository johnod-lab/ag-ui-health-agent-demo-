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
"""The agent's tools.

Read tools return numbers computed by app.health.analysis (through the governed
MCP server by default, and delegated to specialist A2A agents for sleep,
activity, heart, blood pressure and medication domains). Write tools delegate
plan composition and stateful HITL approval validation to the Care-Plan &
Approval Coach A2A agent while keeping shared-state writes and AG-UI approval
interrupts inside the host orchestrator.

Tools return {"status": "error", "error": ...} for bad arguments so the model
can correct itself, instead of raising.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Literal

from ag_ui.core import CustomEvent, EventType
from ag_ui_antigravity.ui_bridge import _CURRENT_BRIDGE, _CURRENT_TOOL_CALL_ID
from google.adk.tools import ToolContext

from .a2a import (
    A2A_HANDOFF_EVENT,
    CARDIO_MEDICATION_AGENT,
    CARE_PLAN_COACH_AGENT,
    DOMAIN_ROUTES,
    SLEEP_RECOVERY_AGENT,
    SPECIALIST_LABELS,
)
from .a2a import client as a2a_client
from .agui import side_channel
from .health import analysis, care_plan
from .health import dataset as ds
from .health.care_plan import (
    GOAL_RULES,
    MAX_PLAN_ITEMS,
    MAX_REMINDERS,
    GoalName,
    PlanItem,
    ReminderDays,
    apply_goal_decision,
    apply_reminder_decision,
    build_week_plan,
    current_goals,
    next_week_start,
    prepare_goal_proposal,
    prepare_reminder_proposal,
)
from .mcp import MCP_PROVENANCE_EVENT
from .mcp import client as mcp_client

__all__ = [
    "ALERT_EVENT",
    "ALL_TOOLS",
    "GOAL_RULES",
    "MAX_PLAN_ITEMS",
    "MAX_REMINDERS",
    "READ_TOOLS",
    "SCAN_ACTIVITY_TYPE",
    "WRITE_TOOLS",
    "DomainName",
    "GoalName",
    "MetricName",
    "PlanItem",
    "ReminderDays",
    "add_reminder",
    "apply_goal_decision",
    "apply_reminder_decision",
    "build_week_plan",
    "check_health_domain",
    "compare_metrics",
    "current_goals",
    "get_health_overview",
    "get_medication_log",
    "get_metric_series",
    "get_sleep_nights",
    "next_week_start",
    "prepare_goal_proposal",
    "prepare_reminder_proposal",
    "run_domain_check",
    "run_domain_check_async",
    "set_week_plan",
    "summarize_metric",
    "update_goal",
]

MetricName = Literal[
    "steps",
    "active_minutes",
    "resting_hr",
    "hrv",
    "sleep_hours",
    "deep_sleep_hours",
    "rem_sleep_hours",
    "spo2",
    "weight",
    "bp_systolic",
    "bp_diastolic",
    "mood",
    "energy",
]
DomainName = Literal["sleep", "heart", "activity", "blood_pressure"]

SCAN_ACTIVITY_TYPE = "health_scan"
ALERT_EVENT = "health.alert"


def _fail(message: str) -> dict:
    return care_plan.fail(message)


def _clean(text: Any, limit: int) -> str:
    return care_plan.clean_text(text, limit)


def _state_slice(state: Any, *keys: str) -> dict[str, Any]:
    """Extracts only the requested user-visible keys from shared state for least-privilege A2A forwarding."""
    if state is None:
        return {}
    sliced: dict[str, Any] = {}
    for key in keys:
        value = state.get(key)
        if value is not None:
            sliced[key] = value
    return sliced


# --- Custom wire events (shared by ADK side channel and Antigravity UIBridge) ---


def _emit_custom_event(
    name: str,
    payload: dict[str, Any],
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> None:
    """Emits a typed AG-UI CUSTOM event with toolCallId correlation on whichever backend is active."""
    if emit_custom is not None:
        enriched = {**payload, **({"toolCallId": tool_call_id} if tool_call_id else {})}
        emit_custom(name, enriched)
        return
    channel = side_channel.current()
    if channel is not None:
        call_id = tool_call_id or side_channel.current_call_id()
        enriched = {**payload, **({"toolCallId": call_id} if call_id else {})}
        side_channel.custom(name, enriched, tool_call_id=call_id)
        return
    bridge = _CURRENT_BRIDGE.get()
    if bridge is not None:
        call_id = tool_call_id or _CURRENT_TOOL_CALL_ID.get()
        enriched = {**payload, **({"toolCallId": call_id} if call_id else {})}
        bridge.emit(CustomEvent(type=EventType.CUSTOM, name=name, value=enriched))


def _emit_provenance(
    provenance: dict[str, Any],
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> None:
    """Emits a typed AG-UI `mcp.tool_provenance` custom event on whichever backend is active."""
    _emit_custom_event(MCP_PROVENANCE_EVENT, provenance, tool_call_id=tool_call_id, emit_custom=emit_custom)


def _emit_a2a_handoff(
    handoff: a2a_client.A2AHandoffResult,
    *,
    tool: str,
    phase: str,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> None:
    """Emits a typed AG-UI `a2a.handoff` custom event carrying specialist attribution and A2A task state."""
    payload = handoff.handoff_event_payload(tool=tool, phase=phase, tool_call_id=tool_call_id)
    _emit_custom_event(A2A_HANDOFF_EVENT, payload, tool_call_id=tool_call_id, emit_custom=emit_custom)


# --- Read tools (governed MCP by default, plus A2A specialist delegation) ---


async def _read_via_source(
    tool_name: str,
    arguments: dict[str, Any],
    local_fn: Callable[[], dict],
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> dict:
    """Routes a read tool through the active MCP server (default) or local JSON analysis."""
    if mcp_client.active_data_source() == "local":
        return local_fn()
    result = await mcp_client.ensure_client().call_tool(tool_name, arguments)
    _emit_provenance(result.provenance, tool_call_id=tool_call_id, emit_custom=emit_custom)
    return result.data


async def _read_via_a2a_or_source(
    *,
    agent_id: str,
    skill: str,
    tool_name: str,
    arguments: dict[str, Any],
    local_fn: Callable[[], dict],
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> tuple[dict, a2a_client.A2AHandoffResult | None]:
    """Delegates a specialist read over A2A (which reads via MCP), or falls back when --a2a-mode off."""
    if a2a_client.active_a2a_mode() == "off":
        data = await _read_via_source(
            tool_name,
            arguments,
            local_fn,
            tool_call_id=tool_call_id,
            emit_custom=emit_custom,
        )
        return data, None

    handoff = await a2a_client.ensure_client().stream_skill(skill, arguments, agent_id=agent_id)
    mcp_prov = handoff.artifacts.get("mcp_provenance")
    if isinstance(mcp_prov, dict):
        _emit_provenance(mcp_prov, tool_call_id=tool_call_id, emit_custom=emit_custom)
    _emit_a2a_handoff(
        handoff,
        tool=tool_name,
        phase="completed",
        tool_call_id=tool_call_id,
        emit_custom=emit_custom,
    )
    return handoff.artifacts.get("result", {}), handoff


async def get_health_overview() -> dict:
    """Returns where things stand now: the last 7 days of each main measure against the user's usual level, goal progress and doses taken."""
    return await _read_via_source("get_health_overview", {}, analysis.overview)


async def get_metric_series(metric: MetricName, days: int) -> dict:
    """Returns daily values of one measure for the most recent days. The app draws the result as a chart.

    Args:
        metric: Which measure to read.
        days: How many of the most recent days to return (1 to 90).
    """
    try:
        return await _read_via_source(
            "get_metric_series",
            {"metric": metric, "days": days},
            lambda: analysis.series(metric, days),
        )
    except ValueError as error:
        return _fail(str(error))


async def get_sleep_nights(days: int) -> dict:
    """Returns night-by-night sleep for the most recent nights: total hours, deep, REM, light and awake time, bedtime and wake time. The app draws the result as a chart.

    Args:
        days: How many of the most recent nights to return (1 to 90).
    """
    data, _ = await _read_via_a2a_or_source(
        agent_id=SLEEP_RECOVERY_AGENT,
        skill="sleep_nights_review",
        tool_name="get_sleep_nights",
        arguments={"days": days},
        local_fn=lambda: analysis.sleep_nights(days),
    )
    return data


async def summarize_metric(metric: MetricName, start_date: str, end_date: str) -> dict:
    """Returns the average, lowest, highest and latest value of one measure between two dates, and how the average compares with the user's usual level.

    Args:
        metric: Which measure to summarize.
        start_date: First day, as YYYY-MM-DD.
        end_date: Last day, as YYYY-MM-DD.
    """
    try:
        return await _read_via_source(
            "summarize_metric",
            {"metric": metric, "start_date": start_date, "end_date": end_date},
            lambda: analysis.summarize_metric(metric, ds.parse_date(start_date), ds.parse_date(end_date)),
        )
    except ValueError as error:
        return _fail(str(error))


def run_domain_check(
    domain: str,
    days: int,
    *,
    memo: dict[str, Any] | None = None,
    emit_activity_snapshot: Any = None,
    emit_activity_delta: Any = None,
    step_context: Any = None,
    emit_custom: Any = None,
) -> dict:
    """Synchronous local-analysis domain check with progress, step and alert callbacks."""
    if domain not in analysis.DOMAINS:
        return _fail(f"Unknown domain {domain!r}. Choose one of: {', '.join(analysis.DOMAINS)}.")
    days = ds.clamp_days(max(7, int(days)))

    scan = None
    index = 0
    if memo is not None and emit_activity_snapshot is not None and emit_activity_delta is not None:
        scan = memo.setdefault("scan", {"message_id": f"scan-{uuid.uuid4().hex[:12]}", "rows": 0})
        index = scan["rows"]
        scan["rows"] += 1
        row = {
            "domain": domain,
            "label": analysis.DOMAIN_LABELS[domain],
            "status": "running",
            "needs_attention": 0,
            "headline": "",
        }
        if index == 0:
            emit_activity_snapshot(
                scan["message_id"],
                SCAN_ACTIVITY_TYPE,
                {"title": "Health check", "days": days, "checks": [row]},
            )
        else:
            emit_activity_delta(
                scan["message_id"],
                SCAN_ACTIVITY_TYPE,
                [{"op": "add", "path": "/checks/-", "value": row}],
            )

    if step_context is not None:
        with step_context(f"check:{domain}"):
            result = analysis.check_domain(domain, days)
    else:
        result = analysis.check_domain(domain, days)

    notable = [f for f in result["findings"] if f["severity"] != "info"]
    if scan is not None and emit_activity_delta is not None:
        headline = (notable or result["findings"])[0]["title"]
        emit_activity_delta(
            scan["message_id"],
            SCAN_ACTIVITY_TYPE,
            [
                {"op": "replace", "path": f"/checks/{index}/status", "value": "done"},
                {"op": "replace", "path": f"/checks/{index}/needs_attention", "value": len(notable)},
                {"op": "replace", "path": f"/checks/{index}/headline", "value": headline},
            ],
        )
    if emit_custom is not None:
        for finding in notable:
            emit_custom(
                ALERT_EVENT,
                {
                    key: finding[key]
                    for key in ("id", "domain", "severity", "title", "summary", "start_date", "end_date", "metric")
                },
            )
    return result


async def run_domain_check_async(
    domain: str,
    days: int,
    *,
    memo: dict[str, Any] | None = None,
    emit_activity_snapshot: Any = None,
    emit_activity_delta: Any = None,
    step_context: Any = None,
    emit_custom: Any = None,
    tool_call_id: str | None = None,
) -> dict:
    """Checks one health area (via specialist A2A -> MCP or direct) and emits progress, step, provenance, A2A and alert events."""
    if domain not in analysis.DOMAINS:
        return _fail(f"Unknown domain {domain!r}. Choose one of: {', '.join(analysis.DOMAINS)}.")
    days = ds.clamp_days(max(7, int(days)))
    use_a2a = a2a_client.active_a2a_mode() != "off"
    specialist_id, specialist_skill = DOMAIN_ROUTES[domain]
    specialist_name = SPECIALIST_LABELS[specialist_id]

    scan = None
    index = 0
    if memo is not None and emit_activity_snapshot is not None and emit_activity_delta is not None:
        scan = memo.setdefault("scan", {"message_id": f"scan-{uuid.uuid4().hex[:12]}", "rows": 0})
        index = scan["rows"]
        scan["rows"] += 1
        row: dict[str, Any] = {
            "domain": domain,
            "label": analysis.DOMAIN_LABELS[domain],
            "status": "running",
            "needs_attention": 0,
            "headline": "",
        }
        if use_a2a:
            row["agent_id"] = specialist_id
            row["agent_name"] = specialist_name
        if index == 0:
            emit_activity_snapshot(
                scan["message_id"],
                SCAN_ACTIVITY_TYPE,
                {"title": "Health check", "days": days, "checks": [row]},
            )
        else:
            emit_activity_delta(
                scan["message_id"],
                SCAN_ACTIVITY_TYPE,
                [{"op": "add", "path": "/checks/-", "value": row}],
            )

    async def _execute() -> tuple[dict, a2a_client.A2AHandoffResult | None]:
        return await _read_via_a2a_or_source(
            agent_id=specialist_id,
            skill=specialist_skill,
            tool_name="check_health_domain",
            arguments={"domain": domain, "days": days},
            local_fn=lambda: analysis.check_domain(domain, days),
            tool_call_id=tool_call_id,
            emit_custom=emit_custom,
        )

    if step_context is not None:
        with step_context(f"check:{domain}"):
            result, handoff = await _execute()
    else:
        result, handoff = await _execute()

    if result.get("status") == "error":
        return result

    notable = [f for f in result["findings"] if f["severity"] != "info"]
    if scan is not None and emit_activity_delta is not None:
        headline = (notable or result["findings"])[0]["title"]
        patch: list[dict[str, Any]] = [
            {"op": "replace", "path": f"/checks/{index}/status", "value": "done"},
            {"op": "replace", "path": f"/checks/{index}/needs_attention", "value": len(notable)},
            {"op": "replace", "path": f"/checks/{index}/headline", "value": headline},
        ]
        if handoff is not None:
            patch.append({"op": "add", "path": f"/checks/{index}/task_id", "value": handoff.task_id})
        emit_activity_delta(scan["message_id"], SCAN_ACTIVITY_TYPE, patch)
    if emit_custom is not None:
        for finding in notable:
            emit_custom(
                ALERT_EVENT,
                {
                    key: finding[key]
                    for key in ("id", "domain", "severity", "title", "summary", "start_date", "end_date", "metric")
                },
            )
    return result


async def check_health_domain(domain: DomainName, days: int, tool_context: ToolContext) -> dict:
    """Checks one area of the user's data for changes from their usual levels and returns the findings with dates and evidence.

    Args:
        domain: The area to check: sleep, heart, activity or blood_pressure.
        days: How many of the most recent days to look at (7 to 90). Use 30 for "this month".
    """
    call_id = tool_context.function_call_id
    channel = side_channel.current()
    if channel is None:
        return await run_domain_check_async(domain, days, tool_call_id=call_id)
    return await run_domain_check_async(
        domain,
        days,
        memo=channel.memo,
        emit_activity_snapshot=lambda mid, atype, content: side_channel.activity_snapshot(
            mid, atype, content, tool_call_id=call_id
        ),
        emit_activity_delta=lambda mid, atype, patch: side_channel.activity_delta(
            mid, atype, patch, tool_call_id=call_id
        ),
        step_context=lambda name: side_channel.step(name, tool_call_id=call_id),
        emit_custom=lambda name, value: side_channel.custom(name, value, tool_call_id=call_id),
        tool_call_id=call_id,
    )


async def compare_metrics(metric_a: MetricName, metric_b: MetricName, days: int, lag_days: int) -> dict:
    """Measures how two of the user's measures move together over the most recent days. Use this before saying two things are related.

    Args:
        metric_a: The first measure.
        metric_b: The second measure.
        days: How many of the most recent days to compare (14 to 90).
        lag_days: Read metric_b this many days after metric_a (0 to 7). Use 0 for the same day, 1 to compare a night's sleep with the next day.
    """
    try:
        return await _read_via_source(
            "compare_metrics",
            {"metric_a": metric_a, "metric_b": metric_b, "days": max(14, int(days)), "lag_days": int(lag_days)},
            lambda: analysis.correlate(metric_a, metric_b, max(14, int(days)), int(lag_days)),
        )
    except ValueError as error:
        return _fail(str(error))


async def get_medication_log(days: int) -> dict:
    """Returns which doses of the user's morning blood pressure pill were taken and missed over the most recent days.

    Args:
        days: How many of the most recent days to return (1 to 90).
    """
    data, _ = await _read_via_a2a_or_source(
        agent_id=CARDIO_MEDICATION_AGENT,
        skill="medication_adherence_review",
        tool_name="get_medication_log",
        arguments={"days": days},
        local_fn=lambda: analysis.medication_log(days),
    )
    return data


# --- Shared state & cross-protocol A2A HITL helpers (shared by ADK & Antigravity) ---


async def compose_week_plan_async(
    items: list[PlanItem],
    previous_plan: Any,
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> tuple[dict | None, dict]:
    """Delegates weekly plan validation to Care-Plan & Approval Coach over A2A, or runs directly if A2A is off."""
    if a2a_client.active_a2a_mode() == "off":
        return build_week_plan(items, previous_plan)

    serialized = [item.model_dump() if isinstance(item, PlanItem) else item for item in items]
    handoff = await a2a_client.ensure_client().stream_skill(
        "compose_week_plan",
        {"items": serialized, "previous_plan": previous_plan},
        agent_id=CARE_PLAN_COACH_AGENT,
    )
    _emit_a2a_handoff(
        handoff,
        tool="set_week_plan",
        phase="completed",
        tool_call_id=tool_call_id,
        emit_custom=emit_custom,
    )
    outcome = handoff.artifacts.get("plan_outcome") or {}
    return outcome.get("plan"), outcome.get("result") or _fail("Care-plan specialist returned no outcome.")


async def set_week_plan(items: list[PlanItem], tool_context: ToolContext) -> dict:
    """Saves the plan for next week to the board the user sees. Replaces the whole plan, so include every item that should be on it. Use it to make or change the plan, not to answer a question about it. Ticks belong to the user: an item keeps its tick as long as you keep its title.

    Args:
        items: Four to seven small, concrete actions spread across the week.
    """
    plan, result = await compose_week_plan_async(
        items,
        tool_context.state.get("plan"),
        tool_call_id=tool_context.function_call_id,
    )
    if plan is not None:
        tool_context.state["plan"] = plan
    return result


async def propose_goal_async(
    goal: str,
    target: float,
    state: Any,
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> tuple[str, dict[str, Any], a2a_client.PendingA2ATask | None]:
    """Phase 1 of cross-protocol goal approval: A2A specialist enters `input-required`."""
    if a2a_client.active_a2a_mode() == "off":
        status, data = prepare_goal_proposal(goal, target, state)
        return status, data, None

    client = a2a_client.ensure_client()
    handoff = await client.stream_skill(
        "propose_goal_change",
        {"goal": goal, "target": target, "state": _state_slice(state, "goals")},
        agent_id=CARE_PLAN_COACH_AGENT,
        action="propose",
    )
    if handoff.state == "input-required":
        proposal = handoff.artifacts.get("approval_proposal") or {}
        pending = a2a_client.PendingA2ATask(
            agent_id=handoff.agent_id,
            agent_name=handoff.agent_name,
            skill=handoff.skill,
            task_id=handoff.task_id,
            context_id=handoff.context_id,
        )
        client.remember_pending_task(pending, tool_call_id=tool_call_id, entity_key=f"goal:{goal}")
        _emit_a2a_handoff(
            handoff,
            tool="update_goal",
            phase="input_required",
            tool_call_id=tool_call_id,
            emit_custom=emit_custom,
        )
        return "propose", {"hint": proposal["hint"], "payload": proposal["payload"]}, pending

    _emit_a2a_handoff(
        handoff,
        tool="update_goal",
        phase="completed",
        tool_call_id=tool_call_id,
        emit_custom=emit_custom,
    )
    outcome = handoff.artifacts.get("proposal_result") or {}
    return str(outcome.get("status", "error")), outcome.get("data") or _fail("Goal proposal failed."), None


async def resolve_goal_async(
    goal: str,
    target: float,
    state: Any,
    *,
    confirmed: bool,
    edited_payload: Any,
    tool_call_id: str | None = None,
    pending_task: a2a_client.PendingA2ATask | None = None,
    emit_custom: Any = None,
) -> tuple[dict | None, dict]:
    """Phase 2 of cross-protocol goal approval: resumes the parked A2A `input-required` task."""
    if a2a_client.active_a2a_mode() == "off":
        return apply_goal_decision(goal, target, state, confirmed=confirmed, edited_payload=edited_payload)

    client = a2a_client.ensure_client()
    parked = pending_task or client.pop_pending_task(tool_call_id=tool_call_id, entity_key=f"goal:{goal}")
    args = {
        "goal": goal,
        "target": target,
        "confirmed": confirmed,
        "edited_payload": edited_payload,
        "state": _state_slice(state, "goals"),
    }
    if parked is not None:
        handoff = await client.stream_skill(
            "propose_goal_change",
            args,
            agent_id=parked.agent_id,
            action="resolve",
            task_id=parked.task_id,
            context_id=parked.context_id,
        )
        phase = "resumed"
    else:
        handoff = await client.stream_skill(
            "propose_goal_change",
            args,
            agent_id=CARE_PLAN_COACH_AGENT,
            action="apply_direct",
        )
        phase = "completed"

    _emit_a2a_handoff(
        handoff,
        tool="update_goal",
        phase=phase,
        tool_call_id=tool_call_id,
        emit_custom=emit_custom,
    )
    outcome = handoff.artifacts.get("approval_outcome") or {}
    patch = outcome.get("state_patch") or {}
    return patch.get("goals"), outcome.get("result") or _fail("Goal decision returned no outcome.")


async def propose_reminder_async(
    title: str,
    time: str,
    days: str,
    state: Any,
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> tuple[str, dict[str, Any], a2a_client.PendingA2ATask | None]:
    """Phase 1 of cross-protocol reminder approval: A2A specialist enters `input-required`."""
    if a2a_client.active_a2a_mode() == "off":
        status, data = prepare_reminder_proposal(title, time, days, state)
        return status, data, None

    client = a2a_client.ensure_client()
    handoff = await client.stream_skill(
        "propose_reminder",
        {"title": title, "time": time, "days": days, "state": _state_slice(state, "reminders")},
        agent_id=CARE_PLAN_COACH_AGENT,
        action="propose",
    )
    if handoff.state == "input-required":
        proposal = handoff.artifacts.get("approval_proposal") or {}
        pending = a2a_client.PendingA2ATask(
            agent_id=handoff.agent_id,
            agent_name=handoff.agent_name,
            skill=handoff.skill,
            task_id=handoff.task_id,
            context_id=handoff.context_id,
        )
        client.remember_pending_task(pending, tool_call_id=tool_call_id, entity_key=f"reminder:{_clean(title, 60)}")
        _emit_a2a_handoff(
            handoff,
            tool="add_reminder",
            phase="input_required",
            tool_call_id=tool_call_id,
            emit_custom=emit_custom,
        )
        return "propose", {"hint": proposal["hint"], "payload": proposal["payload"]}, pending

    _emit_a2a_handoff(
        handoff,
        tool="add_reminder",
        phase="completed",
        tool_call_id=tool_call_id,
        emit_custom=emit_custom,
    )
    outcome = handoff.artifacts.get("proposal_result") or {}
    return str(outcome.get("status", "error")), outcome.get("data") or _fail("Reminder proposal failed."), None


async def resolve_reminder_async(
    title: str,
    time: str,
    days: str,
    state: Any,
    *,
    confirmed: bool,
    edited_payload: Any,
    tool_call_id: str | None = None,
    pending_task: a2a_client.PendingA2ATask | None = None,
    emit_custom: Any = None,
) -> tuple[list[dict] | None, dict]:
    """Phase 2 of cross-protocol reminder approval: resumes the parked A2A `input-required` task."""
    if a2a_client.active_a2a_mode() == "off":
        return apply_reminder_decision(title, time, days, state, confirmed=confirmed, edited_payload=edited_payload)

    client = a2a_client.ensure_client()
    parked = pending_task or client.pop_pending_task(
        tool_call_id=tool_call_id, entity_key=f"reminder:{_clean(title, 60)}"
    )
    args = {
        "title": title,
        "time": time,
        "days": days,
        "confirmed": confirmed,
        "edited_payload": edited_payload,
        "state": _state_slice(state, "reminders"),
    }
    if parked is not None:
        handoff = await client.stream_skill(
            "propose_reminder",
            args,
            agent_id=parked.agent_id,
            action="resolve",
            task_id=parked.task_id,
            context_id=parked.context_id,
        )
        phase = "resumed"
    else:
        handoff = await client.stream_skill(
            "propose_reminder",
            args,
            agent_id=CARE_PLAN_COACH_AGENT,
            action="apply_direct",
        )
        phase = "completed"

    _emit_a2a_handoff(
        handoff,
        tool="add_reminder",
        phase=phase,
        tool_call_id=tool_call_id,
        emit_custom=emit_custom,
    )
    outcome = handoff.artifacts.get("approval_outcome") or {}
    patch = outcome.get("state_patch") or {}
    return patch.get("reminders"), outcome.get("result") or _fail("Reminder decision returned no outcome.")


async def cancel_pending_a2a_task(
    pending: a2a_client.PendingA2ATask | None,
    *,
    tool: str,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> None:
    """Cancels a parked A2A `input-required` task (e.g. when an Antigravity interrupt is abandoned)."""
    if pending is None or a2a_client.active_a2a_mode() == "off":
        return
    client = a2a_client.ensure_client()
    client.pop_pending_task(tool_call_id=tool_call_id)
    task = await client.cancel_task(pending.agent_id, pending.task_id)
    payload = {
        "tool": tool,
        "agentId": pending.agent_id,
        "agentName": pending.agent_name,
        "skill": pending.skill,
        "protocol": f"A2A/{a2a_client.A2A_PROTOCOL_VERSION}",
        "transport": client.transport,
        "taskId": task.id,
        "contextId": task.contextId,
        "a2aState": task.status.state,
        "statusHistory": [entry.state for entry in task.history],
        "phase": "canceled",
        "latencyMs": 0.0,
    }
    _emit_custom_event(A2A_HANDOFF_EVENT, payload, tool_call_id=tool_call_id, emit_custom=emit_custom)


async def update_goal(goal: GoalName, target: float, tool_context: ToolContext) -> dict:
    """Changes one of the user's goals. The app asks the user to approve first, and the user may adjust the number. Nothing changes until the result says "updated".

    Args:
        goal: Which goal to change: steps (per day), sleep_hours (per night) or active_minutes (per day).
        target: The new target.
    """
    call_id = tool_context.function_call_id
    confirmation = tool_context.tool_confirmation
    if confirmation is None:
        status, data, _ = await propose_goal_async(goal, target, tool_context.state, tool_call_id=call_id)
        if status != "propose":
            return data
        tool_context.request_confirmation(hint=data["hint"], payload=data["payload"])
        return {
            "status": "awaiting_approval",
            "note": "The user has been asked to approve this change. Nothing has changed yet.",
        }

    new_goals, result = await resolve_goal_async(
        goal,
        target,
        tool_context.state,
        confirmed=bool(confirmation.confirmed),
        edited_payload=confirmation.payload,
        tool_call_id=call_id,
    )
    if new_goals is not None:
        tool_context.state["goals"] = new_goals
    return result


async def add_reminder(title: str, time: str, days: ReminderDays, tool_context: ToolContext) -> dict:
    """Adds a reminder to the user's list. The app asks the user to approve first, and the user may adjust it. Nothing is added until the result says "added".

    Args:
        title: What to be reminded of, in a few words.
        time: Time of day in 24-hour HH:MM form, for example 08:00.
        days: When it repeats: daily, weekdays or weekends.
    """
    call_id = tool_context.function_call_id
    confirmation = tool_context.tool_confirmation
    if confirmation is None:
        status, data, _ = await propose_reminder_async(title, time, days, tool_context.state, tool_call_id=call_id)
        if status != "propose":
            return data
        tool_context.request_confirmation(hint=data["hint"], payload=data["payload"])
        return {
            "status": "awaiting_approval",
            "note": "The user has been asked to approve this reminder. Nothing has been added yet.",
        }

    new_reminders, result = await resolve_reminder_async(
        title,
        time,
        days,
        tool_context.state,
        confirmed=bool(confirmation.confirmed),
        edited_payload=confirmation.payload,
        tool_call_id=call_id,
    )
    if new_reminders is not None:
        tool_context.state["reminders"] = new_reminders
    return result


READ_TOOLS = [
    get_health_overview,
    get_metric_series,
    get_sleep_nights,
    summarize_metric,
    check_health_domain,
    compare_metrics,
    get_medication_log,
]
WRITE_TOOLS = [set_week_plan, update_goal, add_reminder]
ALL_TOOLS = [*READ_TOOLS, *WRITE_TOOLS]
