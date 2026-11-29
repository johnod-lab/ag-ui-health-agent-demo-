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
"""The ADK-to-AG-UI bridge, extended in two ways.

1. Tools can add their own events to a run (see side_channel).

2. Every tool result follows the announcement of its call. When the model asks,
   in one step, for a tool the browser defines and for tools that run on the
   server, the bridge library announces only the browser's tool. The server
   tools still run and their TOOL_CALL_RESULT events are sent, but their
   TOOL_CALL_START, ARGS and END are not, so a client is left holding results for
   calls it was never told about and cannot show them. Here, a result for a call
   the client has not been told about is preceded by that call's START, ARGS and
   END, built from the name and arguments the tool was really called with, and by
   a CUSTOM event that says this happened.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
from collections.abc import AsyncGenerator, Iterable
from dataclasses import dataclass

from ag_ui.core import (
    BaseEvent,
    CustomEvent,
    EventType,
    RunAgentInput,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)
from ag_ui_adk import ADKAgent

from . import side_channel

logger = logging.getLogger(__name__)

# Name of the CUSTOM event sent before a tool call that this module announced itself.
RESTORED_EVENT = "demo.tool_call_restored"

_END = object()


@dataclass
class _Failure:
    error: BaseException


def _announcement(channel: side_channel.SideChannel, tool_call_id: str, skip_names: frozenset[str]) -> list[BaseEvent]:
    """The events that announce a call whose result is about to be sent without them.

    The name and arguments are the ones recorded when the tool started running
    (see agent.py). With no record there is nothing true to say, so nothing is added.
    """
    info = channel.call_info(tool_call_id)
    if info is None:
        logger.warning("A result arrived for tool call %s, which was never announced and has no record.", tool_call_id)
        return []
    name, args = info
    if name in skip_names:
        return []
    return [
        CustomEvent(
            type=EventType.CUSTOM, name=RESTORED_EVENT, value={"toolCallId": tool_call_id, "toolCallName": name}
        ),
        ToolCallStartEvent(type=EventType.TOOL_CALL_START, tool_call_id=tool_call_id, tool_call_name=name),
        ToolCallArgsEvent(
            type=EventType.TOOL_CALL_ARGS,
            tool_call_id=tool_call_id,
            delta=json.dumps(args, ensure_ascii=False, separators=(",", ":"), default=str),
        ),
        ToolCallEndEvent(type=EventType.TOOL_CALL_END, tool_call_id=tool_call_id),
    ]


async def merge_tool_events(
    upstream: AsyncGenerator[BaseEvent, None],
    *,
    known_call_ids: Iterable[str] = (),
    client_tool_names: Iterable[str] = (),
) -> AsyncGenerator[BaseEvent, None]:
    """Yields upstream's events in order, with the events tools emit slotted in.

    A side channel is bound for the duration, so tools running inside upstream can
    emit. Their events are delivered after the TOOL_CALL_END of the call that
    emitted them (see side_channel for why). Before the run's final event,
    anything still held is delivered and any step left open is closed, as the
    protocol requires.

    A TOOL_CALL_RESULT for a call that was not started in this run, and is not one
    of known_call_ids (the calls the client already has, from earlier runs), is
    preceded by the call's missing START, ARGS and END. Tools the client itself
    defines (client_tool_names) are always announced by the bridge library.
    """
    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    announced = set(known_call_ids)
    skip_names = frozenset(client_tool_names)

    # Bind the channel in a copy of the context and consume upstream inside it, so
    # the tasks started for this run (and the tools they call) see the channel and
    # nothing leaks into other requests.
    context = contextvars.copy_context()
    context.run(side_channel.bind, channel)

    async def pump() -> None:
        try:
            async with contextlib.aclosing(upstream) as events:
                async for event in events:
                    kind = event.type
                    call_id = getattr(event, "tool_call_id", None)
                    if kind == EventType.TOOL_CALL_START and call_id:
                        announced.add(call_id)
                    elif kind == EventType.TOOL_CALL_RESULT:
                        if call_id and call_id not in announced:
                            for restored in _announcement(channel, call_id, skip_names):
                                out.put_nowait(restored)
                            announced.add(call_id)
                        channel.release(call_id)
                    elif kind in (EventType.RUN_FINISHED, EventType.RUN_ERROR):
                        channel.close_run()
                    out.put_nowait(event)
                    if kind == EventType.TOOL_CALL_END:
                        channel.release(call_id)
        except Exception as error:  # handed to the consumer below, not swallowed
            out.put_nowait(_Failure(error))
        finally:
            out.put_nowait(_END)

    task = asyncio.get_running_loop().create_task(pump(), context=context)
    try:
        while True:
            item = await out.get()
            if item is _END:
                return
            if isinstance(item, _Failure):
                raise item.error
            yield item
    finally:
        # Reached on normal completion and when the consumer stops early (client disconnect).
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def calls_the_client_has(input: RunAgentInput) -> set[str]:
    """Ids of the tool calls in the messages the client sent: the calls it has already been told about."""
    known: set[str] = set()
    for message in input.messages or []:
        for call in getattr(message, "tool_calls", None) or []:
            known.add(call.id)
    return known


class HealthBridge(ADKAgent):
    """ADKAgent whose run() carries the events tools emit, and announces every call before its result."""

    async def run(self, input: RunAgentInput) -> AsyncGenerator[BaseEvent, None]:
        merged = merge_tool_events(
            super().run(input),
            known_call_ids=calls_the_client_has(input),
            client_tool_names=[tool.name for tool in input.tools or []],
        )
        async with contextlib.aclosing(merged) as events:
            async for event in events:
                yield event
