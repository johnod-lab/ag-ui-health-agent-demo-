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
"""The Health Companion agent.

`root_agent` and `app` are what ADK tooling (`agents-cli run`, `agents-cli eval`,
`agents-cli playground`) loads. The AG-UI server uses `build_agui_app()`, which
is the same agent plus the placeholder for tools the browser defines.
"""

from __future__ import annotations

from typing import Any

from ag_ui_adk import AGUIToolset
from google.adk.agents import Agent
from google.adk.apps import App, ResumabilityConfig
from google.adk.models import Gemini
from google.adk.planners import BuiltInPlanner
from google.adk.tools import BaseTool, ToolContext
from google.genai import types

from . import config, prompts, tools
from .agui import side_channel

config.configure_environment()

AGENT_DESCRIPTION = (
    "Explains a person's own wearable and home blood pressure data, spots changes and helps plan the week."
)


def _note_tool_call(tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> None:
    """Records each tool call as it starts, for the AG-UI bridge (see app/agui/bridge.py).

    It returns nothing, so the tool always runs and its own result is what is used.
    """
    side_channel.note_call(tool_context.function_call_id, tool.name, args)


def build_agent(*, frontend_tools: bool) -> Agent:
    """Builds the agent. With frontend_tools, it can also call tools the browser defines."""
    agent_tools: list = list(tools.ALL_TOOLS)
    if frontend_tools:
        # Replaced on every run by the tools the AG-UI client sent in RunAgentInput.tools.
        agent_tools.append(AGUIToolset())
    return Agent(
        name="root_agent",
        model=Gemini(model=config.model_name(), retry_options=types.HttpRetryOptions(attempts=3)),
        description=AGENT_DESCRIPTION,
        instruction=prompts.instruction,
        tools=agent_tools,
        before_tool_callback=_note_tool_call,
        # Ask the model for summaries of its thinking; the bridge streams them as REASONING events.
        planner=BuiltInPlanner(thinking_config=types.ThinkingConfig(include_thoughts=True)),
    )


def _resumable_app(agent: Agent) -> App:
    # Resumable, so a run can pause for the user's approval and pick up where it stopped.
    return App(name="app", root_agent=agent, resumability_config=ResumabilityConfig(is_resumable=True))


root_agent = build_agent(frontend_tools=False)
app = _resumable_app(root_agent)


def build_agui_app() -> App:
    """The app the AG-UI server runs: the same agent, plus browser-defined tools."""
    return _resumable_app(build_agent(frontend_tools=True))
