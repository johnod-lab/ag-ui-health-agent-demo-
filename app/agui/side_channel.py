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
"""Lets a tool add AG-UI events to the stream of the run it is executing in.

The ADK bridge translates what ADK produces: text, tool calls, state and
reasoning. Three AG-UI event families have no ADK counterpart, so a tool emits
them itself, through this channel:

    ACTIVITY_SNAPSHOT / ACTIVITY_DELTA   structured progress the UI draws as a widget
    STEP_STARTED / STEP_FINISHED         named phases of a run
    CUSTOM                               the application's own events

Ordering. A tool starts running as soon as the model has asked for it, which can
be before the bridge has delivered that tool call's TOOL_CALL_START/ARGS/END to
the client. So events emitted for a tool call are held until the stream has
passed that call's TOOL_CALL_END, and are then delivered in the order they were
emitted. The client always sees:

    TOOL_CALL_START > TOOL_CALL_ARGS > TOOL_CALL_END > [the tool's own events] > TOOL_CALL_RESULT

The channel also keeps a record of each tool call as it starts (its id, name and
arguments). The bridge uses that record when a result arrives for a call the
stream never announced; see bridge.py.

Every event here is the result of work the tool really did. When no channel is
bound (the agent is running outside the AG-UI server, for example under
`agents-cli run`), the helpers do nothing and return False.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
from collections.abc import Iterator
from typing import Any

from ag_ui.core import (
    ActivityDeltaEvent,
    ActivitySnapshotEvent,
    BaseEvent,
    CustomEvent,
    EventType,
    StepFinishedEvent,
    StepStartedEvent,
)

logger = logging.getLogger(__name__)

_current: contextvars.ContextVar[SideChannel | None] = contextvars.ContextVar("agui_side_channel", default=None)
_current_call_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("agui_tool_call_id", default=None)


class SideChannel:
    """Per-run queue of tool-emitted events, merged into the bridge's stream."""

    def __init__(self, out: asyncio.Queue) -> None:
        self._out = out
        self._loop = asyncio.get_running_loop()
        self._passed_end: set[str] = set()  # tool calls whose TOOL_CALL_END the client has
        self._held: dict[str, list[BaseEvent]] = {}
        self._step_names: set[str] = set()  # started and not yet finished, by the emitter
        self._open_on_wire: list[str] = []  # started on the wire and not yet finished there
        self._calls: dict[
            str, tuple[str, dict[str, Any]]
        ] = {}  # tool calls that started running: id -> (name, arguments)
        self.memo: dict[str, Any] = {}  # per-run scratch space for tools

    # --- Tool side ----------------------------------------------------------

    def emit(self, event: BaseEvent, *, tool_call_id: str | None = None) -> None:
        """Adds an event to the run's stream. Safe to call from a worker thread."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._emit(event, tool_call_id)
        else:
            self._loop.call_soon_threadsafe(self._emit, event, tool_call_id)

    def start_step(self, name: str, *, tool_call_id: str | None = None) -> str:
        """Opens a step. Returns the name used, made unique if that name is already open."""
        unique, n = name, 2
        while unique in self._step_names:
            unique, n = f"{name}#{n}", n + 1
        self._step_names.add(unique)
        self.emit(StepStartedEvent(type=EventType.STEP_STARTED, step_name=unique), tool_call_id=tool_call_id)
        return unique

    def finish_step(self, name: str, *, tool_call_id: str | None = None) -> None:
        if name not in self._step_names:
            logger.warning("Ignoring STEP_FINISHED for a step that is not open: %s", name)
            return
        self._step_names.discard(name)
        self.emit(StepFinishedEvent(type=EventType.STEP_FINISHED, step_name=name), tool_call_id=tool_call_id)

    def note_call(self, tool_call_id: str, name: str, args: dict[str, Any]) -> None:
        """Records that a tool call is starting, with the name and arguments it was really called with."""
        self._calls[tool_call_id] = (name, dict(args))

    # --- Stream side (called by the bridge as events pass) ------------------

    def call_info(self, tool_call_id: str) -> tuple[str, dict[str, Any]] | None:
        """The name and arguments recorded for a call, or None if it never started in this run."""
        return self._calls.get(tool_call_id)

    def release(self, tool_call_id: str | None) -> None:
        """The stream has passed this call's TOOL_CALL_END: deliver what was held for it."""
        if not tool_call_id:
            return
        self._passed_end.add(tool_call_id)
        for event in self._held.pop(tool_call_id, []):
            self._deliver(event)

    def close_run(self) -> None:
        """The run is about to end: deliver anything still held and close open steps."""
        for tool_call_id in list(self._held):
            for event in self._held.pop(tool_call_id):
                self._deliver(event)
        # The protocol requires every opened step to be closed before RUN_FINISHED.
        for name in list(self._open_on_wire):
            self._deliver(StepFinishedEvent(type=EventType.STEP_FINISHED, step_name=name))
        self._step_names.clear()

    # --- Internals ----------------------------------------------------------

    def _emit(self, event: BaseEvent, tool_call_id: str | None) -> None:
        if tool_call_id and tool_call_id not in self._passed_end:
            self._held.setdefault(tool_call_id, []).append(event)
        else:
            self._deliver(event)

    def _deliver(self, event: BaseEvent) -> None:
        if event.type == EventType.STEP_STARTED:
            self._open_on_wire.append(event.step_name)
        elif event.type == EventType.STEP_FINISHED:
            if event.step_name not in self._open_on_wire:
                return  # already closed by close_run
            self._open_on_wire.remove(event.step_name)
        self._out.put_nowait(event)


def bind(channel: SideChannel | None) -> None:
    """Makes a channel the current one for this context and the tasks it starts."""
    _current.set(channel)
    if channel is None:
        _current_call_id.set(None)


def current() -> SideChannel | None:
    return _current.get()


def current_call_id() -> str | None:
    """The tool_call_id of the currently executing ADK tool call, if noted."""
    return _current_call_id.get()


def note_call(tool_call_id: str | None, name: str, args: dict[str, Any]) -> bool:
    """Records a tool call that is about to run. Returns False when not running under AG-UI."""
    channel = current()
    if channel is None or not tool_call_id:
        return False
    _current_call_id.set(tool_call_id)
    channel.note_call(tool_call_id, name, args)
    return True


def activity_snapshot(
    message_id: str, activity_type: str, content: dict[str, Any], *, tool_call_id: str | None = None
) -> bool:
    """Creates or replaces an activity message. Returns False when not running under AG-UI."""
    channel = current()
    if channel is None:
        return False
    channel.emit(
        ActivitySnapshotEvent(
            type=EventType.ACTIVITY_SNAPSHOT, message_id=message_id, activity_type=activity_type, content=content
        ),
        tool_call_id=tool_call_id,
    )
    return True


def activity_delta(
    message_id: str, activity_type: str, patch: list[dict[str, Any]], *, tool_call_id: str | None = None
) -> bool:
    """Amends an activity message with a JSON Patch (RFC 6902)."""
    channel = current()
    if channel is None:
        return False
    channel.emit(
        ActivityDeltaEvent(
            type=EventType.ACTIVITY_DELTA, message_id=message_id, activity_type=activity_type, patch=patch
        ),
        tool_call_id=tool_call_id,
    )
    return True


def custom(name: str, value: Any, *, tool_call_id: str | None = None) -> bool:
    """Emits an application-defined event."""
    channel = current()
    if channel is None:
        return False
    channel.emit(CustomEvent(type=EventType.CUSTOM, name=name, value=value), tool_call_id=tool_call_id)
    return True


@contextlib.contextmanager
def step(name: str, *, tool_call_id: str | None = None) -> Iterator[None]:
    """Marks the enclosed work as a named step of the run. Always closes the step."""
    channel = current()
    if channel is None:
        yield
        return
    opened = channel.start_step(name, tool_call_id=tool_call_id)
    try:
        yield
    finally:
        channel.finish_step(opened, tool_call_id=tool_call_id)
