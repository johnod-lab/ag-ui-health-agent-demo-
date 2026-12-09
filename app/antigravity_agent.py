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
"""The Health Companion agent built on the Google Antigravity SDK (`ag-ui-antigravity`).

This is the second backend behind the same AG-UI endpoint (`POST /agent`) and the
same React page. It uses the same synthetic dataset, the same analysis functions,
the same validation and tick-preservation logic in `app/tools.py`, and the same
safety rules in `app/prompts.py`.

How it differs from the ADK backend:
- Built-in file, shell, search and subagent tools of the Antigravity harness are
  switched off via `CapabilitiesConfig(enabled_tools=[BuiltinTools.FINISH])`, and
  the harness runs in an isolated empty directory.
- System instructions are fixed when a session starts, so shared state and page
  context reach the model through two silent read-only tools (`get_shared_state`
  and `get_app_context`) instead of being rewritten into the prompt every turn.
- Shared state writes emit `STATE_SNAPSHOT` via `experimental_set_state()`.
- Approvals pause the running server tool coroutine with `experimental_interrupt()`
  and resume in place when the client answers through `RunAgentInput.resume`.
"""

import contextlib
import os
import shutil
import tempfile
import weakref
from collections.abc import AsyncGenerator, Iterator
from typing import Any

from ag_ui.core import (
    ActivityDeltaEvent,
    ActivitySnapshotEvent,
    BaseEvent,
    Context,
    CustomEvent,
    EventType,
    RunAgentInput,
    StepFinishedEvent,
    StepStartedEvent,
)
from ag_ui_antigravity import (
    AntigravityAgent,
    UIBridge,
    experimental_get_state,
    experimental_interrupt,
    experimental_set_state,
)
from ag_ui_antigravity.ui_bridge import _CURRENT_BRIDGE, _CURRENT_TOOL_CALL_ID
from google.antigravity import CapabilitiesConfig
from google.antigravity import types as ag_types

from . import config, prompts, tools
from .tools import DomainName, GoalName, PlanItem, ReminderDays

MAX_TOOL_CALLS_PER_TURN = 25

# Per-session scratch state for the progress card (`health_scan`) and open step names.
# Keyed weakly on each session's UIBridge so closed sessions are reclaimed automatically.
_TURN_MEMO: weakref.WeakKeyDictionary[UIBridge, dict[str, Any]] = weakref.WeakKeyDictionary()


def _bridge_memo(bridge: UIBridge) -> dict[str, Any]:
    memo = _TURN_MEMO.get(bridge)
    if memo is None:
        memo = {}
        _TURN_MEMO[bridge] = memo
    return memo


def _clear_bridge_memo(bridge: UIBridge | None) -> None:
    if bridge is not None:
        _TURN_MEMO.pop(bridge, None)


@contextlib.contextmanager
def _bridge_step(bridge: UIBridge, name: str) -> Iterator[None]:
    """Emits STEP_STARTED / STEP_FINISHED directly onto the active Antigravity bridge."""
    memo = _bridge_memo(bridge)
    open_steps: set[str] = memo.setdefault("open_steps", set())
    unique, n = name, 2
    while unique in open_steps:
        unique, n = f"{name}#{n}", n + 1
    open_steps.add(unique)
    bridge.emit(StepStartedEvent(type=EventType.STEP_STARTED, step_name=unique))
    try:
        yield
    finally:
        open_steps.discard(unique)
        bridge.emit(StepFinishedEvent(type=EventType.STEP_FINISHED, step_name=unique))


# --- Antigravity tool wrappers (reuse the exact core logic in app/tools.py) --


async def check_health_domain(domain: DomainName, days: int) -> dict:
    """Checks one area of the user's data for changes from their usual levels and returns the findings with dates and evidence.

    Args:
        domain: The area to check: sleep, heart, activity or blood_pressure.
        days: How many of the most recent days to look at (7 to 90). Use 30 for "this month".
    """
    bridge = _CURRENT_BRIDGE.get()
    if bridge is None:
        return await tools.run_domain_check_async(domain, days)
    return await tools.run_domain_check_async(
        domain,
        days,
        memo=_bridge_memo(bridge),
        emit_activity_snapshot=lambda mid, atype, content: bridge.emit(
            ActivitySnapshotEvent(
                type=EventType.ACTIVITY_SNAPSHOT, message_id=mid, activity_type=atype, content=content
            )
        ),
        emit_activity_delta=lambda mid, atype, patch: bridge.emit(
            ActivityDeltaEvent(type=EventType.ACTIVITY_DELTA, message_id=mid, activity_type=atype, patch=patch)
        ),
        step_context=lambda name: _bridge_step(bridge, name),
        emit_custom=lambda name, value: bridge.emit(CustomEvent(type=EventType.CUSTOM, name=name, value=value)),
        tool_call_id=_CURRENT_TOOL_CALL_ID.get(),
    )


async def set_week_plan(items: list[PlanItem]) -> dict:
    """Saves the plan for next week to the board the user sees. Replaces the whole plan, so include every item that should be on it. Use it to make or change the plan, not to answer a question about it. Ticks belong to the user: an item keeps its tick as long as you keep its title.

    Args:
        items: Four to seven small, concrete actions spread across the week.
    """
    state = experimental_get_state()
    plan, result = await tools.compose_week_plan_async(
        items,
        state.get("plan"),
        tool_call_id=_CURRENT_TOOL_CALL_ID.get(),
    )
    if plan is not None:
        experimental_set_state({**state, "plan": plan})
    return result


def _parse_confirmation(payload: Any) -> tuple[bool, Any]:
    """Reads the browser's ApprovalAnswer ({confirmed, payload?}) from a resume payload."""
    if isinstance(payload, bool):
        return payload, None
    if isinstance(payload, dict):
        return bool(payload.get("confirmed")), payload.get("payload")
    return False, None


async def update_goal(goal: GoalName, target: float) -> dict:
    """Changes one of the user's goals. The app asks the user to approve first, and the user may adjust the number. Nothing changes until the result says "updated".

    Args:
        goal: Which goal to change: steps (per day), sleep_hours (per night) or active_minutes (per day).
        target: The new target.
    """
    call_id = _CURRENT_TOOL_CALL_ID.get()
    state = experimental_get_state()
    status, data, pending_task = await tools.propose_goal_async(goal, target, state, tool_call_id=call_id)
    if status != "propose":
        return data

    answer = await experimental_interrupt(
        "confirmation",
        message=data["hint"],
        metadata={"proposal": data["payload"]},
    )
    if answer.status == "abandoned":
        await tools.cancel_pending_a2a_task(pending_task, tool="update_goal", tool_call_id=call_id)
        return {
            "status": "abandoned",
            "goal": goal,
            "note": "The user sent a new message instead of answering. Nothing was changed.",
        }
    confirmed, edited = (False, None) if answer.status == "cancelled" else _parse_confirmation(answer.payload)
    latest_state = experimental_get_state()
    new_goals, result = await tools.resolve_goal_async(
        goal,
        target,
        latest_state,
        confirmed=confirmed,
        edited_payload=edited,
        tool_call_id=call_id,
        pending_task=pending_task,
    )
    if new_goals is not None:
        experimental_set_state({**latest_state, "goals": new_goals})
    return result


async def add_reminder(title: str, time: str, days: ReminderDays) -> dict:
    """Adds a reminder to the user's list. The app asks the user to approve first, and the user may adjust it. Nothing is added until the result says "added".

    Args:
        title: What to be reminded of, in a few words.
        time: Time of day in 24-hour HH:MM form, for example 08:00.
        days: When it repeats: daily, weekdays or weekends.
    """
    call_id = _CURRENT_TOOL_CALL_ID.get()
    state = experimental_get_state()
    status, data, pending_task = await tools.propose_reminder_async(
        title, time, days, state, tool_call_id=call_id
    )
    if status != "propose":
        return data

    answer = await experimental_interrupt(
        "confirmation",
        message=data["hint"],
        metadata={"proposal": data["payload"]},
    )
    if answer.status == "abandoned":
        await tools.cancel_pending_a2a_task(pending_task, tool="add_reminder", tool_call_id=call_id)
        return {
            "status": "abandoned",
            "note": "The user sent a new message instead of answering. Nothing was added.",
        }
    confirmed, edited = (False, None) if answer.status == "cancelled" else _parse_confirmation(answer.payload)
    latest_state = experimental_get_state()
    new_reminders, result = await tools.resolve_reminder_async(
        title,
        time,
        days,
        latest_state,
        confirmed=confirmed,
        edited_payload=edited,
        tool_call_id=call_id,
        pending_task=pending_task,
    )
    if new_reminders is not None:
        experimental_set_state({**latest_state, "reminders": new_reminders})
    return result


# Six of the ten tools are pure read functions reused directly from app/tools.py.
ANTIGRAVITY_TOOLS = [
    tools.get_health_overview,
    tools.get_metric_series,
    tools.get_sleep_nights,
    tools.summarize_metric,
    check_health_domain,
    tools.compare_metrics,
    tools.get_medication_log,
    set_week_plan,
    update_goal,
    add_reminder,
]


def build_model_endpoint() -> ag_types.ModelEndpoint:
    """Configures Vertex AI (ADC) or Gemini API key mode, with reasoning summaries enabled."""
    config.configure_environment()
    options = ag_types.GeminiModelOptions(thinking_level=ag_types.ThinkingLevel.MEDIUM)
    use_enterprise = os.environ.get(config.USE_GOOGLE_CLOUD, "True").strip().lower() in ("1", "true", "yes")
    api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not use_enterprise and api_key:
        return ag_types.GeminiAPIEndpoint(api_key=api_key, options=options)
    return ag_types.VertexEndpoint(
        project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
        location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"),
        options=options,
    )


def sanitize_run_input(input_data: RunAgentInput) -> RunAgentInput:
    """Flattens and bounds browser-supplied context entries before handing them to the harness."""
    cleaned = [
        Context(description=e["description"], value=e["value"])
        for e in prompts.sanitize_context_entries(input_data.context)
    ]
    return input_data.model_copy(update={"context": cleaned})


class HealthAntigravityAgent(AntigravityAgent):
    """AntigravityAgent configured for Health Companion: bounded context, per-turn scan cards, temp dir cleanup."""

    def __init__(self, *, owned_dirs: list[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._owned_dirs = owned_dirs

    async def run(self, input_data: RunAgentInput) -> AsyncGenerator[BaseEvent, None]:
        sanitized = sanitize_run_input(input_data)
        saw_interrupt = False
        saw_error = False
        open_calls: set[str] = set()
        try:
            async for event in super().run(sanitized):
                kind = event.type
                if kind == EventType.TOOL_CALL_START and getattr(event, "tool_call_id", None):
                    open_calls.add(event.tool_call_id)
                elif kind == EventType.TOOL_CALL_RESULT and getattr(event, "tool_call_id", None):
                    open_calls.discard(event.tool_call_id)
                elif kind == EventType.RUN_FINISHED:
                    outcome = getattr(event, "outcome", None)
                    if getattr(outcome, "type", None) == "interrupt":
                        saw_interrupt = True
                elif kind == EventType.RUN_ERROR:
                    saw_error = True
                yield event
        finally:
            session = self.session_manager.get(input_data.thread_id)
            bridge = session.bridge if session is not None else None
            # Keep the health-scan card alive while the turn is paused for a browser tool or interrupt;
            # clear it once the turn completes or fails so the next turn gets a fresh progress card.
            still_parked = saw_interrupt or bool(open_calls) or (bridge is not None and bridge.has_pending)
            if saw_error or not still_parked:
                _clear_bridge_memo(bridge)

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            for directory in self._owned_dirs:
                shutil.rmtree(directory, ignore_errors=True)


def build_antigravity_agent() -> HealthAntigravityAgent:
    """Creates a hardened Health Companion agent backed by the Google Antigravity SDK."""
    config.configure_environment()
    workspace_dir = tempfile.mkdtemp(prefix="health_demo_ag_ws_")
    save_dir = tempfile.mkdtemp(prefix="health_demo_ag_save_")
    return HealthAntigravityAgent(
        owned_dirs=[workspace_dir, save_dir],
        model=config.model_name(),
        endpoint=build_model_endpoint(),
        system_instructions=prompts.antigravity_instruction(),
        # Disable every built-in file, shell, search and subagent tool; FINISH is required by the harness.
        capabilities=CapabilitiesConfig(enabled_tools=[ag_types.BuiltinTools.FINISH]),
        tools=ANTIGRAVITY_TOOLS,
        workspaces=[workspace_dir],
        save_dir=save_dir,
        enable_frontend_tools=True,
        enable_ask_question=False,
        experimental_app_context=True,
        experimental_app_state=True,
        max_tool_calls_per_turn=MAX_TOOL_CALLS_PER_TURN,
        session_timeout_seconds=3600,
    )
