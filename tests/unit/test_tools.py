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
"""The agent's tools, called directly with real ADK context objects. No model involved."""

import asyncio

import pytest
from google.adk.agents.invocation_context import InvocationContext
from google.adk.sessions import InMemorySessionService
from google.adk.tools import ToolContext
from google.adk.tools.tool_confirmation import ToolConfirmation

from app import tools
from app.agent import root_agent
from app.agui import side_channel


async def _context(
    state: dict | None = None, *, call_id: str = "call-1", confirmation: ToolConfirmation | None = None
) -> ToolContext:
    """A real ADK tool context over a real in-memory session."""
    service = InMemorySessionService()
    session = await service.create_session(app_name="app", user_id="test-user", state=state or {})
    invocation = InvocationContext(session_service=service, invocation_id="inv-1", agent=root_agent, session=session)
    return ToolContext(invocation, function_call_id=call_id, tool_confirmation=confirmation)


def _plan_items(n: int = 4) -> list[tools.PlanItem]:
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return [
        tools.PlanItem(day=days[i % 7], title=f"Action {i + 1}", detail="Because of the data.", category="sleep")
        for i in range(n)
    ]


# --- Read tools --------------------------------------------------------------


async def test_read_tools_return_analysis_results():
    assert (await tools.get_health_overview())["as_of"] == "2026-11-27"
    assert len((await tools.get_metric_series("steps", 14))["points"]) == 14
    assert len((await tools.get_sleep_nights(7))["nights"]) == 7
    assert (await tools.summarize_metric("sleep_hours", "2026-11-09", "2026-11-17"))["days_with_data"] == 9
    assert (await tools.get_medication_log(28))["doses_taken"] == 18
    assert (await tools.compare_metrics("sleep_hours", "resting_hr", 90, 0))["correlation"] < 0


async def test_read_tools_report_bad_arguments_instead_of_raising():
    assert (await tools.get_metric_series("vibes", 7))["status"] == "error"
    assert "YYYY-MM-DD" in (await tools.summarize_metric("steps", "last week", "today"))["error"]
    assert (await tools.compare_metrics("steps", "vibes", 30, 0))["status"] == "error"
    context = await _context()
    assert (await tools.check_health_domain("horoscope", 30, context))["status"] == "error"


async def test_check_health_domain_returns_the_same_findings_with_or_without_a_channel():
    side_channel.bind(None)
    plain = await tools.check_health_domain("sleep", 30, await _context())
    assert plain["findings"][0]["id"] == "sleep.short_stretch.2026-11-09"

    out: asyncio.Queue = asyncio.Queue()
    side_channel.bind(side_channel.SideChannel(out))
    try:
        with_channel = await tools.check_health_domain("sleep", 30, await _context())
    finally:
        side_channel.bind(None)
    assert with_channel == plain


async def test_check_health_domain_emits_progress_step_and_alert_events():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    side_channel.bind(channel)
    try:
        await tools.check_health_domain("sleep", 30, await _context(call_id="call-sleep"))
        await tools.check_health_domain("activity", 30, await _context(call_id="call-activity"))
        assert out.empty()  # held until each call's TOOL_CALL_END has passed
        channel.release("call-sleep")
        channel.release("call-activity")
    finally:
        side_channel.bind(None)

    events = []
    while not out.empty():
        events.append(out.get_nowait())
    assert [e.type.value for e in events] == [
        # first area checked in this run: card created, MCP provenance + A2A handoff land inside the step...
        "ACTIVITY_SNAPSHOT",
        "STEP_STARTED",
        "CUSTOM",
        "CUSTOM",
        "STEP_FINISHED",
        "ACTIVITY_DELTA",
        "CUSTOM",
        # ...second area: a row is added to the same card.
        "ACTIVITY_DELTA",
        "STEP_STARTED",
        "CUSTOM",
        "CUSTOM",
        "STEP_FINISHED",
        "ACTIVITY_DELTA",
        "CUSTOM",
    ]
    snapshot, _, prov, handoff, _, done, alert = events[:7]
    assert snapshot.activity_type == "health_scan"
    assert snapshot.content["checks"] == [
        {
            "domain": "sleep",
            "label": "Sleep",
            "status": "running",
            "needs_attention": 0,
            "headline": "",
            "agent_id": "sleep-recovery-agent",
            "agent_name": "Sleep & Recovery",
        }
    ]
    assert prov.name == "mcp.tool_provenance"
    assert prov.value["toolCallId"] == "call-sleep" and prov.value["readOnly"] is True
    assert handoff.name == "a2a.handoff"
    assert handoff.value["agentId"] == "sleep-recovery-agent" and handoff.value["a2aState"] == "completed"
    assert [(op.op if hasattr(op, "op") else op["op"]) for op in done.patch] == ["replace", "replace", "replace", "add"]
    assert alert.name == "health.alert"
    assert alert.value["id"] == "sleep.short_stretch.2026-11-09" and alert.value["severity"] == "attention"
    added_row = events[7]
    assert added_row.message_id == snapshot.message_id  # same card
    assert events[1].step_name == "check:sleep" and events[8].step_name == "check:activity"


async def test_a_check_with_nothing_notable_raises_no_alert():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    side_channel.bind(channel)
    try:
        result = await tools.check_health_domain("sleep", 7, await _context(call_id="c"))
        channel.release("c")
    finally:
        side_channel.bind(None)
    assert result["needs_attention"] == 0
    events = []
    while not out.empty():
        events.append(out.get_nowait())
    custom_names = [e.name for e in events if e.type.value == "CUSTOM"]
    assert "health.alert" not in custom_names
    assert custom_names == ["mcp.tool_provenance", "a2a.handoff"]


# --- The weekly plan ---------------------------------------------------------


async def test_set_week_plan_writes_the_plan_to_shared_state():
    context = await _context()
    result = await tools.set_week_plan(_plan_items(4), context)
    assert result == {"status": "saved", "week_of": "2026-11-30", "items_saved": 4, "ticks_kept": 0}
    plan = context.actions.state_delta["plan"]  # what the bridge turns into STATE_DELTA
    assert plan["week_of"] == "2026-11-30" and plan["revision"] == 1 and plan["updated_by"] == "agent"
    assert [item["id"] for item in plan["items"]] == ["p1", "p2", "p3", "p4"]
    assert all(item["done"] is False for item in plan["items"])


async def test_set_week_plan_bumps_the_revision_and_cleans_text():
    context = await _context({"plan": {"revision": 3, "items": []}})
    items = [tools.PlanItem(day="Mon", title="  Walk\n\n20   minutes " + "x" * 100, detail="d", category="activity")]
    await tools.set_week_plan(items, context)
    plan = context.actions.state_delta["plan"]
    assert plan["revision"] == 4
    assert plan["items"][0]["title"].startswith("Walk 20 minutes") and len(plan["items"][0]["title"]) <= 60


async def test_set_week_plan_rejects_empty_and_oversized_plans():
    context = await _context()
    assert (await tools.set_week_plan([], context))["status"] == "error"
    assert (await tools.set_week_plan(_plan_items(11), context))["status"] == "error"
    blank = [tools.PlanItem(day="Mon", title="   ", detail="d", category="other")]
    assert (await tools.set_week_plan(blank, context))["status"] == "error"
    assert "plan" not in context.actions.state_delta


def _board(*items: tuple[str, bool], **extra) -> dict:
    """A plan as the page holds it after the user has worked on the board."""
    return {
        "week_of": "2026-11-30",
        "revision": 2,
        "updated_by": "user",
        "items": [
            {"id": f"p{n}", "day": "Mon", "title": title, "detail": "d", "category": "sleep", "done": done}
            for n, (title, done) in enumerate(items, start=1)
        ],
        **extra,
    }


def _item(title: str, day: str = "Thu") -> tools.PlanItem:
    return tools.PlanItem(day=day, title=title, detail="Because of the data.", category="sleep")


async def test_saving_the_plan_again_keeps_the_ticks_the_user_made():
    # The agent cannot pass "done": the tool replaces the whole plan. A tick is the user's,
    # so an item that stays on the plan keeps it. Seen in a browser test: the agent saved the
    # plan again to answer a question, and the user's tick was gone.
    board = _board(("Take morning pill at 8:00 AM", True), ("Walk the dog twice", False), ("Lights out by 10:30", True))
    context = await _context({"plan": board})
    result = await tools.set_week_plan(
        [_item("Take morning pill at 8:00 AM"), _item("Walk the dog twice"), _item("Lights out by 10:30")], context
    )
    plan = context.actions.state_delta["plan"]
    assert [(item["title"], item["done"]) for item in plan["items"]] == [
        ("Take morning pill at 8:00 AM", True),
        ("Walk the dog twice", False),
        ("Lights out by 10:30", True),
    ]
    assert result == {"status": "saved", "week_of": "2026-11-30", "items_saved": 3, "ticks_kept": 2}
    assert plan["revision"] == 3 and plan["updated_by"] == "agent"


async def test_a_tick_follows_its_item_by_title_whatever_its_place_day_or_spacing():
    board = _board(("Take morning pill at 8:00 AM", True), ("Walk the dog twice", False))
    context = await _context({"plan": board})
    await tools.set_week_plan(
        [_item("A new action"), _item("Walk the dog twice"), _item("  take  morning pill at 8:00 am ", day="Sun")],
        context,
    )
    plan = context.actions.state_delta["plan"]
    assert [(item["title"], item["done"]) for item in plan["items"]] == [
        ("A new action", False),
        ("Walk the dog twice", False),
        ("take morning pill at 8:00 am", True),
    ]


async def test_a_new_plan_has_no_ticks_and_a_dropped_item_takes_its_tick_with_it():
    context = await _context({"plan": _board(("Old action", True))})
    result = await tools.set_week_plan([_item("Something else"), _item("Another thing")], context)
    assert all(item["done"] is False for item in context.actions.state_delta["plan"]["items"])
    assert result["ticks_kept"] == 0


@pytest.mark.parametrize(
    "stored",
    [
        "not a plan",
        ["a", "list"],
        {"items": "not a list", "revision": "abc"},
        {"items": [1, None, "x", {"title": 5, "done": True}, {"done": True}], "revision": -4},
        {"items": [{"title": "Action 1", "done": "yes"}, {"title": "Action 2", "done": 1}], "revision": True},
        {"items": [{"title": ["Action 1"], "done": True}], "revision": 1e400},
    ],
)
async def test_a_plan_of_any_shape_in_shared_state_does_not_break_saving(stored):
    # Shared state can be written by the browser, so the tool assumes nothing about what is there.
    context = await _context({"plan": stored})
    result = await tools.set_week_plan(_plan_items(2), context)
    plan = context.actions.state_delta["plan"]
    assert result == {"status": "saved", "week_of": "2026-11-30", "items_saved": 2, "ticks_kept": 0}
    assert plan["revision"] == 1
    assert all(item["done"] is False for item in plan["items"])


def test_next_week_starts_on_the_monday_after_the_data_ends():
    assert tools.next_week_start() == "2026-11-30"  # the data ends on Friday 2026-11-27


# --- Goals: nothing changes without approval --------------------------------


async def test_update_goal_first_asks_for_approval_and_changes_nothing():
    context = await _context()
    result = await tools.update_goal("steps", 9000, context)
    assert result["status"] == "awaiting_approval"
    assert "goals" not in context.actions.state_delta
    requested = context.actions.requested_tool_confirmations["call-1"]
    assert requested.hint == "Change your daily step goal from 8,000 to 9,000 steps?"
    assert requested.payload == {
        "kind": "goal",
        "goal": "steps",
        "current": 8000,
        "target": 9000,
        "unit": "steps",
        "min": 2000,
        "max": 20000,
    }


async def test_update_goal_applies_after_approval():
    context = await _context(confirmation=ToolConfirmation(confirmed=True))
    result = await tools.update_goal("steps", 9000, context)
    assert result == {
        "status": "updated",
        "goal": "steps",
        "previous": 8000,
        "target": 9000,
        "unit": "steps",
        "adjusted_by_user": False,
    }
    assert context.actions.state_delta["goals"] == {"steps": 9000, "sleep_hours": 7.5, "active_minutes": 30}


async def test_update_goal_uses_the_number_the_user_adjusted_on_the_approval_card():
    context = await _context(confirmation=ToolConfirmation(confirmed=True, payload={"target": 8500}))
    result = await tools.update_goal("steps", 9000, context)
    assert result["target"] == 8500 and result["adjusted_by_user"] is True
    assert context.actions.state_delta["goals"]["steps"] == 8500


async def test_update_goal_declined_changes_nothing():
    context = await _context(confirmation=ToolConfirmation(confirmed=False))
    result = await tools.update_goal("steps", 9000, context)
    assert result["status"] == "declined" and result["target"] == 8000
    assert "goals" not in context.actions.state_delta


@pytest.mark.parametrize("edited", [50_000, -1, "9000", True, None])
async def test_update_goal_validates_the_approved_value_too(edited):
    # The approved payload comes back from the browser, so it gets the same checks.
    payload = {} if edited is None else {"target": edited}
    context = await _context(confirmation=ToolConfirmation(confirmed=True, payload=payload))
    result = await tools.update_goal("steps", 9000, context)
    if edited is None:
        assert result["status"] == "updated" and result["target"] == 9000
    else:
        assert result["status"] == "error" and "Nothing was changed" in result["error"]
        assert "goals" not in context.actions.state_delta


async def test_update_goal_rejects_out_of_range_and_unchanged_targets_before_asking():
    context = await _context()
    assert (await tools.update_goal("steps", 100, context))["status"] == "error"
    assert (await tools.update_goal("sleep_hours", 12, context))["status"] == "error"
    assert (await tools.update_goal("mood", 5, context))["status"] == "error"
    assert (await tools.update_goal("steps", 8000, context))["status"] == "unchanged"
    assert context.actions.requested_tool_confirmations == {}


async def test_goals_already_in_shared_state_are_respected_and_bad_values_ignored():
    assert tools.current_goals({"goals": {"steps": 9500, "sleep_hours": "lots", "active_minutes": True}}) == {
        "steps": 9500,
        "sleep_hours": 7.5,
        "active_minutes": 30,
    }
    context = await _context({"goals": {"steps": 9500}}, confirmation=ToolConfirmation(confirmed=True))
    result = await tools.update_goal("sleep_hours", 8, context)
    assert result["previous"] == 7.5
    assert context.actions.state_delta["goals"] == {"steps": 9500, "sleep_hours": 8.0, "active_minutes": 30}


# --- Reminders ---------------------------------------------------------------


async def test_add_reminder_asks_first_then_adds_after_approval():
    asking = await _context()
    assert (await tools.add_reminder("Take blood pressure pill", "08:00", "daily", asking))[
        "status"
    ] == "awaiting_approval"
    assert "reminders" not in asking.actions.state_delta
    assert asking.actions.requested_tool_confirmations["call-1"].payload == {
        "kind": "reminder",
        "title": "Take blood pressure pill",
        "time": "08:00",
        "days": "daily",
    }

    approved = await _context(confirmation=ToolConfirmation(confirmed=True))
    result = await tools.add_reminder("Take blood pressure pill", "08:00", "daily", approved)
    assert result["status"] == "added"
    assert "No notification is actually scheduled" in result["note"]
    [reminder] = approved.actions.state_delta["reminders"]
    assert (reminder["title"], reminder["time"], reminder["days"]) == ("Take blood pressure pill", "08:00", "daily")


async def test_add_reminder_takes_the_users_edits_and_validates_them():
    edited = await _context(
        confirmation=ToolConfirmation(confirmed=True, payload={"time": "07:30", "days": "weekdays"})
    )
    result = await tools.add_reminder("Pill", "08:00", "daily", edited)
    assert (result["reminder"]["time"], result["reminder"]["days"]) == ("07:30", "weekdays")

    bad = await _context(confirmation=ToolConfirmation(confirmed=True, payload={"time": "25:99"}))
    result = await tools.add_reminder("Pill", "08:00", "daily", bad)
    assert result["status"] == "error" and "reminders" not in bad.actions.state_delta


async def test_add_reminder_declined_and_invalid():
    declined = await _context(confirmation=ToolConfirmation(confirmed=False))
    assert (await tools.add_reminder("Pill", "08:00", "daily", declined))["status"] == "declined"
    context = await _context()
    assert (await tools.add_reminder("Pill", "8am", "daily", context))["status"] == "error"
    assert (await tools.add_reminder("   ", "08:00", "daily", context))["status"] == "error"
    assert (await tools.add_reminder("Pill", "08:00", "sometimes", context))["status"] == "error"
    full = await _context(
        {"reminders": [{"id": f"r{i}", "title": "x", "time": "08:00", "days": "daily"} for i in range(10)]}
    )
    assert "already has 10" in (await tools.add_reminder("One more", "09:00", "daily", full))["error"]
