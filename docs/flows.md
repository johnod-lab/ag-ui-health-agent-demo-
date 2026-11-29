# Flows

How the pieces work together, one interaction at a time.

Every diagram below was drawn from a real run. The events were captured from this demo's server talking to the real model on 2026-11-28, then drawn. The wording of the agent's text changes from run to run. The shape of each flow does not, except where a section says so.

Who is in the diagrams:

| Name | What it is | Code |
| --- | --- | --- |
| **You** | The person using the app | |
| **Page** | The React app and the AG-UI client library | [`web/src`](../web/src) |
| **Server** | One endpoint, `POST /agent`: either the ADK bridge (`ag-ui-adk`, default) or the Antigravity SDK bridge (`ag-ui-antigravity`, `--backend antigravity`) | [`app/server.py`](../app/server.py), [`app/agui`](../app/agui), [`app/antigravity_agent.py`](../app/antigravity_agent.py) |
| **Agent** | The ADK or Antigravity SDK agent and its Gemini Flash model | [`app/agent.py`](../app/agent.py), [`app/antigravity_agent.py`](../app/antigravity_agent.py), [`app/prompts.py`](../app/prompts.py) |
| **Tools** | Plain Python over 90 days of synthetic data | [`app/tools.py`](../app/tools.py) |

A solid arrow is a request or a call. A dashed arrow is something coming back. Names in capitals are AG-UI events; you can watch them arrive in the app's protocol inspector.

New to the protocol? Read [what AG-UI is, and why it helps](ag-ui.md) first.

## 1. Opening the app

Nothing here involves the agent. It is the part that goes wrong first when a demo is moved to another machine, so it comes first.

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    Note over Server: At start: makes a random access token<br/>and prints a link that ends in #35;token=…
    You->>Page: Open the link
    Page->>Server: GET /
    Note over Server: Every request: is it addressed to a<br/>host name this server was started for?
    alt the host name is not on the list
        Server-->>Page: 400 Invalid host header<br/>(names the host, says how to allow it)
    else the host name is on the list
        Server-->>Page: The web app<br/>(it holds no data, so it needs no token)
        Note over Page: Reads the token from the address.<br/>Keeps it in memory only.
        Page->>Server: GET /api/health<br/>with the token in two request headers
        alt the token is right
            Server-->>Page: 90 days of synthetic data
            Note over Page: Draws the charts
        else the token is missing or wrong
            Server-->>Page: 401
            Note over Page: Shows "Open this demo<br/>from its access link"
        end
    end
```

What to notice:

- The part of an address after `#` is never sent to a server. That is why the token rides there: it stays out of request logs.
- The server answers only to the names it was started with. Reached under another name (through a proxy or a preview address, for example), it says `Invalid host header` and names the host to add with `--allow-host`. See [gotchas](gotchas.md#the-page).

In the code: `bind_sockets` and `main` in [`app/server.py`](../app/server.py); `HostCheckMiddleware` and `require_token` in [`app/security.py`](../app/security.py); [`web/src/lib/token.ts`](../web/src/lib/token.ts).

## 2. A question and an answer

The basic run: one request in, a stream of typed events out.

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    participant Agent
    participant Tools
    You->>Page: "How did I sleep over<br/>the last 7 nights?"
    Page->>Server: RunAgentInput<br/>(messages, tools, state, context)
    Server-->>Page: RUN_STARTED
    Server->>Agent: Run the agent
    Agent->>Tools: get_sleep_nights(days=7)<br/>and summarize_metric(…)
    Server-->>Page: TOOL_CALL_START, TOOL_CALL_ARGS,<br/>TOOL_CALL_END (once per call)
    Tools-->>Agent: Numbers computed<br/>from the data
    Server-->>Page: TOOL_CALL_RESULT (once per call)
    Note over Page: Draws each result as a card:<br/>a chart of sleep stages, a summary
    Agent-->>Server: The answer,<br/>a few words at a time
    Server-->>Page: TEXT_MESSAGE_START,<br/>TEXT_MESSAGE_CONTENT ×5,<br/>TEXT_MESSAGE_END
    Note over Page: The reply grows on screen
    Server-->>Page: STATE_SNAPSHOT, RUN_FINISHED
    Page-->>You: The answer and its cards.<br/>Send comes back.
```

What to notice:

- **The tools compute, the model explains.** Every number in the answer comes from a tool result that you can open on its card.
- In this run the model asked for two tools at once. In others it asks for one. The page draws one card per call either way.
- `REASONING_*` events travel in between and carry the model's summary of its thinking. They are left out of the diagrams. The page folds them into a closed "Thought summary" block.

In the code: [`web/src/agent/useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) (the only code that talks to the client library); [`web/src/agent/transcript.ts`](../web/src/agent/transcript.ts) and [`toolViews.ts`](../web/src/agent/toolViews.ts) (messages to cards).

## 3. The agent uses the page: one turn, two runs

The page offers the agent a tool of its own, `focus_chart`. The server never runs it.

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    participant Agent
    participant Tools
    You->>Page: "How did I sleep this week?"
    Page->>Server: RunAgentInput · tools: focus_chart<br/>context: what is on the main chart
    Server-->>Page: RUN_STARTED
    Agent->>Tools: get_sleep_nights,<br/>summarize_metric
    Server-->>Page: TOOL_CALL_START, _ARGS, _END,<br/>then TOOL_CALL_RESULT (as in flow 2)
    Agent-->>Server: Call focus_chart(metric,<br/>start_date, end_date, label)
    Server-->>Page: TOOL_CALL_START focus_chart,<br/>TOOL_CALL_ARGS, TOOL_CALL_END
    Note over Server: Does not run it.<br/>The tool belongs to the page.
    Server-->>Page: RUN_FINISHED<br/>(focus_chart still has no result)
    Note over Page: Checks the arguments (they came from a model).<br/>Switches the main chart to Sleep<br/>and highlights Nov 21 – 27.
    Page->>Server: RunAgentInput, run 2 · messages now<br/>end with a tool message: the result
    Server-->>Page: RUN_STARTED
    Agent-->>Server: The answer
    Server-->>Page: TEXT_MESSAGE_START,<br/>_CONTENT ×5, _END
    Server-->>Page: STATE_SNAPSHOT, RUN_FINISHED
    Page-->>You: The answer, and the chart<br/>pointing at what it describes
```

What to notice:

- One question, two requests. The inspector shows two `RunAgentInput` rows.
- The client library tells the page which calls are still waiting when a run ends. The page runs them, adds a `tool` message for each, and runs again.
- `context` is how "this chart" in a question means something: the page says what is on screen with every run.

In the code: [`web/src/agent/frontendTools.ts`](../web/src/agent/frontendTools.ts) (the tool and the check of its arguments); `runPageTool` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts); `describePage` in [`web/src/App.tsx`](../web/src/App.tsx).

## 4. When one step asks for both kinds of tool

A model can ask for several tools in one step. Sometimes it asks for the page's tool and the server's tools together. In the page, 5 of 13 runs of the question above went this way.

```mermaid
sequenceDiagram
    participant Page
    participant Server
    participant Agent
    participant Tools
    Agent-->>Server: One step: focus_chart,<br/>get_sleep_nights, summarize_metric
    Server-->>Page: TOOL_CALL_START focus_chart,<br/>TOOL_CALL_ARGS
    Note over Server: The bridge library announces only<br/>the page's tool here. The server<br/>tools run all the same.
    loop For each server tool in that step
        Agent->>Tools: The tool runs
        Note over Agent,Tools: As it starts, the agent notes<br/>its call id, name and arguments
        Tools-->>Agent: Result
        Server-->>Page: CUSTOM demo.tool_call_restored
        Server-->>Page: TOOL_CALL_START, TOOL_CALL_ARGS,<br/>TOOL_CALL_END (from what was noted)
        Note over Server: Those two lines are<br/>added by this demo
        Server-->>Page: TOOL_CALL_RESULT
    end
    Server-->>Page: TOOL_CALL_END focus_chart,<br/>RUN_FINISHED
    Note over Page: From here on, as in flow 3:<br/>the page runs focus_chart<br/>and starts run 2
```

What to notice:

- Without the added part, the page would hold results for calls it was never told about, and could not draw them: an answer full of numbers, with no card showing where they came from.
- The cost is timing. Such a call is announced when its result is ready, not when it began.
- The page has a safety net too. A result that still arrives without its call is shown as "A result without its call", not dropped.

In the code: `merge_tool_events` in [`app/agui/bridge.py`](../app/agui/bridge.py); `_note_tool_call` in [`app/agent.py`](../app/agent.py). More in [how it works](how-it-works.md#when-the-agent-asks-for-both-kinds-of-tool-in-one-step) and [gotchas](gotchas.md#4-the-bridge-announces-only-the-browsers-tool-when-a-step-mixes-both-kinds).

## 5. A full check: progress, steps and alerts

Three kinds of event that are not text and not a tool result. The tool sends them itself, while it works.

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    participant Agent
    participant Tools
    You->>Page: "Is anything unusual<br/>in my data this month?"
    Page->>Server: RunAgentInput
    Server-->>Page: RUN_STARTED
    loop Sleep, heart, activity, blood pressure: one at a time
        Agent->>Tools: check_health_domain<br/>(domain, days=30)
        Server-->>Page: TOOL_CALL_START, TOOL_CALL_ARGS,<br/>TOOL_CALL_END
        Tools-)Server: Side channel: progress,<br/>a step, any alerts
        Note over Server: Held until this call's<br/>TOOL_CALL_END has gone out
        Server-->>Page: ACTIVITY_SNAPSHOT (first area)<br/>or ACTIVITY_DELTA (a new row)
        Server-->>Page: STEP_STARTED check:sleep,<br/>STEP_FINISHED check:sleep
        Server-->>Page: ACTIVITY_DELTA (the row is done:<br/>a headline, a count to review)
        Server-->>Page: CUSTOM health.alert (one for<br/>each finding that needs a look)
        Note over Page: The progress card gains a row and fills it in.<br/>Each alert joins the Alerts list, badges its vital<br/>and is counted in one notification.
        Tools-->>Agent: Findings
        Server-->>Page: TOOL_CALL_RESULT
    end
    Agent-->>Server: A summary,<br/>most important first
    Server-->>Page: TEXT_MESSAGE_START,<br/>_CONTENT ×10, _END
    Server-->>Page: STATE_SNAPSHOT, RUN_FINISHED
```

What to notice:

- The progress card is not text from the model. It is an *activity*: a small document the tool creates (`ACTIVITY_SNAPSHOT`) and then patches (`ACTIVITY_DELTA`, a JSON Patch).
- A tool can start before the page has been told about its call. So what a tool emits is held, and goes out in order: after `TOOL_CALL_END`, before `TOOL_CALL_RESULT`.
- Each check takes well under a millisecond. Nothing is slowed down to look busy. What you watch is the agent asking for the checks in turn.

In the code: `check_health_domain` in [`app/tools.py`](../app/tools.py); [`app/agui/side_channel.py`](../app/agui/side_channel.py); [`web/src/agent/alerts.ts`](../web/src/agent/alerts.ts); `ActivityCard` in [`web/src/components/ToolCard.tsx`](../web/src/components/ToolCard.tsx).

## 6. A plan through shared state

The plan never appears in the conversation text. It lives in state that both sides can write.

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    participant Agent
    participant Tools
    You->>Page: "Plan my next week.<br/>Keep it to four small items."
    Page->>Server: RunAgentInput<br/>state: the page's copy
    Agent->>Tools: Read the data first<br/>(events as in flow 2)
    Agent->>Tools: set_week_plan(items)
    Note over Tools: Checks the items,<br/>writes state.plan
    Server-->>Page: TOOL_CALL_RESULT<br/>(status: saved, 4 items)
    Server-->>Page: STATE_DELTA add /plan
    Note over Page: The plan board fills in from state
    Server-->>Page: TEXT_MESSAGE_* ("I have saved four<br/>small actions…"), STATE_SNAPSHOT,<br/>RUN_FINISHED
    You->>Page: Tick the first item<br/>and rename it
    Note over Page: Changes its own copy of the state.<br/>Marks it "Edited by you".<br/>No request is sent.
    You->>Page: "Which item on my plan<br/>is already done?"
    Page->>Server: RunAgentInput<br/>state: now with your edit
    Note over Agent: Its instruction is rebuilt<br/>each turn and quotes<br/>the plan as it is now
    Server-->>Page: TEXT_MESSAGE_*<br/>(names the item as you renamed it)
    Server-->>Page: STATE_SNAPSHOT (your edit<br/>is still there), RUN_FINISHED
```

What to notice:

- State travels both ways: to the page as `STATE_DELTA` and `STATE_SNAPSHOT` events, to the agent in the `state` field of the next request.
- The board is read-only while the agent is working. The state sent at the end of a run would overwrite an edit made in the middle of it.
- A tick belongs to you. The agent cannot set one, and if it saves the plan again, the tool carries each tick over to the item with the same title.
- What comes from the browser is checked: the server reads the plan defensively, and the instruction treats it as data, not as instructions.

In the code: `set_week_plan` in [`app/tools.py`](../app/tools.py); `instruction` in [`app/prompts.py`](../app/prompts.py); [`web/src/state/sharedState.ts`](../web/src/state/sharedState.ts); `editShared` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts).

## 7. A change that waits for a yes

The agent cannot change a goal or add a reminder on its own. The run stops and asks.

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    participant Agent
    participant Tools
    You->>Page: "Set my daily step<br/>goal to 9,000."
    Page->>Server: RunAgentInput
    Agent->>Tools: update_goal<br/>(goal=steps, target=9000)
    Note over Tools: First call: checks 9,000,<br/>asks for confirmation,<br/>changes nothing
    Server-->>Page: TOOL_CALL_START update_goal,<br/>TOOL_CALL_ARGS, TOOL_CALL_END
    Server-->>Page: TOOL_CALL_RESULT<br/>(status: awaiting_approval)
    Server-->>Page: RUN_FINISHED · outcome: interrupt<br/>(the question, the proposal, its limits)
    Note over Page: The tool card becomes an approval card.<br/>"Waiting for you".<br/>The message box is disabled.
    alt You approve, with or without changing the number
        You->>Page: Change 9,000 to 8,500,<br/>then Approve
        Page->>Server: RunAgentInput<br/>resume: confirmed, target 8500
        Server->>Tools: update_goal again, now with your answer
        Note over Tools: Checks 8,500 too<br/>(it came from a browser),<br/>then saves state.goals
        Server-->>Page: TOOL_CALL_RESULT (status: updated,<br/>8,000 to 8,500, adjusted by you)
        Server-->>Page: STATE_DELTA add /goals
        Server-->>Page: TEXT_MESSAGE_*,<br/>STATE_SNAPSHOT, RUN_FINISHED
        Note over Page: The Goals card shows 8,500
    else You decline
        You->>Page: Decline
        Page->>Server: RunAgentInput<br/>resume: not confirmed
        Server-->>Page: TOOL_CALL_RESULT (status: declined)
        Server-->>Page: TEXT_MESSAGE_*,<br/>STATE_SNAPSHOT, RUN_FINISHED
        Note over Page: Nothing changed.<br/>No STATE_DELTA was sent.
    end
```

What to notice:

- The answer travels in the `resume` field of the next request. The original tool call is not proposed again: the resumed run delivers its result.
- While a request is open, the server refuses a new message on that thread (`RUN_ERROR`, code `INTERRUPT_RESUME_REQUIRED`). The page disables the message box instead of letting you find that out.
- The stream also carries a bookkeeping call named `adk_request_confirmation`. The page hides it.

In the code: `update_goal` and `add_reminder` in [`app/tools.py`](../app/tools.py); `readInterrupt` in [`web/src/agent/transcript.ts`](../web/src/agent/transcript.ts); [`web/src/components/ApprovalCard.tsx`](../web/src/components/ApprovalCard.tsx); `answer` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts).

## 8. Stopping a reply

```mermaid
sequenceDiagram
    actor You
    participant Page
    participant Server
    participant Agent
    You->>Page: A question
    Page->>Server: RunAgentInput
    Server-->>Page: RUN_STARTED, TEXT_MESSAGE_START,<br/>TEXT_MESSAGE_CONTENT …
    You->>Page: Stop
    Page-xServer: Closes the connection
    Note over Page: The client library itself reports<br/>RUN_ERROR, code abort. The text that<br/>had arrived stays, marked as stopped.
    Note over Server: The run is cancelled
    You->>Page: The next question
    Page->>Server: RunAgentInput (the history now<br/>holds a question with no reply)
    Note over Agent: Its instruction says: an earlier<br/>message with no reply was stopped.<br/>Answer only the latest.
    Server-->>Page: TEXT_MESSAGE_*, RUN_FINISHED
```

What to notice:

- No event from the server says "stopped". The client library produces the `RUN_ERROR` itself, and the page treats code `abort` as a stop, not a failure.
- Without the rule in the instruction, the agent answers both questions next time.

In the code: `stop` in [`useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts); the rule is in [`app/prompts.py`](../app/prompts.py).

## How these were captured

A short script held each conversation with the server in process, through the same test client the live tests use ([`tests/integration/agui_client.py`](../tests/integration/agui_client.py)), and printed every event in order. Flow 8 was observed in the browser tests instead. To see any of these yourself, open the protocol inspector in the app and send the same message.

The [event map](event-map.md) lists which code handles each event. The [walkthrough](walkthrough.md) shows the same interactions as screenshots.
