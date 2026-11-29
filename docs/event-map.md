# Event map

What you see in Health Companion, the AG-UI events or fields behind it, and where the code is. "Bridge" means whichever backend is active: the ADK bridge (`ag-ui-adk`, default) or the Antigravity SDK bridge (`ag-ui-antigravity`, `--backend antigravity`); "client library" means `@ag-ui/client`.

This page is a lookup table. For the same events in the order they travel, see the [flows](flows.md). For what the protocol is, see [what AG-UI is, and why it helps](ag-ui.md).

## From the agent to the page

| What you see | Events | Who emits them | Where the page handles them |
| --- | --- | --- | --- |
| The reply appears piece by piece | `TEXT_MESSAGE_START` · `TEXT_MESSAGE_CONTENT` · `TEXT_MESSAGE_END` | Bridge, from the model's stream | Client library keeps `agent.messages`; [`transcript.ts`](../web/src/agent/transcript.ts) → [`Conversation.tsx`](../web/src/components/Conversation.tsx) |
| "Working" and "Ready" in the top bar, Send turning into Stop | `RUN_STARTED` · `RUN_FINISHED` · `RUN_ERROR` | Bridge | [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) |
| A card for each tool call, with a chart, table or summary | `TOOL_CALL_START` · `TOOL_CALL_ARGS` · `TOOL_CALL_END` · `TOOL_CALL_RESULT` | Bridge | [`toolViews.ts`](../web/src/agent/toolViews.ts) reads the result; [`ToolCard.tsx`](../web/src/components/ToolCard.tsx) and [`ToolFigures.tsx`](../web/src/components/ToolFigures.tsx) draw it |
| The plan board fills in; a goal changes | `STATE_DELTA` (ADK) · `STATE_SNAPSHOT` (both) | Bridge, from `tool_context.state` ([`tools.py`](../app/tools.py)) or `experimental_set_state` ([`antigravity_agent.py`](../app/antigravity_agent.py)) | Client library keeps `agent.state`; [`sharedState.ts`](../web/src/state/sharedState.ts) → [`PlanPanel.tsx`](../web/src/components/PlanPanel.tsx) |
| An approval card; the conversation waits | `RUN_FINISHED` with outcome `interrupt` | Bridge, from `tool_context.request_confirmation` (ADK) or `experimental_interrupt` (Antigravity) | `readInterrupt` in [`transcript.ts`](../web/src/agent/transcript.ts) → [`ApprovalCard.tsx`](../web/src/components/ApprovalCard.tsx) |
| The "Health check" card gains a row per area | `ACTIVITY_SNAPSHOT` · `ACTIVITY_DELTA` (JSON Patch) | `run_domain_check` in [`tools.py`](../app/tools.py), via the [side channel](../app/agui/side_channel.py) (ADK) or session `UIBridge` ([`antigravity_agent.py`](../app/antigravity_agent.py)) | Client library keeps an `activity` message; `ActivityCard` in [`ToolCard.tsx`](../web/src/components/ToolCard.tsx) |
| Named steps in the inspector (`check:sleep`, …) | `STEP_STARTED` · `STEP_FINISHED` | Side channel (ADK) or session `UIBridge` (Antigravity) | [`eventLog.ts`](../web/src/agent/eventLog.ts) → [`Inspector.tsx`](../web/src/components/Inspector.tsx) |
| Alerts in the left column, badges on the vitals, one notification | `CUSTOM` named `health.alert` | Side channel (ADK) or session `UIBridge` (Antigravity) | [`alerts.ts`](../web/src/agent/alerts.ts) → [`VitalsPanel.tsx`](../web/src/components/VitalsPanel.tsx), [`Notifications.tsx`](../web/src/components/Notifications.tsx) |
| "Thought summary" blocks | `REASONING_START` · `REASONING_MESSAGE_START` · `REASONING_MESSAGE_CONTENT` · `REASONING_MESSAGE_END` · `REASONING_END` | Bridge, from the model's thought summaries | Client library keeps `reasoning` messages; [`transcript.ts`](../web/src/agent/transcript.ts) shows each thought once per turn |
| "You stopped this reply" | `RUN_ERROR` with code `abort` | The client library itself, when the request is aborted | [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) |

## From the page to the agent

Everything the page sends is one JSON document, `RunAgentInput`, posted to `/agent`.

| What the user does | Field of `RunAgentInput` | Where the page sets it | Where the server uses it |
| --- | --- | --- | --- |
| Sends a message | `messages` | `send` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) | Bridge → ADK session |
| (nothing: every run) offers a tool that runs in the browser | `tools` | [`frontendTools.ts`](../web/src/agent/frontendTools.ts) | Bridge exposes it to the model through `AGUIToolset` ([`agent.py`](../app/agent.py)) |
| Lets the agent's `focus_chart` call run | a `tool` message in `messages`, on the next run | `runTurn` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts); the tool itself is `runFrontendTool` in [`App.tsx`](../web/src/App.tsx) | Bridge hands the result to the model |
| Ticks, renames, adds or removes a plan item; removes a reminder | `state` | `editShared` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) | ADK merges it into session state and quotes it in [`prompts.py`](../app/prompts.py); Antigravity exposes it via the silent `get_shared_state` tool |
| Approves (with or without changes) or declines | `resume` | `answer` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) | ADK re-runs the tool with `tool_confirmation`; Antigravity resumes the parked `experimental_interrupt` coroutine. Both run the same checks in [`tools.py`](../app/tools.py) |
| Looks at a chart | `context` | `describePage` in [`App.tsx`](../web/src/App.tsx) | ADK quotes it via `page_context_lines` ([`prompts.py`](../app/prompts.py)); Antigravity bounds it in `sanitize_run_input` and exposes it via `get_app_context` |

## The order of events around a tool call

Events a tool emits through the side channel are held until the stream has passed that call's `TOOL_CALL_END`. The page always receives:

```text
TOOL_CALL_START > TOOL_CALL_ARGS > TOOL_CALL_END > ACTIVITY_* / STEP_* / CUSTOM from that tool > TOOL_CALL_RESULT
```

The same order holds for a call the bridge library does not announce (a server tool asked for in the same step as a browser tool; see [how it works](how-it-works.md#when-the-agent-asks-for-both-kinds-of-tool-in-one-step)). The demo's bridge announces it just before its result, with a marker in front:

```text
CUSTOM demo.tool_call_restored > TOOL_CALL_START > TOOL_CALL_ARGS > TOOL_CALL_END > events from that tool > TOOL_CALL_RESULT
```

Any step still open when the run ends is closed before `RUN_FINISHED`, as the protocol requires. Both rules are unit tested in [`tests/unit/test_agui_side_channel.py`](../tests/unit/test_agui_side_channel.py) and checked against the real model in [`tests/integration/test_agui_live.py`](../tests/integration/test_agui_live.py).

## Events the demo receives but does not draw

| Event | Why it is only in the inspector |
| --- | --- |
| `REASONING_ENCRYPTED_VALUE` | Opaque data the model needs to continue its own reasoning. Nothing to show |
| `CUSTOM` named `demo.tool_call_restored` | Sent by this demo's server before a tool call it had to announce itself. The card is drawn from the `TOOL_CALL_*` events that follow it |
| Other `CUSTOM` events | The bridge sends a few of its own for bookkeeping |
| Keys in the state that the bridge manages (names starting with `_ag_ui_`, and `pending_tool_calls`) | The page reads only `plan`, `goals` and `reminders` |
