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
from datetime import timedelta
from typing import Any, Literal

from google.adk.tools import ToolContext
from pydantic import BaseModel, Field

from .agui import side_channel
from .health import analysis
from .health import dataset as ds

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


# --- Read tools --------------------------------------------------------------


async def get_health_overview() -> dict:
    """Returns where things stand now: the last 7 days of each main measure against the user's usual level, goal progress and doses taken."""
    return analysis.overview()


async def get_metric_series(metric: MetricName, days: int) -> dict:
    """Returns daily values of one measure for the most recent days. The app draws the result as a chart.

    Args:
        metric: Which measure to read.
        days: How many of the most recent days to return (1 to 90).
    """
    try:
        return analysis.series(metric, days)
    except ValueError as error:
        return _fail(str(error))


async def get_sleep_nights(days: int) -> dict:
    """Returns night-by-night sleep for the most recent nights: total hours, deep, REM, light and awake time, bedtime and wake time. The app draws the result as a chart.

    Args:
        days: How many of the most recent nights to return (1 to 90).
    """
    return analysis.sleep_nights(days)


async def summarize_metric(metric: MetricName, start_date: str, end_date: str) -> dict:
    """Returns the average, lowest, highest and latest value of one measure between two dates, and how the average compares with the user's usual level.

    Args:
        metric: Which measure to summarize.
        start_date: First day, as YYYY-MM-DD.
        end_date: Last day, as YYYY-MM-DD.
    """
    try:
        return analysis.summarize_metric(metric, ds.parse_date(start_date), ds.parse_date(end_date))
    except ValueError as error:
        return _fail(str(error))


async def check_health_domain(domain: DomainName, days: int, tool_context: ToolContext) -> dict:
    """Checks one area of the user's data for changes from their usual levels and returns the findings with dates and evidence.

    Args:
        domain: The area to check: sleep, heart, activity or blood_pressure.
        days: How many of the most recent days to look at (7 to 90). Use 30 for "this month".
    """
    if domain not in analysis.DOMAINS:
        return _fail(f"Unknown domain {domain!r}. Choose one of: {', '.join(analysis.DOMAINS)}.")
    days = ds.clamp_days(max(7, int(days)))
    call_id = tool_context.function_call_id

    # Progress card: one row per area actually checked in this run.
    channel = side_channel.current()
    scan = None
    if channel is not None:
        scan = channel.memo.setdefault("scan", {"message_id": f"scan-{uuid.uuid4().hex[:12]}", "rows": 0})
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
            side_channel.activity_snapshot(
                scan["message_id"],
                SCAN_ACTIVITY_TYPE,
                {"title": "Health check", "days": days, "checks": [row]},
                tool_call_id=call_id,
            )
        else:
            side_channel.activity_delta(
                scan["message_id"],
                SCAN_ACTIVITY_TYPE,
                [{"op": "add", "path": "/checks/-", "value": row}],
                tool_call_id=call_id,
            )

    with side_channel.step(f"check:{domain}", tool_call_id=call_id):
        result = analysis.check_domain(domain, days)

    notable = [f for f in result["findings"] if f["severity"] != "info"]
    if scan is not None:
        headline = (notable or result["findings"])[0]["title"]
        side_channel.activity_delta(
            scan["message_id"],
            SCAN_ACTIVITY_TYPE,
            [
                {"op": "replace", "path": f"/checks/{index}/status", "value": "done"},
                {"op": "replace", "path": f"/checks/{index}/needs_attention", "value": len(notable)},
                {"op": "replace", "path": f"/checks/{index}/headline", "value": headline},
            ],
            tool_call_id=call_id,
        )
    for finding in notable:
        side_channel.custom(
            ALERT_EVENT,
            {
                key: finding[key]
                for key in ("id", "domain", "severity", "title", "summary", "start_date", "end_date", "metric")
            },
            tool_call_id=call_id,
        )
    return result


async def compare_metrics(metric_a: MetricName, metric_b: MetricName, days: int, lag_days: int) -> dict:
    """Measures how two of the user's measures move together over the most recent days. Use this before saying two things are related.

    Args:
        metric_a: The first measure.
        metric_b: The second measure.
        days: How many of the most recent days to compare (14 to 90).
        lag_days: Read metric_b this many days after metric_a (0 to 7). Use 0 for the same day, 1 to compare a night's sleep with the next day.
    """
    try:
        return analysis.correlate(metric_a, metric_b, max(14, int(days)), int(lag_days))
    except ValueError as error:
        return _fail(str(error))


async def get_medication_log(days: int) -> dict:
    """Returns which doses of the user's morning blood pressure pill were taken and missed over the most recent days.

    Args:
        days: How many of the most recent days to return (1 to 90).
    """
    return analysis.medication_log(days)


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


async def set_week_plan(items: list[PlanItem], tool_context: ToolContext) -> dict:
    """Saves the plan for next week to the board the user sees. Replaces the whole plan, so include every item that should be on it. Use it to make or change the plan, not to answer a question about it. Ticks belong to the user: an item keeps its tick as long as you keep its title.

    Args:
        items: Four to seven small, concrete actions spread across the week.
    """
    if not items:
        return _fail("A plan needs at least one item.")
    if len(items) > MAX_PLAN_ITEMS:
        return _fail(f"A plan can have at most {MAX_PLAN_ITEMS} items.")
    previous = tool_context.state.get("plan")
    # The model cannot pass "done", and this call replaces the whole plan. A tick is something
    # the user did on the board, so an item that stays on the plan keeps it.
    ticked = _ticked_titles(previous)
    saved = []
    for number, raw in enumerate(items, start=1):
        item = raw if isinstance(raw, PlanItem) else PlanItem.model_validate(raw)
        title = _clean(item.title, _TITLE_CHARS)
        if not title:
            return _fail(f"Item {number} needs a title.")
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
    tool_context.state["plan"] = {
        "week_of": next_week_start(),
        "items": saved,
        "updated_by": "agent",
        "revision": _next_revision(previous),
    }
    return {
        "status": "saved",
        "week_of": next_week_start(),
        "items_saved": len(saved),
        "ticks_kept": sum(1 for entry in saved if entry["done"]),
    }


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


async def update_goal(goal: GoalName, target: float, tool_context: ToolContext) -> dict:
    """Changes one of the user's goals. The app asks the user to approve first, and the user may adjust the number. Nothing changes until the result says "updated".

    Args:
        goal: Which goal to change: steps (per day), sleep_hours (per night) or active_minutes (per day).
        target: The new target.
    """
    if goal not in GOAL_RULES:
        return _fail(f"Unknown goal {goal!r}. Choose one of: {', '.join(GOAL_RULES)}.")
    rule = GOAL_RULES[goal]
    goals = current_goals(tool_context.state)
    current = goals[goal]
    confirmation = tool_context.tool_confirmation

    if confirmation is None:
        problem = _goal_problem(goal, target)
        if problem:
            return _fail(problem)
        proposed = _normalize_goal(goal, target)
        if proposed == current:
            return {"status": "unchanged", "goal": goal, "target": current, "note": "That is already the goal."}
        tool_context.request_confirmation(
            hint=f"Change your {rule['label']} from {current:,} to {proposed:,} {rule['unit']}?",
            payload={
                "kind": "goal",
                "goal": goal,
                "current": current,
                "target": proposed,
                "unit": rule["unit"],
                "min": rule["min"],
                "max": rule["max"],
            },
        )
        return {
            "status": "awaiting_approval",
            "note": "The user has been asked to approve this change. Nothing has changed yet.",
        }

    if not confirmation.confirmed:
        return {
            "status": "declined",
            "goal": goal,
            "target": current,
            "note": "The user declined. Nothing was changed.",
        }

    final = target
    edited = confirmation.payload.get("target") if isinstance(confirmation.payload, dict) else None
    if edited is not None:
        final = edited  # the user adjusted the number on the approval card
    problem = _goal_problem(goal, final)  # the approved value came from the client, so check it too
    if problem:
        return _fail(f"{problem} Nothing was changed.")
    final = _normalize_goal(goal, final)
    tool_context.state["goals"] = {**goals, goal: final}
    return {
        "status": "updated",
        "goal": goal,
        "previous": current,
        "target": final,
        "unit": rule["unit"],
        "adjusted_by_user": edited is not None and _normalize_goal(goal, target) != final,
    }


def _reminder_problem(title: str, time: Any, days: Any) -> str | None:
    if not title:
        return "A reminder needs a title."
    if not isinstance(time, str) or not _TIME_RE.match(time):
        return "The time must be in 24-hour HH:MM form, for example 08:00."
    if days not in ("daily", "weekdays", "weekends"):
        return "Days must be one of: daily, weekdays, weekends."
    return None


async def add_reminder(title: str, time: str, days: ReminderDays, tool_context: ToolContext) -> dict:
    """Adds a reminder to the user's list. The app asks the user to approve first, and the user may adjust it. Nothing is added until the result says "added".

    Args:
        title: What to be reminded of, in a few words.
        time: Time of day in 24-hour HH:MM form, for example 08:00.
        days: When it repeats: daily, weekdays or weekends.
    """
    title = _clean(title, 60)
    confirmation = tool_context.tool_confirmation
    stored = tool_context.state.get("reminders")
    reminders = [r for r in stored if isinstance(r, dict)] if isinstance(stored, list) else []

    if confirmation is None:
        problem = _reminder_problem(title, time, days)
        if problem:
            return _fail(problem)
        if len(reminders) >= MAX_REMINDERS:
            return _fail(f"The list already has {MAX_REMINDERS} reminders. Remove one first.")
        tool_context.request_confirmation(
            hint=f"Add a {days} reminder at {time}: {title}?",
            payload={"kind": "reminder", "title": title, "time": time, "days": days},
        )
        return {
            "status": "awaiting_approval",
            "note": "The user has been asked to approve this reminder. Nothing has been added yet.",
        }

    if not confirmation.confirmed:
        return {"status": "declined", "note": "The user declined. Nothing was added."}

    edited = confirmation.payload if isinstance(confirmation.payload, dict) else {}
    final_title = _clean(edited.get("title", title), 60)
    final_time = edited.get("time", time)
    final_days = edited.get("days", days)
    problem = _reminder_problem(final_title, final_time, final_days)  # approved values came from the client
    if problem:
        return _fail(f"{problem} Nothing was added.")
    if len(reminders) >= MAX_REMINDERS:
        return _fail(f"The list already has {MAX_REMINDERS} reminders. Nothing was added.")
    reminder = {"id": f"r-{uuid.uuid4().hex[:8]}", "title": final_title, "time": final_time, "days": final_days}
    tool_context.state["reminders"] = [*reminders, reminder]
    return {
        "status": "added",
        "reminder": reminder,
        "note": "Saved to the reminder list in this demo. No notification is actually scheduled.",
    }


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
