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

Read tools return numbers computed by app.health.analysis. Write tools change
the state the agent shares with the UI: the weekly plan is written directly,
while goals and reminders are only changed after the user approves.

Tools return {"status": "error", "error": ...} for bad arguments so the model
can correct itself, instead of raising.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Literal

from ag_ui.core import CustomEvent, EventType
from ag_ui_antigravity.ui_bridge import _CURRENT_BRIDGE, _CURRENT_TOOL_CALL_ID
from google.adk.tools import ToolContext
from pydantic import BaseModel, Field

from .agui import side_channel
from .health import analysis
from .health import dataset as ds
from .mcp import MCP_PROVENANCE_EVENT
from .mcp import client as mcp_client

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
GoalName = Literal["steps", "sleep_hours", "active_minutes"]
ReminderDays = Literal["daily", "weekdays", "weekends"]

SCAN_ACTIVITY_TYPE = "health_scan"
ALERT_EVENT = "health.alert"

MAX_PLAN_ITEMS = 10
MAX_REMINDERS = 10
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

GOAL_RULES: dict[str, dict[str, Any]] = {
    "steps": {"label": "daily step goal", "unit": "steps", "min": 2000, "max": 20000, "whole": True},
    "sleep_hours": {"label": "nightly sleep goal", "unit": "hours", "min": 6, "max": 9.5, "whole": False},
    "active_minutes": {"label": "daily active minutes goal", "unit": "minutes", "min": 10, "max": 120, "whole": True},
}


def _fail(message: str) -> dict:
    return {"status": "error", "error": message}


def _clean(text: Any, limit: int) -> str:
    """One line of plain text, trimmed to a sensible length."""
    return " ".join(str(text).split())[:limit].strip()


# --- Read tools (governed MCP by default, or local analysis with --data-source local) ---


def _emit_provenance(
    provenance: dict[str, Any],
    *,
    tool_call_id: str | None = None,
    emit_custom: Any = None,
) -> None:
    """Emits a typed AG-UI `mcp.tool_provenance` custom event on whichever backend is active."""
    if emit_custom is not None:
        payload = {**provenance, **({"toolCallId": tool_call_id} if tool_call_id else {})}
        emit_custom(MCP_PROVENANCE_EVENT, payload)
        return
    channel = side_channel.current()
    if channel is not None:
        call_id = tool_call_id or side_channel.current_call_id()
        payload = {**provenance, **({"toolCallId": call_id} if call_id else {})}
        side_channel.custom(MCP_PROVENANCE_EVENT, payload, tool_call_id=call_id)
        return
    bridge = _CURRENT_BRIDGE.get()
    if bridge is not None:
        call_id = tool_call_id or _CURRENT_TOOL_CALL_ID.get()
        payload = {**provenance, **({"toolCallId": call_id} if call_id else {})}
        bridge.emit(CustomEvent(type=EventType.CUSTOM, name=MCP_PROVENANCE_EVENT, value=payload))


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
    return await _read_via_source("get_sleep_nights", {"days": days}, lambda: analysis.sleep_nights(days))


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
    """Checks one health area (via MCP or local analysis) and emits progress, step, provenance and alert events."""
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
            result = await _read_via_source(
                "check_health_domain",
                {"domain": domain, "days": days},
                lambda: analysis.check_domain(domain, days),
                tool_call_id=tool_call_id,
                emit_custom=emit_custom,
            )
    else:
        result = await _read_via_source(
            "check_health_domain",
            {"domain": domain, "days": days},
            lambda: analysis.check_domain(domain, days),
            tool_call_id=tool_call_id,
            emit_custom=emit_custom,
        )

    if result.get("status") == "error":
        return result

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
    return await _read_via_source("get_medication_log", {"days": days}, lambda: analysis.medication_log(days))


# --- Shared state: the weekly plan ------------------------------------------


class PlanItem(BaseModel):
    """One small action on the weekly plan."""

    day: Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] = Field(description="Day of next week.")
    title: str = Field(description="The action, in a few words (at most 60 characters).")
    detail: str = Field(description="One sentence on how or why, tied to the user's own data (at most 160 characters).")
    category: Literal["sleep", "activity", "heart", "blood_pressure", "medication", "other"] = Field(
        description="The area this action supports."
    )


def next_week_start() -> str:
    """The Monday after the last day of data."""
    end = ds.end_date()
    return (end + timedelta(days=7 - end.weekday())).isoformat()


_MAX_REVISION = 1_000_000_000
_TITLE_CHARS = 60


def _ticked_titles(plan: Any) -> set[str]:
    """Titles of the items ticked on the plan in shared state, ready to compare.

    Shared state can be written by the browser, so nothing about its shape is assumed:
    only an item that is a dict with a text title and "done" exactly True counts.
    """
    items = plan.get("items") if isinstance(plan, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        _clean(item["title"], _TITLE_CHARS).casefold()
        for item in items
        if isinstance(item, dict) and item.get("done") is True and isinstance(item.get("title"), str)
    }


def _next_revision(plan: Any) -> int:
    """One more than the revision in shared state, or 1 when that is missing or not a sensible number."""
    revision = plan.get("revision") if isinstance(plan, dict) else None
    if isinstance(revision, int) and not isinstance(revision, bool) and 0 <= revision < _MAX_REVISION:
        return revision + 1
    return 1


def build_week_plan(items: list[PlanItem], previous: Any) -> tuple[dict | None, dict]:
    """Validates plan items, preserves user ticks by title, and returns (plan_dict, tool_result)."""
    if not items:
        return None, _fail("A plan needs at least one item.")
    if len(items) > MAX_PLAN_ITEMS:
        return None, _fail(f"A plan can have at most {MAX_PLAN_ITEMS} items.")
    # The model cannot pass "done", and this call replaces the whole plan. A tick is something
    # the user did on the board, so an item that stays on the plan keeps it.
    ticked = _ticked_titles(previous)
    saved = []
    for number, raw in enumerate(items, start=1):
        item = raw if isinstance(raw, PlanItem) else PlanItem.model_validate(raw)
        title = _clean(item.title, _TITLE_CHARS)
        if not title:
            return None, _fail(f"Item {number} needs a title.")
        saved.append(
            {
                "id": f"p{number}",
                "day": item.day,
                "title": title,
                "detail": _clean(item.detail, 160),
                "category": item.category,
                "done": title.casefold() in ticked,
            }
        )
    plan = {
        "week_of": next_week_start(),
        "items": saved,
        "updated_by": "agent",
        "revision": _next_revision(previous),
    }
    return plan, {
        "status": "saved",
        "week_of": plan["week_of"],
        "items_saved": len(saved),
        "ticks_kept": sum(1 for entry in saved if entry["done"]),
    }


async def set_week_plan(items: list[PlanItem], tool_context: ToolContext) -> dict:
    """Saves the plan for next week to the board the user sees. Replaces the whole plan, so include every item that should be on it. Use it to make or change the plan, not to answer a question about it. Ticks belong to the user: an item keeps its tick as long as you keep its title.

    Args:
        items: Four to seven small, concrete actions spread across the week.
    """
    plan, result = build_week_plan(items, tool_context.state.get("plan"))
    if plan is not None:
        tool_context.state["plan"] = plan
    return result


# --- Shared state that needs the user's approval ----------------------------


def current_goals(state: Any) -> dict:
    """The user's goals: what is in shared state, falling back to the dataset's defaults."""
    goals = dict(ds.meta()["goals"])
    stored = state.get("goals") if state is not None else None
    if isinstance(stored, dict):
        for key in goals:
            value = stored.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                goals[key] = value
    return goals


def _goal_problem(goal: str, target: Any) -> str | None:
    rule = GOAL_RULES[goal]
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        return "The target must be a number."
    if not rule["min"] <= target <= rule["max"]:
        return f"The {rule['label']} must be between {rule['min']} and {rule['max']} {rule['unit']}."
    return None


def _normalize_goal(goal: str, target: float) -> float | int:
    return round(target) if GOAL_RULES[goal]["whole"] else round(float(target), 1)


def prepare_goal_proposal(goal: str, target: float, state: Any) -> tuple[str, dict[str, Any]]:
    """Checks a proposed goal change. Returns ('error'|'unchanged'|'propose', data)."""
    if goal not in GOAL_RULES:
        return "error", _fail(f"Unknown goal {goal!r}. Choose one of: {', '.join(GOAL_RULES)}.")
    rule = GOAL_RULES[goal]
    goals = current_goals(state)
    current = goals[goal]
    problem = _goal_problem(goal, target)
    if problem:
        return "error", _fail(problem)
    proposed = _normalize_goal(goal, target)
    if proposed == current:
        return "unchanged", {
            "status": "unchanged",
            "goal": goal,
            "target": current,
            "note": "That is already the goal.",
        }
    return "propose", {
        "hint": f"Change your {rule['label']} from {current:,} to {proposed:,} {rule['unit']}?",
        "payload": {
            "kind": "goal",
            "goal": goal,
            "current": current,
            "target": proposed,
            "unit": rule["unit"],
            "min": rule["min"],
            "max": rule["max"],
        },
    }


def apply_goal_decision(
    goal: str, target: float, state: Any, *, confirmed: bool, edited_payload: Any
) -> tuple[dict | None, dict]:
    """Applies the user's approval or decline for a goal change. Returns (new_goals_or_none, tool_result)."""
    if goal not in GOAL_RULES:
        return None, _fail(f"Unknown goal {goal!r}. Choose one of: {', '.join(GOAL_RULES)}.")
    rule = GOAL_RULES[goal]
    goals = current_goals(state)
    current = goals[goal]
    if not confirmed:
        return None, {
            "status": "declined",
            "goal": goal,
            "target": current,
            "note": "The user declined. Nothing was changed.",
        }
    final = target
    edited = edited_payload.get("target") if isinstance(edited_payload, dict) else None
    if edited is not None:
        final = edited  # the user adjusted the number on the approval card
    problem = _goal_problem(goal, final)  # the approved value came from the client, so check it too
    if problem:
        return None, _fail(f"{problem} Nothing was changed.")
    final = _normalize_goal(goal, final)
    return {**goals, goal: final}, {
        "status": "updated",
        "goal": goal,
        "previous": current,
        "target": final,
        "unit": rule["unit"],
        "adjusted_by_user": edited is not None and _normalize_goal(goal, target) != final,
    }


async def update_goal(goal: GoalName, target: float, tool_context: ToolContext) -> dict:
    """Changes one of the user's goals. The app asks the user to approve first, and the user may adjust the number. Nothing changes until the result says "updated".

    Args:
        goal: Which goal to change: steps (per day), sleep_hours (per night) or active_minutes (per day).
        target: The new target.
    """
    confirmation = tool_context.tool_confirmation
    if confirmation is None:
        status, data = prepare_goal_proposal(goal, target, tool_context.state)
        if status != "propose":
            return data
        tool_context.request_confirmation(hint=data["hint"], payload=data["payload"])
        return {
            "status": "awaiting_approval",
            "note": "The user has been asked to approve this change. Nothing has changed yet.",
        }

    new_goals, result = apply_goal_decision(
        goal,
        target,
        tool_context.state,
        confirmed=bool(confirmation.confirmed),
        edited_payload=confirmation.payload,
    )
    if new_goals is not None:
        tool_context.state["goals"] = new_goals
    return result


def _reminder_problem(title: str, time: Any, days: Any) -> str | None:
    if not title:
        return "A reminder needs a title."
    if not isinstance(time, str) or not _TIME_RE.match(time):
        return "The time must be in 24-hour HH:MM form, for example 08:00."
    if days not in ("daily", "weekdays", "weekends"):
        return "Days must be one of: daily, weekdays, weekends."
    return None


def _stored_reminders(state: Any) -> list[dict]:
    stored = state.get("reminders") if state is not None else None
    return [r for r in stored if isinstance(r, dict)] if isinstance(stored, list) else []


def prepare_reminder_proposal(title: str, time: str, days: str, state: Any) -> tuple[str, dict[str, Any]]:
    """Checks a proposed reminder. Returns ('error'|'propose', data)."""
    clean_title = _clean(title, 60)
    problem = _reminder_problem(clean_title, time, days)
    if problem:
        return "error", _fail(problem)
    if len(_stored_reminders(state)) >= MAX_REMINDERS:
        return "error", _fail(f"The list already has {MAX_REMINDERS} reminders. Remove one first.")
    return "propose", {
        "hint": f"Add a {days} reminder at {time}: {clean_title}?",
        "payload": {"kind": "reminder", "title": clean_title, "time": time, "days": days},
    }


def apply_reminder_decision(
    title: str, time: str, days: str, state: Any, *, confirmed: bool, edited_payload: Any
) -> tuple[list[dict] | None, dict]:
    """Applies the user's approval or decline for a reminder. Returns (new_reminders_or_none, tool_result)."""
    if not confirmed:
        return None, {"status": "declined", "note": "The user declined. Nothing was added."}
    reminders = _stored_reminders(state)
    edited = edited_payload if isinstance(edited_payload, dict) else {}
    final_title = _clean(edited.get("title", _clean(title, 60)), 60)
    final_time = edited.get("time", time)
    final_days = edited.get("days", days)
    problem = _reminder_problem(final_title, final_time, final_days)  # approved values came from the client
    if problem:
        return None, _fail(f"{problem} Nothing was added.")
    if len(reminders) >= MAX_REMINDERS:
        return None, _fail(f"The list already has {MAX_REMINDERS} reminders. Nothing was added.")
    reminder = {"id": f"r-{uuid.uuid4().hex[:8]}", "title": final_title, "time": final_time, "days": final_days}
    return [*reminders, reminder], {
        "status": "added",
        "reminder": reminder,
        "note": "Saved to the reminder list in this demo. No notification is actually scheduled.",
    }


async def add_reminder(title: str, time: str, days: ReminderDays, tool_context: ToolContext) -> dict:
    """Adds a reminder to the user's list. The app asks the user to approve first, and the user may adjust it. Nothing is added until the result says "added".

    Args:
        title: What to be reminded of, in a few words.
        time: Time of day in 24-hour HH:MM form, for example 08:00.
        days: When it repeats: daily, weekdays or weekends.
    """
    confirmation = tool_context.tool_confirmation
    if confirmation is None:
        status, data = prepare_reminder_proposal(title, time, days, tool_context.state)
        if status != "propose":
            return data
        tool_context.request_confirmation(hint=data["hint"], payload=data["payload"])
        return {
            "status": "awaiting_approval",
            "note": "The user has been asked to approve this reminder. Nothing has been added yet.",
        }

    new_reminders, result = apply_reminder_decision(
        title,
        time,
        days,
        tool_context.state,
        confirmed=bool(confirmation.confirmed),
        edited_payload=confirmation.payload,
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
