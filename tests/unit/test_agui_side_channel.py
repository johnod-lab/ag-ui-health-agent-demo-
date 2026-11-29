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
"""Tool-emitted events reach the stream, in the right place, and the stream stays valid."""

import asyncio

import pytest
from ag_ui.core import (
    CustomEvent,
    EventType,
    RunFinishedEvent,
    RunStartedEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)

from app.agui import side_channel
from app.agui.bridge import RESTORED_EVENT, merge_tool_events


def _types(events) -> list[str]:
    return [e.type.value for e in events]


def _drain(queue: asyncio.Queue) -> list:
    items = []
    while not queue.empty():
        items.append(queue.get_nowait())
    return items


def _note(text: str) -> CustomEvent:
    return CustomEvent(type=EventType.CUSTOM, name="test.note", value=text)


# --- SideChannel -------------------------------------------------------------


async def test_events_for_a_tool_call_wait_for_its_tool_call_end():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)

    channel.emit(_note("first"), tool_call_id="call-1")
    channel.emit(_note("second"), tool_call_id="call-1")
    assert out.empty()  # held: the client has not seen TOOL_CALL_END for call-1 yet

    channel.release("call-1")
    assert [e.value for e in _drain(out)] == ["first", "second"]

    channel.emit(_note("third"), tool_call_id="call-1")  # after the END has passed: straight through
    assert [e.value for e in _drain(out)] == ["third"]


async def test_events_without_a_tool_call_go_straight_through():
    out: asyncio.Queue = asyncio.Queue()
    side_channel.SideChannel(out).emit(_note("now"))
    assert [e.value for e in _drain(out)] == ["now"]


async def test_each_tool_call_is_held_separately():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    channel.emit(_note("a"), tool_call_id="call-a")
    channel.emit(_note("b"), tool_call_id="call-b")
    channel.release("call-b")
    assert [e.value for e in _drain(out)] == ["b"]
    channel.release("call-a")
    assert [e.value for e in _drain(out)] == ["a"]


async def test_close_run_delivers_held_events_and_closes_open_steps():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    channel.start_step("check:sleep")  # delivered at once, and never finished by the tool
    channel.emit(_note("held"), tool_call_id="call-never-ended")

    channel.close_run()

    events = _drain(out)
    assert _types(events) == ["STEP_STARTED", "CUSTOM", "STEP_FINISHED"]
    assert events[-1].step_name == "check:sleep"


async def test_step_names_are_unique_while_open_and_reusable_after():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    first = channel.start_step("check:sleep")
    second = channel.start_step("check:sleep")  # the protocol forbids opening a name that is open
    assert (first, second) == ("check:sleep", "check:sleep#2")
    channel.finish_step(first)
    channel.finish_step(second)
    assert channel.start_step("check:sleep") == "check:sleep"
    names = [(e.type.value, e.step_name) for e in _drain(out)]
    assert names == [
        ("STEP_STARTED", "check:sleep"),
        ("STEP_STARTED", "check:sleep#2"),
        ("STEP_FINISHED", "check:sleep"),
        ("STEP_FINISHED", "check:sleep#2"),
        ("STEP_STARTED", "check:sleep"),
    ]


async def test_finishing_a_step_that_is_not_open_emits_nothing():
    out: asyncio.Queue = asyncio.Queue()
    side_channel.SideChannel(out).finish_step("never-started")
    assert out.empty()


async def test_step_context_manager_closes_the_step_when_the_work_raises():
    out: asyncio.Queue = asyncio.Queue()
    side_channel.bind(side_channel.SideChannel(out))
    try:
        with pytest.raises(RuntimeError), side_channel.step("check:heart"):
            raise RuntimeError("the work failed")
    finally:
        side_channel.bind(None)
    assert _types(_drain(out)) == ["STEP_STARTED", "STEP_FINISHED"]


async def test_helpers_do_nothing_without_a_channel():
    side_channel.bind(None)
    assert side_channel.current() is None
    assert side_channel.custom("health.alert", {"x": 1}) is False
    assert side_channel.activity_snapshot("m1", "health_scan", {"checks": []}) is False
    assert side_channel.activity_delta("m1", "health_scan", []) is False
    with side_channel.step("check:sleep"):
        pass  # no channel: the work still runs


async def test_emit_from_a_worker_thread_reaches_the_queue():
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    await asyncio.to_thread(channel.emit, _note("from a thread"))
    event = await asyncio.wait_for(out.get(), timeout=2)
    assert event.value == "from a thread"


# --- merge_tool_events -------------------------------------------------------


def _call(call_id: str, name: str = "check_health_domain") -> list:
    return [
        ToolCallStartEvent(type=EventType.TOOL_CALL_START, tool_call_id=call_id, tool_call_name=name),
        ToolCallArgsEvent(type=EventType.TOOL_CALL_ARGS, tool_call_id=call_id, delta="{}"),
        ToolCallEndEvent(type=EventType.TOOL_CALL_END, tool_call_id=call_id),
    ]


def _result(call_id: str) -> ToolCallResultEvent:
    return ToolCallResultEvent(
        type=EventType.TOOL_CALL_RESULT, message_id=f"m-{call_id}", tool_call_id=call_id, content="{}"
    )


_RUN = {"thread_id": "t1", "run_id": "r1"}


async def test_tool_events_land_between_tool_call_end_and_tool_call_result():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        # The tool starts before the client has been sent its TOOL_CALL_* events:
        # this is the ordering hazard the hold-and-release rule exists for.
        with side_channel.step("check:sleep", tool_call_id="call-1"):
            side_channel.custom("health.alert", {"n": 1}, tool_call_id="call-1")
        for event in _call("call-1"):
            yield event
        yield _result("call-1")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream())]
    assert _types(events) == [
        "RUN_STARTED",
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
        "TOOL_CALL_END",
        "STEP_STARTED",
        "CUSTOM",
        "STEP_FINISHED",
        "TOOL_CALL_RESULT",
        "RUN_FINISHED",
    ]


async def test_a_result_with_no_tool_call_end_in_this_run_still_releases_its_events():
    # A resumed run delivers TOOL_CALL_RESULT for a call that started in the run before.
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        side_channel.custom("health.alert", {"n": 1}, tool_call_id="call-from-earlier-run")
        yield _result("call-from-earlier-run")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream())]
    assert _types(events) == ["RUN_STARTED", "CUSTOM", "TOOL_CALL_RESULT", "RUN_FINISHED"]


# --- A result whose call was never announced ---------------------------------
#
# The sequences below are what the bridge library was seen to send when the model
# asked for a browser tool ("focus_chart") and a server tool in the same step:
# START and ARGS for the browser tool, the server tool's RESULT with no START of
# its own, then the browser tool's END.


async def test_a_result_whose_call_was_never_announced_is_preceded_by_the_call():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        focus = _call("call-focus", "focus_chart")
        yield focus[0]
        yield focus[1]
        # What the agent's before_tool_callback does when the server tool starts running.
        side_channel.note_call("call-sleep", "get_sleep_nights", {"days": 7})
        yield _result("call-sleep")
        yield focus[2]
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream(), client_tool_names=["focus_chart"])]
    assert _types(events) == [
        "RUN_STARTED",
        "TOOL_CALL_START",  # focus_chart
        "TOOL_CALL_ARGS",
        "CUSTOM",  # says the next call was announced here, not by the bridge library
        "TOOL_CALL_START",  # get_sleep_nights
        "TOOL_CALL_ARGS",
        "TOOL_CALL_END",
        "TOOL_CALL_RESULT",
        "TOOL_CALL_END",  # focus_chart
        "RUN_FINISHED",
    ]
    marker, start, args, end, result = events[3:8]
    assert (marker.name, marker.value) == (
        RESTORED_EVENT,
        {"toolCallId": "call-sleep", "toolCallName": "get_sleep_nights"},
    )
    assert (start.tool_call_id, start.tool_call_name) == ("call-sleep", "get_sleep_nights")
    assert (args.tool_call_id, args.delta) == ("call-sleep", '{"days":7}')
    assert end.tool_call_id == result.tool_call_id == "call-sleep"


async def test_the_events_of_an_unannounced_call_still_land_before_its_result():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        side_channel.note_call("call-1", "check_health_domain", {"domain": "sleep", "days": 30})
        with side_channel.step("check:sleep", tool_call_id="call-1"):
            side_channel.custom("health.alert", {"n": 1}, tool_call_id="call-1")
        yield _result("call-1")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream())]
    assert _types(events) == [
        "RUN_STARTED",
        "CUSTOM",
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
        "TOOL_CALL_END",
        "STEP_STARTED",
        "CUSTOM",
        "STEP_FINISHED",
        "TOOL_CALL_RESULT",
        "RUN_FINISHED",
    ]
    assert [e.name for e in events if e.type == EventType.CUSTOM] == [RESTORED_EVENT, "health.alert"]


async def test_a_result_for_a_call_the_client_already_has_is_not_announced_again():
    # A run resumed after an approval: the call was announced in the run before, the
    # tool runs now (so it is recorded now), and only its result is due.
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        side_channel.note_call("call-goal", "update_goal", {"goal": "steps", "target": 9000})
        yield _result("call-goal")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream(), known_call_ids={"call-goal"})]
    assert _types(events) == ["RUN_STARTED", "TOOL_CALL_RESULT", "RUN_FINISHED"]


async def test_a_call_announced_in_this_run_is_not_announced_twice():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        for event in _call("c1", "get_sleep_nights"):
            yield event
        side_channel.note_call("c1", "get_sleep_nights", {"days": 7})
        yield _result("c1")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream())]
    assert _types(events) == [
        "RUN_STARTED",
        "TOOL_CALL_START",
        "TOOL_CALL_ARGS",
        "TOOL_CALL_END",
        "TOOL_CALL_RESULT",
        "RUN_FINISHED",
    ]


async def test_a_result_with_no_record_of_its_call_passes_through_as_it_is():
    # Nothing is known about the call, so nothing is made up for it.
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        yield _result("call-nobody-recorded")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream())]
    assert _types(events) == ["RUN_STARTED", "TOOL_CALL_RESULT", "RUN_FINISHED"]


async def test_a_tool_the_client_defines_is_left_to_the_bridge_library():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        side_channel.note_call("call-focus", "focus_chart", {"metric": "sleep_hours"})
        yield _result("call-focus")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream(), client_tool_names=["focus_chart"])]
    assert _types(events) == ["RUN_STARTED", "TOOL_CALL_RESULT", "RUN_FINISHED"]


async def test_noting_a_call_does_nothing_without_a_channel():
    assert side_channel.current() is None
    assert side_channel.note_call("call-1", "get_sleep_nights", {"days": 7}) is False


async def test_a_step_left_open_is_closed_before_run_finished():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        side_channel.current().start_step("check:activity")
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    events = [e async for e in merge_tool_events(upstream())]
    assert _types(events) == ["RUN_STARTED", "STEP_STARTED", "STEP_FINISHED", "RUN_FINISHED"]


async def test_upstream_events_pass_through_unchanged_and_in_order():
    sent = [
        RunStartedEvent(type=EventType.RUN_STARTED, **_RUN),
        *_call("c1"),
        _result("c1"),
        RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN),
    ]

    async def upstream():
        for event in sent:
            yield event

    received = [e async for e in merge_tool_events(upstream())]
    assert received == sent
    assert all(a is b for a, b in zip(received, sent, strict=True))


async def test_an_upstream_failure_is_raised_to_the_consumer():
    async def upstream():
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        raise RuntimeError("upstream broke")

    received = []
    with pytest.raises(RuntimeError, match="upstream broke"):
        async for event in merge_tool_events(upstream()):
            received.append(event)
    assert _types(received) == ["RUN_STARTED"]


async def test_stopping_early_closes_upstream():
    closed = asyncio.Event()

    async def upstream():
        try:
            yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
            await asyncio.sleep(3600)  # a run that would go on for a long time
        finally:
            closed.set()

    stream = merge_tool_events(upstream())
    assert (await anext(stream)).type == EventType.RUN_STARTED
    await stream.aclose()  # what happens when the browser disconnects or presses Stop
    await asyncio.wait_for(closed.wait(), timeout=2)


async def test_the_channel_does_not_leak_out_of_the_run():
    async def upstream():
        assert side_channel.current() is not None  # visible inside the run
        yield RunStartedEvent(type=EventType.RUN_STARTED, **_RUN)
        yield RunFinishedEvent(type=EventType.RUN_FINISHED, **_RUN)

    side_channel.bind(None)
    _ = [e async for e in merge_tool_events(upstream())]
    assert side_channel.current() is None  # and gone outside it
