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
"""Shared pure validation and state builders for weekly plans, goals and reminders.

Used identically by the direct host tools (app/tools.py), the Antigravity SDK
wrappers (app/antigravity_agent.py), and the Care-Plan & Approval Coach A2A
specialist agent (app/a2a/specialists.py).
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import dataset as ds

GoalName = Literal["steps", "sleep_hours", "active_minutes"]
ReminderDays = Literal["daily", "weekdays", "weekends"]

MAX_PLAN_ITEMS = 10
MAX_REMINDERS = 10
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MAX_REVISION = 1_000_000_000
_TITLE_CHARS = 60

GOAL_RULES: dict[str, dict[str, Any]] = {
    "steps": {"label": "daily step goal", "unit": "steps", "min": 2000, "max": 20000, "whole": True},
    "sleep_hours": {"label": "nightly sleep goal", "unit": "hours", "min": 6, "max": 9.5, "whole": False},
    "active_minutes": {"label": "daily active minutes goal", "unit": "minutes", "min": 10, "max": 120, "whole": True},
}


def fail(message: str) -> dict[str, Any]:
    return {"status": "error", "error": message}


def clean_text(text: Any, limit: int) -> str:
    """One line of plain text, trimmed to a sensible length."""
    return " ".join(str(text).split())[:limit].strip()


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


def _ticked_titles(plan: Any) -> set[str]:
    """Titles of the items ticked on the plan in shared state, ready to compare.

    Shared state can be written by the browser, so nothing about its shape is assumed:
    only an item that is a dict with a text title and "done" exactly True counts.
    """
    items = plan.get("items") if isinstance(plan, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        clean_text(item["title"], _TITLE_CHARS).casefold()
        for item in items
        if isinstance(item, dict) and item.get("done") is True and isinstance(item.get("title"), str)
    }


def _next_revision(plan: Any) -> int:
    """One more than the revision in shared state, or 1 when that is missing or not a sensible number."""
    revision = plan.get("revision") if isinstance(plan, dict) else None
    if isinstance(revision, int) and not isinstance(revision, bool) and 0 <= revision < _MAX_REVISION:
        return revision + 1
    return 1


def build_week_plan(items: list[PlanItem] | list[dict[str, Any]], previous: Any) -> tuple[dict | None, dict]:
    """Validates plan items, preserves user ticks by title, and returns (plan_dict, tool_result)."""
    if not items:
        return None, fail("A plan needs at least one item.")
    if len(items) > MAX_PLAN_ITEMS:
        return None, fail(f"A plan can have at most {MAX_PLAN_ITEMS} items.")
    # The model cannot pass "done", and this call replaces the whole plan. A tick is something
    # the user did on the board, so an item that stays on the plan keeps it.
    ticked = _ticked_titles(previous)
    saved = []
    for number, raw in enumerate(items, start=1):
        item = raw if isinstance(raw, PlanItem) else PlanItem.model_validate(raw)
        title = clean_text(item.title, _TITLE_CHARS)
        if not title:
            return None, fail(f"Item {number} needs a title.")
        saved.append(
            {
                "id": f"p{number}",
                "day": item.day,
                "title": title,
                "detail": clean_text(item.detail, 160),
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


def current_goals(state: Any) -> dict[str, Any]:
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
        return "error", fail(f"Unknown goal {goal!r}. Choose one of: {', '.join(GOAL_RULES)}.")
    rule = GOAL_RULES[goal]
    goals = current_goals(state)
    current = goals[goal]
    problem = _goal_problem(goal, target)
    if problem:
        return "error", fail(problem)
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
        return None, fail(f"Unknown goal {goal!r}. Choose one of: {', '.join(GOAL_RULES)}.")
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
        return None, fail(f"{problem} Nothing was changed.")
    final = _normalize_goal(goal, final)
    return {**goals, goal: final}, {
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


def _stored_reminders(state: Any) -> list[dict]:
    stored = state.get("reminders") if state is not None else None
    return [r for r in stored if isinstance(r, dict)] if isinstance(stored, list) else []


def prepare_reminder_proposal(title: str, time: str, days: str, state: Any) -> tuple[str, dict[str, Any]]:
    """Checks a proposed reminder. Returns ('error'|'propose', data)."""
    clean_title = clean_text(title, 60)
    problem = _reminder_problem(clean_title, time, days)
    if problem:
        return "error", fail(problem)
    if len(_stored_reminders(state)) >= MAX_REMINDERS:
        return "error", fail(f"The list already has {MAX_REMINDERS} reminders. Remove one first.")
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
    final_title = clean_text(edited.get("title", clean_text(title, 60)), 60)
    final_time = edited.get("time", time)
    final_days = edited.get("days", days)
    problem = _reminder_problem(final_title, final_time, final_days)  # approved values came from the client
    if problem:
        return None, fail(f"{problem} Nothing was added.")
    if len(reminders) >= MAX_REMINDERS:
        return None, fail(f"The list already has {MAX_REMINDERS} reminders. Nothing was added.")
    reminder = {"id": f"r-{uuid.uuid4().hex[:8]}", "title": final_title, "time": final_time, "days": final_days}
    return [*reminders, reminder], {
        "status": "added",
        "reminder": reminder,
        "note": "Saved to the reminder list in this demo. No notification is actually scheduled.",
    }
