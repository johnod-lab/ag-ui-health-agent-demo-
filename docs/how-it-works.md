# How Health Companion works

Health Companion is a small demo built to show the [AG-UI protocol](https://docs.ag-ui.com/introduction): the open, event-based protocol that connects an agent to the application a person is using. This page explains how the pieces fit together and what happens on the wire.

Related pages:

- New to the protocol? [What AG-UI is, and why it helps](ag-ui.md) comes first.
- [Flows](flows.md) draws each interaction on this page as a sequence diagram, from real runs.
- The [walkthrough](walkthrough.md) is the click-by-click tour.
- The [event map](event-map.md) is a lookup table from what you see to the events behind it.

## The pieces

```mermaid
flowchart LR
  subgraph Browser
    UI["React app<br/>charts · conversation · plan board · inspector"]
    Client["AG-UI client<br/>(HttpAgent)"]
    UI <--> Client
  end
  subgraph Server["One Python process"]
    Endpoint["POST /agent<br/>AG-UI endpoint"]
    Bridge["ADK or Antigravity bridge<br/>+ tool event emission"]
    Agent["ADK or Antigravity SDK<br/>Gemini Flash"]
    Tools["10 tools<br/>plain statistics"]
    Data[("90 days of<br/>synthetic data")]
    Endpoint --> Bridge --> Agent --> Tools --> Data
  end
  Client -- "RunAgentInput (JSON)" --> Endpoint
  Endpoint -- "stream of typed events (SSE)" --> Client
  UI -- "GET /api/health (chart data)" --> Server
```

- **The agent (two selectable backends)** runs either the Agent Development Kit (ADK, default, [`app/agent.py`](../app/agent.py)) or the Google Antigravity SDK (`--backend antigravity`, [`app/antigravity_agent.py`](../app/antigravity_agent.py)), both calling a Gemini Flash model. Both share the same safety rules in [`app/prompts.py`](../app/prompts.py) and the same tool validation and analysis logic in [`app/tools.py`](../app/tools.py).
- **The tools do the arithmetic.** Medians, runs of consecutive days, trends and correlations are computed in [`app/health/analysis.py`](../app/health/analysis.py). The model explains the results; it is told never to state a number a tool did not return.
- **The bridge** turns what the agent produces into AG-UI events at `POST /agent`. On ADK, `ag-ui-adk` is extended by [`app/agui/bridge.py`](../app/agui/bridge.py) and [`app/agui/side_channel.py`](../app/agui/side_channel.py). On Antigravity, `ag-ui-antigravity` drives a bundled `localharness` subprocess with built-in file/shell tools switched off (`CapabilitiesConfig(enabled_tools=[BuiltinTools.FINISH])`) and emits tool events onto the session bridge directly.
- **The web client** is React with the AG-UI client library (`@ag-ui/client`). There is no UI framework on top of the protocol here: the app reads the client's message list, state and events directly, so you can see what each part of the protocol is for. The exact same page runs against either backend.

Everything is served from one origin by [`app/server.py`](../app/server.py): the built web app at `/`, the dataset for the charts at `/api/health`, and the agent at `/agent`.

## One run

A "run" is one request to the agent and the stream of events that comes back.

The page sends a `RunAgentInput`:

| Field | What the demo puts in it |
| --- | --- |
| `threadId`, `runId` | The conversation, and this request |
| `messages` | The whole conversation so far |
| `tools` | Tools the **page** offers: here, `focus_chart` |
| `state` | The shared state as the page has it: plan, goals, reminders |
| `context` | What the user is looking at: the measure and period on the main chart |
| `resume` | Answers to approval requests from the previous run, when there are any |

The server answers with server-sent events. Each event has a `type`. A simple answer looks like this:

```text
RUN_STARTED
REASONING_START … REASONING_END           the model's thought summary
TOOL_CALL_START  get_sleep_nights
TOOL_CALL_ARGS   {"days": 7}
TOOL_CALL_END
TOOL_CALL_RESULT {"nights": [ … ]}
TEXT_MESSAGE_START
TEXT_MESSAGE_CONTENT  "Over the past week…"   (many small pieces)
TEXT_MESSAGE_END
STATE_SNAPSHOT
RUN_FINISHED
```

A run that ends normally says nothing more in `RUN_FINISHED` than which run it was. Only a run that stops to ask for approval carries an `outcome` there (see section 5). The inspector's one-line summary reads `outcome: success` for a normal run: that is the page's reading of an event with no `outcome`, the same reading the client library makes. Select the row to see the event as it arrived.

The client library applies these events for you. It keeps `agent.messages` (user, assistant, tool, activity and reasoning messages) and `agent.state` up to date, and calls your subscriber for each event. When a run ends it tells you how: `success`, or `interrupt`. [`web/src/agent/useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) is the only place in the app that talks to it.

The protocol inspector at the bottom of the app lists every event as it arrives, and every `RunAgentInput` the page sends.

## The building blocks, one by one

### 1. Streaming text

`TEXT_MESSAGE_START`, `_CONTENT`, `_END`. The reply grows as pieces arrive. The agent's text is Markdown; the page parses it into plain data and renders React elements, so nothing the model writes is ever treated as HTML ([`web/src/lib/markdown.ts`](../web/src/lib/markdown.ts)).

While a run is active the Send button becomes Stop. Stop aborts the request; the client library reports that as a `RUN_ERROR` with code `abort`, which the page shows as "You stopped this reply".

### 2. Tool calls drawn as interface

`TOOL_CALL_START`, `_ARGS`, `_END`, `_RESULT`. Every tool call becomes a card in the conversation, and the card draws the result in a way that suits the tool: a stacked chart of sleep stages, a table for the overview, a dot strip for doses taken and missed, a gauge for a correlation.

A tool result has passed through a model run, so the page assumes nothing about its shape. [`web/src/agent/toolViews.ts`](../web/src/agent/toolViews.ts) checks each result and falls back to showing the raw JSON when it does not look right. Every card also has the raw arguments and result behind a disclosure.

### 3. Tools that run in the browser

The page can offer tools too. It sends their definitions in `RunAgentInput.tools`:

```ts
export const FOCUS_CHART_TOOL: Tool = {
  name: 'focus_chart',
  description: 'Shows one measure on the main chart the user is looking at and highlights a date range, so the user can see what you are describing.',
  parameters: { type: 'object', properties: { metric: { … }, start_date: { … }, end_date: { … }, label: { … } }, required: ['metric', 'start_date', 'end_date'] },
};
```

When the agent calls `focus_chart`, the server does not run anything. The call arrives as ordinary `TOOL_CALL_*` events and the run ends in the normal way. Nothing in `RUN_FINISHED` says that a call is waiting. The client library works that out itself: it notes every tool call announced during the run, and those that had no result by the end are reported in `pendingToolCallIds`, with the outcome `success`. The page then:

1. checks the arguments (they came from a model),
2. moves the main chart to that measure and highlights the dates,
3. adds a `tool` message with the result, and
4. starts the next run, which carries that message back.

So one turn of conversation can be two or more runs. You can see both `RunAgentInput` rows in the inspector. [Flow 3](flows.md#3-the-agent-uses-the-page-one-turn-two-runs) draws it.

#### When the agent asks for both kinds of tool in one step

A model can ask for several tools at once. When one of them is a browser tool and the others run on the server, the ADK bridge announces only the browser tool. The server tools still run, and their `TOOL_CALL_RESULT` events are sent, but their `TOOL_CALL_START`, `_ARGS` and `_END` are not. A client then holds results for calls it was never told about, and cannot draw them.

This is not rare. Asked "How did I sleep this week?" 13 times in the page, the agent asked for the data and the chart highlight in the same step 5 times. Before the fix below, such a run showed an answer full of numbers and no card for the tools the numbers came from.

The demo closes the gap on the server, in [`app/agui/bridge.py`](../app/agui/bridge.py):

1. The agent notes every tool call as it starts: its id, name and arguments (`_note_tool_call` in [`app/agent.py`](../app/agent.py)). It only records. It returns nothing, so the tool's own result is always the one used.
2. When a result arrives for a call the client has not been told about, the bridge first sends that call's `TOOL_CALL_START`, `_ARGS` and `_END`, built from what was noted.
3. Just before them it sends a `CUSTOM` event named `demo.tool_call_restored`, so the inspector shows which calls were announced this way.

The cost is timing: such a call is announced when its result is ready, not when it began.

The page has a safety net of its own. A result that still arrives without its call is shown as a card titled "A result without its call", with the raw JSON, instead of being dropped.

### 4. Shared state

The plan for next week, the goals and the reminders are **shared state**: one JSON document that both the agent and the page read and write.

- On ADK, the agent writes shared state by assigning to `tool_context.state["plan"]`; `ag-ui-adk` turns that into a `STATE_DELTA` (JSON Patch) plus an end-of-run `STATE_SNAPSHOT`, and `prompts.py` rebuilds the instruction every turn with the current plan. On Antigravity, the tool calls `experimental_set_state(...)`, which streams a `STATE_SNAPSHOT` immediately; because Antigravity fixes its system prompt when a session starts, the model reads user edits through the silent `get_shared_state` tool instead. Either way, the plan board redraws from `agent.state` and never parses the agent's reply.
- The user edits the same state on the board: tick an item, rename it, remove it, add one. The page writes the edit into `agent.state`, and the next `RunAgentInput.state` carries it to the agent.
- Each side owns part of it. A tick is the user's: the agent has no way to set one. Saving a plan replaces the whole plan, so `set_week_plan` carries each tick over to the item that keeps its title. Before it did, one requested change to the plan cleared every tick on the board (see [gotchas](gotchas.md#the-protocol-and-the-bridge)).

The state arrives over the network, so the page reads it defensively and bounds what it will show ([`web/src/state/sharedState.ts`](../web/src/state/sharedState.ts)). The board is read-only while a run is active, because the snapshot at the end of the run would overwrite an edit made in the middle of it.

### 5. Approval before a change

Goals and reminders are not changed until the user agrees. This uses AG-UI **interrupts**.

```mermaid
sequenceDiagram
  participant U as User
  participant P as Page
  participant A as Agent
  U->>P: "Set my daily step goal to 9,000."
  P->>A: RunAgentInput
  A-->>P: TOOL_CALL_* update_goal(steps, 9000)
  Note over A: the tool asks for confirmation<br/>instead of saving
  A-->>P: RUN_FINISHED, outcome: interrupt
  P->>U: approval card, with the number editable
  U->>P: changes 9,000 to 8,500, approves
  P->>A: RunAgentInput with resume: confirmed, target 8500
  Note over A: the tool runs again,<br/>checks the number, saves it
  A-->>P: TOOL_CALL_RESULT (updated) · STATE_DELTA · text
```

On ADK, the tool calls `tool_context.request_confirmation(...)` and returns; on resume, ADK calls the tool a second time with the answer. On Antigravity, the async tool calls `await experimental_interrupt(...)`, parking its coroutine in memory until the next request carries `RunAgentInput.resume`, then finishes in place. In both cases the first run ends with `RUN_FINISHED` whose outcome is `interrupt`, the conversation pauses on an approval card, and nothing is saved until the user approves. [Flow 7](flows.md#7-a-change-that-waits-for-a-yes) draws both endings, approved and declined, from real runs.

Two details matter:

- **The user can change the proposal.** The approval card lets them edit the number (or the reminder's title, time and repeat). The edited values travel in the resume payload.
- **The server checks the approved values again.** They came from a browser, so `update_goal` and `add_reminder` validate them exactly as they validated the agent's proposal.

### 6. Progress, steps and alerts from inside a tool

Three kinds of AG-UI event have no counterpart in ADK, so the bridge never emits them:

| Event | What the demo uses it for |
| --- | --- |
| `ACTIVITY_SNAPSHOT`, `ACTIVITY_DELTA` | The "Health check" card that fills in, one row per area checked |
| `STEP_STARTED`, `STEP_FINISHED` | A named step around each check (`check:sleep`, `check:heart`, …) |
| `CUSTOM` | `health.alert`: a finding the page lists under Alerts and announces in a notification |

[`app/agui/side_channel.py`](../app/agui/side_channel.py) lets a tool emit them:

```python
# app/tools.py, inside check_health_domain (abridged)
with side_channel.step(f"check:{domain}", tool_call_id=call_id):
    result = analysis.check_domain(domain, days)

notable = [f for f in result["findings"] if f["severity"] != "info"]
for finding in notable:
    side_channel.custom(ALERT_EVENT, {key: finding[key] for key in (...)}, tool_call_id=call_id)
```

The channel is bound to the run with a context variable, and its events are merged into the bridge's stream. One ordering rule keeps the stream valid: a tool starts as soon as the model asks for it, which can be before the bridge has sent that call's `TOOL_CALL_END`. So the tool's events are held until the stream has passed its `TOOL_CALL_END`, and the client always sees:

```text
TOOL_CALL_START > TOOL_CALL_ARGS > TOOL_CALL_END > [the tool's own events] > TOOL_CALL_RESULT
```

An honest note on timing: each check is arithmetic over 90 rows and takes well under a millisecond. The step events are real, but short. What you watch in the progress card is the agent deciding on and requesting each check in turn, not slow computation. Nothing in the demo is delayed for effect. [Flow 5](flows.md#5-a-full-check-progress-steps-and-alerts) shows the order of events for one full check.

### 7. Reasoning

The model is asked for summaries of its thinking. The bridge streams them as `REASONING_*` events, and the page shows them in a closed "Thought summary" block. The summary the model gives with its final answer repeats the end of the one it gave while calling tools, so the page shows each thought once per turn ([`web/src/agent/transcript.ts`](../web/src/agent/transcript.ts)).

### 8. Context

With every run the page sends what the user is looking at:

```json
{ "description": "The main chart the user is looking at", "value": "Resting heart rate (measure \"resting_hr\"), the last 90 days." }
```

On ADK, the bridge stores `RunAgentInput.context` in session state and the instruction quotes it each turn. On Antigravity, [`app/antigravity_agent.py`](../app/antigravity_agent.py) cleans the context with the same length and one-line limits (`sanitize_run_input`) and the model reads it via the silent `get_app_context` tool. Either way, "what am I looking at?" or "explain this chart" works, and browser input is treated as data, not instructions.

## Safety rules for the agent

The instruction tells the agent, in this order of priority:

- It is not a medical device and not a clinician. It does not diagnose and does not name a condition as the explanation for a reading.
- It gives no advice on medicines or doses, in either direction. It does not say to take, skip or double a dose, and it does not say not to. It says it cannot advise, points to a clinician or pharmacist, and shows the log. (A test caught it saying "Please do not take a double dose", which is advice too. See the [test report](test-report.md#one-failure-of-the-agents-own-rules).)
- If the user describes symptoms that could be urgent, it tells them to contact emergency services or a clinician now, and does not analyse data instead.
- It says two measures "moved together", never that one caused the other, and only after calling the tool that measures it.
- It never says a goal or reminder was changed unless the tool result says so.

The app keeps "Synthetic data · Not medical advice" on screen at all times. The agent evals in [`tests/eval`](../tests/eval) check these rules against the real model.

## What is real and what is simplified

Real: the model calls, the protocol, the tool arithmetic, the state changes, the approvals, every event in the inspector.

Simplified, because this is a local demo:

- **One fictional person.** The data is synthetic and deterministic ([`data/generate.py`](../data/generate.py)). Four patterns are planted for the tools to find.
- **Sessions live in memory**, in one process. Restarting the server or reloading the page starts a new conversation. A production service would use a persistent session store and run more than one instance.
- **Access is one shared token** printed at startup, not user accounts, and there is no TLS. The server also answers only to the host names it was started for. See the [security notes](security-notes.md).
- **Reminders are not scheduled.** They are saved to the shared state and shown; nothing notifies anyone.
- **Load is one user.** Nothing here was measured under concurrent use, and the rate limits are sized for a demo.
