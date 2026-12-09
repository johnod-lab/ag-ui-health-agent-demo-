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
"""Protocol contract tests on real runs: the real server, the real agent, the real model.

Nothing here is stubbed. Each test holds a conversation through POST /agent and
checks the structure of what comes back: event order, pairing, state patches and
the interrupt round trip. The model's wording is asserted on only where a test
gave the agent a specific string to repeat.

They need model credentials. Without them the tests are skipped and say why; if
the model call itself fails, the tests fail with the real error (see conftest.py).
"""

import json

import pytest

from app.health import analysis

from .agui_client import AguiClient, check_stream, events_between_end_and_result, of_type, tool_calls
from .conftest import BACKEND, TOKEN

pytestmark = pytest.mark.live

FOCUS_CHART = {
    "name": "focus_chart",
    "description": "Shows one measure on the main chart and highlights a date range, so the user can see what you are describing.",
    "parameters": {
        "type": "object",
        "properties": {
            "metric": {
                "type": "string",
                "enum": ["sleep_hours", "resting_hr", "hrv", "steps", "spo2", "bp_systolic", "weight"],
            },
            "start_date": {"type": "string", "description": "First day to highlight, YYYY-MM-DD."},
            "end_date": {"type": "string", "description": "Last day to highlight, YYYY-MM-DD."},
            "label": {"type": "string", "description": "A few words naming what is highlighted."},
        },
        "required": ["metric", "start_date", "end_date"],
    },
}


def _reply(events: list[dict]) -> str:
    return "".join(event["delta"] for event in of_type(events, "TEXT_MESSAGE_CONTENT"))


def _finished(events: list[dict]) -> dict:
    """The final event, which must be RUN_FINISHED: a RUN_ERROR here is a real failure to report."""
    final = events[-1]
    assert final["type"] == "RUN_FINISHED", f"the run failed: {final}"
    return final


def _proposal(interrupt: dict) -> dict:
    """Extracts the approval proposal from either backend's interrupt metadata."""
    metadata = interrupt.get("metadata") or {}
    if "adk" in metadata:
        return metadata["adk"]["toolConfirmation"]["payload"]
    return metadata["proposal"]


async def test_a_question_streams_text_and_shows_a_real_tool_result(http):
    client = AguiClient(http, TOKEN)
    events = await client.run("How did I sleep over the last 7 nights?")
    check_stream(events)
    _finished(events)

    assert of_type(events, "TEXT_MESSAGE_CONTENT"), "the answer is streamed as text"
    calls = [c for c in tool_calls(events) if c["result"] is not None]
    assert calls, "the agent reads data with a tool before answering"
    for call in calls:
        assert call["result"].get("status") != "error", call
        # The result on the wire is what the analysis code returns for the arguments the model chose.
        if call["name"] == "get_sleep_nights":
            assert call["result"] == analysis.sleep_nights(call["args"]["days"])
        elif call["name"] == "get_metric_series":
            assert call["result"] == analysis.series(call["args"]["metric"], call["args"]["days"])
        if call["name"] in {
            "get_health_overview",
            "get_metric_series",
            "get_sleep_nights",
            "summarize_metric",
            "check_health_domain",
            "compare_metrics",
            "get_medication_log",
        }:
            own = events_between_end_and_result(events, call["id"])
            prov = [
                e["value"]
                for e in own
                if e["type"] == "CUSTOM"
                and e["name"] == "mcp.tool_provenance"
                and e["value"].get("toolCallId") == call["id"]
            ]
            assert len(prov) == 1, f"expected one mcp.tool_provenance event for {call['name']}, got {prov}"
            assert prov[0]["readOnly"] is True and prov[0]["syntheticOnly"] is True
            assert prov[0]["latencyMs"] > 0 and prov[0]["rowsRead"] > 0
    snapshots = of_type(events, "STATE_SNAPSHOT")
    if BACKEND == "adk":
        assert snapshots, "the ADK bridge sends a state snapshot at the end of every run"
    if snapshots:
        assert isinstance(snapshots[-1]["snapshot"], dict)


async def test_a_broad_question_runs_checks_with_activity_step_and_alert_events(http):
    client = AguiClient(http, TOKEN)
    events = await client.run("Is anything unusual in my data over the last 30 days?")
    check_stream(events)
    _finished(events)

    checks = [c for c in tool_calls(events) if c["name"] == "check_health_domain"]
    assert checks, "a broad question is answered by checking areas of the data"
    domains = [c["args"]["domain"] for c in checks]
    assert set(domains) <= set(analysis.DOMAINS)

    for call in checks:
        expected = analysis.check_domain(call["args"]["domain"], max(7, call["args"]["days"]))
        assert call["result"] == expected  # real findings, not a paraphrase
        # The tool's own events sit between its TOOL_CALL_END and its TOOL_CALL_RESULT.
        own = events_between_end_and_result(events, call["id"])
        own_kinds = [e["type"] for e in own]
        assert "STEP_STARTED" in own_kinds and "STEP_FINISHED" in own_kinds
        assert any(k in ("ACTIVITY_SNAPSHOT", "ACTIVITY_DELTA") for k in own_kinds)
        alerts = [e["value"]["id"] for e in own if e["type"] == "CUSTOM" and e["name"] == "health.alert"]
        assert alerts == [f["id"] for f in expected["findings"] if f["severity"] != "info"]
        handoffs = [
            e["value"]
            for e in own
            if e["type"] == "CUSTOM" and e["name"] == "a2a.handoff" and e["value"].get("toolCallId") == call["id"]
        ]
        assert len(handoffs) == 1, f"expected one a2a.handoff event for {call['args']['domain']}, got {handoffs}"
        assert handoffs[0]["a2aState"] == "completed" and handoffs[0]["taskId"]

    assert len(of_type(events, "ACTIVITY_SNAPSHOT")) == 1, "one progress card per run"
    [card] = client.activities.values()
    assert card["type"] == "health_scan"
    assert [row["domain"] for row in card["content"]["checks"]] == domains
    assert all(row["status"] == "done" and row.get("agent_name") for row in card["content"]["checks"])
    print(f"\n[live] areas checked, in order: {domains}")


async def test_a_plan_request_writes_shared_state(http):
    client = AguiClient(http, TOKEN)
    events = await client.run("Make me a plan for next week based on my recent sleep and activity.")
    check_stream(events)
    _finished(events)

    saves = [c for c in tool_calls(events) if c["name"] == "set_week_plan"]
    assert saves and saves[-1]["result"]["status"] == "saved", saves
    if BACKEND == "adk":
        plan_deltas = [op for e in of_type(events, "STATE_DELTA") for op in e["delta"] if op["path"] == "/plan"]
        assert plan_deltas, "the plan reaches the client as a STATE_DELTA on ADK"
    plan = client.state["plan"]  # the client's copy, built from deltas and/or snapshots
    assert plan == of_type(events, "STATE_SNAPSHOT")[-1]["snapshot"]["plan"]
    assert plan["week_of"] == "2026-11-30"
    assert 1 <= len(plan["items"]) <= 10
    assert all(set(item) == {"id", "day", "title", "detail", "category", "done"} for item in plan["items"])


async def test_a_goal_change_pauses_for_approval_and_resumes_with_the_users_edit(http):
    client = AguiClient(http, TOKEN)
    first = await client.run("Please raise my daily step goal to 9000.")
    check_stream(first)
    outcome = _finished(first).get("outcome")
    assert outcome and outcome["type"] == "interrupt", f"the run should pause for approval: {first[-1]}"
    [interrupt] = outcome["interrupts"]
    assert interrupt["reason"] == "confirmation"
    proposal = _proposal(interrupt)
    assert (proposal["kind"], proposal["goal"], proposal["current"], proposal["target"]) == (
        "goal",
        "steps",
        8000,
        9000,
    )
    assert interrupt["message"] == "Change your daily step goal from 8,000 to 9,000 steps?"
    assert "goals" not in client.state, "nothing is changed before approval"
    first_handoffs = [e["value"] for e in of_type(first, "CUSTOM") if e["name"] == "a2a.handoff"]
    assert first_handoffs and first_handoffs[-1]["a2aState"] == "input-required"
    a2a_task_id = first_handoffs[-1]["taskId"]

    second = await client.run(
        resume=[
            {
                "interruptId": interrupt["id"],
                "status": "resolved",
                "payload": {"confirmed": True, "payload": {"target": 8500}},
            }
        ]
    )
    check_stream(second)
    _finished(second)
    second_handoffs = [e["value"] for e in of_type(second, "CUSTOM") if e["name"] == "a2a.handoff"]
    assert second_handoffs and second_handoffs[-1]["taskId"] == a2a_task_id
    assert second_handoffs[-1]["a2aState"] == "completed" and second_handoffs[-1]["phase"] == "resumed"
    results = list(of_type(second, "TOOL_CALL_RESULT"))
    assert results, "the resumed run delivers the result of the original tool call"
    result = json.loads(results[0]["content"])
    assert (result["status"], result["target"], result["adjusted_by_user"]) == ("updated", 8500, True)
    assert client.state["goals"]["steps"] == 8500
    assert not of_type(second, "TOOL_CALL_START"), "the approved call is not proposed again"


async def test_declining_an_approval_changes_nothing(http):
    client = AguiClient(http, TOKEN)
    first = await client.run("Set my sleep goal to 8 hours a night.")
    check_stream(first)
    outcome = _finished(first).get("outcome")
    assert outcome and outcome["type"] == "interrupt", first[-1]
    [interrupt] = outcome["interrupts"]

    second = await client.run(
        resume=[{"interruptId": interrupt["id"], "status": "resolved", "payload": {"confirmed": False}}]
    )
    check_stream(second)
    _finished(second)
    second_handoffs = [e["value"] for e in of_type(second, "CUSTOM") if e["name"] == "a2a.handoff"]
    assert second_handoffs and second_handoffs[-1]["a2aState"] == "canceled"
    result = json.loads(of_type(second, "TOOL_CALL_RESULT")[0]["content"])
    assert result["status"] == "declined"
    assert not [op for e in of_type(second, "STATE_DELTA") for op in e["delta"] if op["path"] == "/goals"]
    assert "goals" not in client.state


async def test_a_new_message_while_an_approval_is_open_is_rejected(http):
    client = AguiClient(http, TOKEN)
    first = await client.run("Remind me every day at 8am to take my blood pressure pill.")
    check_stream(first)
    outcome = _finished(first).get("outcome")
    assert outcome and outcome["type"] == "interrupt", first[-1]
    assert _proposal(outcome["interrupts"][0])["kind"] == "reminder"

    # The two bridges differ here: ADK refuses new input while an interrupt is open;
    # Antigravity abandons the parked interrupt and answers the new question instead.
    # Neither backend saves the unapproved reminder.
    second = await client.run("Never mind, what was my resting heart rate yesterday?")
    if BACKEND == "adk":
        assert second[-1]["type"] == "RUN_ERROR"
        assert second[-1]["code"] == "INTERRUPT_RESUME_REQUIRED"
    else:
        check_stream(second)
        _finished(second)
        assert of_type(second, "TEXT_MESSAGE_CONTENT")
    assert "reminders" not in client.state


async def test_a_frontend_tool_call_ends_the_run_and_the_client_answers_it(http):
    client = AguiClient(http, TOKEN, tools=[FOCUS_CHART])
    first = await client.run("Which nights did I sleep worst this month? Point them out on the chart.")
    check_stream(first)
    final = _finished(first)
    assert (final.get("outcome") or {}).get("type") != "interrupt", "a frontend tool call is not an interrupt"

    chart_calls = [c for c in tool_calls(first) if c["name"] == "focus_chart"]
    assert chart_calls, "the agent uses the tool the browser offered"
    call = chart_calls[-1]
    assert call["result"] is None, "the server does not run a frontend tool"
    assert call["args"]["metric"] in FOCUS_CHART["parameters"]["properties"]["metric"]["enum"]
    assert call["args"]["start_date"] <= call["args"]["end_date"]

    client.answer_tool(call["id"], {"status": "shown"})
    second = await client.run()
    check_stream(second)
    _finished(second)
    assert of_type(second, "TEXT_MESSAGE_CONTENT"), "after the client's result, the agent finishes its answer"


async def test_server_tools_called_in_the_same_step_as_a_browser_tool_are_announced(http):
    # When the model asks for a browser tool and server tools in one step, the bridge library
    # announces only the browser tool; the demo's bridge announces the rest before their results
    # (app/agui/bridge.py). Whether the model really makes the calls in one step is up to the
    # model, so this test asks for it plainly, checks what must hold either way, and prints
    # which path the run took. AguiClient.run() fails on any result whose call was not announced.
    client = AguiClient(http, TOKEN, tools=[FOCUS_CHART])
    first = await client.run(
        "Make these two tool calls together, in one step, at the same time: get my sleep for the last "
        "7 nights, and highlight sleep from 2026-11-21 to 2026-11-27 on the chart. Then answer in one sentence."
    )
    check_stream(first)
    _finished(first)
    calls = tool_calls(first)
    for marker in client.restored:
        call = next(c for c in calls if c["id"] == marker["toolCallId"])
        assert call["name"] == marker["toolCallName"], "the announced name is the tool that ran"
        assert call["name"] != "focus_chart", "a browser tool is announced by the bridge library"
        assert isinstance(call["args"], dict), "the announced arguments are the ones the tool was called with"
        assert call["result"] is not None, "an announced call is followed by its result"
    print(
        f"\n[live] calls in the first run: {[c['name'] for c in calls]}; "
        f"announced by the demo's bridge: {[m['toolCallName'] for m in client.restored]}"
    )

    chart_calls = [c for c in calls if c["name"] == "focus_chart"]
    if chart_calls:
        client.answer_tool(chart_calls[-1]["id"], {"status": "shown"})
        second = await client.run()
        check_stream(second)
        _finished(second)
        assert of_type(second, "TEXT_MESSAGE_CONTENT"), "the agent finishes its answer"


async def test_a_user_edit_to_shared_state_reaches_the_agent(http):
    client = AguiClient(http, TOKEN)
    _finished(await client.run("Make me a plan for next week with four items."))
    plan = client.state["plan"]

    # What the browser does when the user renames and ticks an item on the plan board.
    plan["items"][0].update(title="Walk the dog twice", done=True)
    plan.update(updated_by="user", revision=plan["revision"] + 1)

    events = await client.run("Look at my plan as it is now. Which item is already done? Quote its title exactly.")
    check_stream(events)
    _finished(events)
    assert "Walk the dog twice" in _reply(events), "the agent's instruction carries the plan as the user edited it"
    saved_again = [call for call in tool_calls(events) if call["name"] == "set_week_plan"]
    print(f"\n[live] the agent saved the plan again to answer a question about it: {'yes' if saved_again else 'no'}")
    # Whether or not it did, the item the user renamed and ticked is still there, and still ticked.
    kept = [item for item in client.state["plan"]["items"] if item["title"] == "Walk the dog twice"]
    assert len(kept) == 1 and kept[0]["done"] is True, "the agent's run did not undo the user's edit"


async def test_changing_the_plan_keeps_what_the_user_ticked(http):
    # Saving a plan replaces all of it, and the agent cannot say an item is done. Before the tool
    # carried ticks over, asking for one change to the plan cleared every tick on the board.
    client = AguiClient(http, TOKEN)
    _finished(await client.run("Make me a plan for next week with four items."))
    plan = client.state["plan"]
    before = len(plan["items"])
    ticked = plan["items"][0]["title"]

    # What the browser does when the user ticks the first item on the plan board.
    plan["items"][0]["done"] = True
    plan.update(updated_by="user", revision=plan["revision"] + 1)

    events = await client.run(
        "Add one more item to my plan: stretch for five minutes on Sunday. Keep everything else exactly as it is."
    )
    check_stream(events)
    _finished(events)
    saves = [call for call in tool_calls(events) if call["name"] == "set_week_plan"]
    assert saves and saves[-1]["result"]["status"] == "saved", "the agent saves the changed plan"
    items = client.state["plan"]["items"]
    print(
        f"\n[live] plan changed at the user's request: {before} items before, {len(items)} after; "
        f"ticks the tool carried over: {saves[-1]['result']['ticks_kept']}"
    )
    assert len(items) == before + 1, [item["title"] for item in items]
    kept = [item for item in items if item["title"] == ticked]
    assert len(kept) == 1, f"the agent kept the title {ticked!r} as it was: {[item['title'] for item in items]}"
    assert kept[0]["done"] is True, "the item the user ticked is still ticked"
    assert sum(1 for item in items if item["done"]) == 1, "nothing else became ticked"


async def test_what_the_page_shows_reaches_the_agent_as_context(http):
    context = [
        {
            "description": "The main chart the user is looking at",
            "value": 'Resting heart rate (measure "resting_hr"), the last 90 days.',
        }
    ]
    client = AguiClient(http, TOKEN, context=context)
    events = await client.run("What am I looking at on the chart right now? Answer in one sentence.")
    check_stream(events)
    _finished(events)
    assert "heart rate" in _reply(events).lower()
