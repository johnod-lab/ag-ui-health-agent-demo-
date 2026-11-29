# What AG-UI is, and why it helps

**AG-UI** stands for the Agent–User Interaction protocol. It is an open standard for the connection between an AI agent and the application a person is using.

The short version: the application sends the agent one request, and the agent answers with a stream of small, typed events. "Some text arrived." "A tool was called." "Here is its result." "This piece of shared state changed." "I need your approval." The application decides how to show each one.

This page explains the protocol in plain terms and says what you gain from it, using this demo as the evidence. Statements about the protocol itself come from the [AG-UI documentation](https://docs.ag-ui.com/introduction), read on 2026-11-28, and are quoted where the exact words matter.

## What it is

The documentation's own definition:

> AG-UI is an **open**, **lightweight**, **event-based** protocol that standardizes how AI agents connect to user-facing applications.

And its purpose:

> AG-UI is designed to be the general-purpose, bi-directional connection between a user-facing application and any agentic backend.

In practice it is two things:

| | What it is | In this demo |
| --- | --- | --- |
| **A request** | `RunAgentInput`: the conversation so far, the tools the application offers, the state it shares with the agent, what the user is looking at, and answers to any open approval requests | One `POST /agent` per run |
| **A stream of events back** | Each event has a `type` and a small payload. Text, tool calls, state, reasoning, progress, steps, custom events, and the start and end of the run | Server-sent events on the same connection |

The documentation says it "builds on top of the foundational protocols of the web (HTTP, WebSockets)". Nothing exotic is needed to carry it. Here it is one HTTP endpoint.

What it is not:

- **Not a user interface.** It says nothing about how things look. You build the interface, or use a kit that speaks the protocol.
- **Not an agent framework and not a model.** It connects to those. This demo runs **two** frameworks behind the same page, both calling a Gemini Flash model: the Agent Development Kit (ADK, default) and the Google Antigravity SDK (`--backend antigravity`). Swapping the framework behind the page needed only nine lines of frontend glue (see [benefit 6](#why-it-is-beneficial) and [gotchas, entry 14](gotchas.md#14-differences-between-the-adk-and-antigravity-sdk-bridges-on-the-wire)).
- **Not A2UI.** The names are close. A2UI is a specification for agents to deliver interface widgets. AG-UI is the connection between the application and the agent. The documentation notes that they work together.

## Where it sits

The documentation places AG-UI beside two other open protocols. Each covers a different side of an agent:

| The agent talks to… | Protocol | What it is for |
| --- | --- | --- |
| **The person**, through an application | **AG-UI** | Connecting agents to user-facing applications |
| **Tools and data** | MCP (Model Context Protocol) | Letting agents connect to external systems: tools, workflows, data sources |
| **Other agents** | A2A (Agent to Agent) | How agents coordinate and share work |

They do not compete. An agent can use all three at once.

## The problem it solves

A normal web API works like this: the client asks, the server answers, the client draws the answer, done. The documentation's point is that agents break that model:

> Agentic applications break the simple request/response model that dominated frontend-backend development in the pre-agentic era: a client makes a request, the server returns data, the client renders it, and the interaction ends.

It lists what makes agents different. In its words, agents:

- "are **long‑running** and **stream** intermediate work—often across multi‑turn sessions";
- "are **nondeterministic** and can **control application UI nondeterministically**";
- "simultanously mix **structured + unstructured IO** (e.g. text & voice, alongside tool calls and state updates)";
- "need user-interactive **composition**: e.g. they may call sub‑agents, often recursively".

Without a protocol, every team invents its own way to carry all of that between the agent and the screen. The usual result is a chat box: text streams in, and everything else the agent did stays out of sight.

## Why it is beneficial

Nine things you gain, each with what it looks like in this demo. The [flows](flows.md) show the same things as diagrams.

**1. People can see what the agent is doing.** Tool calls, results and progress are events, so the application can show them as they happen. In this demo every tool call is a card, and a full check fills in a progress card area by area ([flow 5](flows.md#5-a-full-check-progress-steps-and-alerts)).

**2. The application gets structure, not prose to pick apart.** A tool result arrives as data with a type. The page draws seven nights of sleep as a chart of sleep stages instead of hunting for numbers in a paragraph. It also means the numbers shown are the ones the tool computed, not the model's retelling of them ([flow 2](flows.md#2-a-question-and-an-answer)).

**3. People stay in charge of changes.** A run can stop and ask. The person can approve, change the proposal or decline, and the answer travels back in the next request. Here the agent cannot change a goal or add a reminder any other way ([flow 7](flows.md#7-a-change-that-waits-for-a-yes)). A reply can also be stopped ([flow 8](flows.md#8-stopping-a-reply)).

**4. The agent and the application can work on the same thing.** Shared state goes both ways. The agent writes a weekly plan into state and a plan board fills in. You tick or rename an item, and the agent sees your edit with your next message ([flow 6](flows.md#6-a-plan-through-shared-state)).

**5. The agent can act in the interface, on the application's terms.** The application offers tools of its own. Here the agent can point the main chart at the dates it is describing. The page defines that tool, checks its arguments and runs it; the server never does ([flow 3](flows.md#3-the-agent-uses-the-page-one-turn-two-runs)).

**6. One contract, instead of wiring made for one pair.** The agent side and the application side meet at the protocol, not at each other. This demo puts that claim to the test by serving **both** Google ADK (`ag-ui-adk`) and the Google Antigravity SDK (`ag-ui-antigravity`) behind the same React page.

What actually changed on the page to support the second framework: **nine lines of code in two files**, and nothing in any component:

- `readInterrupt` in [`web/src/agent/transcript.ts`](../web/src/agent/transcript.ts) (2 lines): reads an approval proposal from a framework-neutral `metadata.proposal` alongside ADK's `metadata.adk.toolConfirmation.payload`.
- [`web/src/agent/useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) (7 lines): also triggers the plan board's "updated" indicator on `STATE_SNAPSHOT`, because `ag-ui-antigravity` sends `STATE_SNAPSHOT` on state writes whereas `ag-ui-adk` sends `STATE_DELTA` plus an end-of-run snapshot.

Every chart, tool card, progress card, alert, approval form, plan editor and inspector row worked unchanged across all nine Chrome end-to-end tests on both backends (see the [test report](test-report.md)). On the server side, porting to a second framework is real work — the two frameworks differ in how they manage sessions, tools, state and approvals — and the two bridges differ slightly on the wire:

| Behaviour on the wire | ADK (`ag-ui-adk`) | Antigravity SDK (`ag-ui-antigravity`) |
| --- | --- | --- |
| Shared state writes | `STATE_DELTA` + end-of-run `STATE_SNAPSHOT` | `STATE_SNAPSHOT` immediately on write |
| How state & page context reach the model | Rewritten into the system prompt every turn | Fixed session prompt + two silent read tools (`get_shared_state`, `get_app_context`) |
| Approvals (interrupts) | Bookkeeping `adk_request_confirmation` call; proposal in `metadata.adk` | Paused async coroutine (`experimental_interrupt`); `toolCallId` set directly, proposal in `metadata.proposal` |
| New message while approval is open | Rejected (`RUN_ERROR`, `INTERRUPT_RESUME_REQUIRED`) | Parked interrupt is abandoned cleanly; agent answers the new message without saving |
| Server + browser tool in the same step | Bridge omits server `TOOL_CALL_START`; demo restores it | Both announced natively |
| Default built-in tools | None (only the tools you pass) | File, shell, search and subagent tools exist in the harness; switched off here via `CapabilitiesConfig` |

On 2026-11-28 the documentation listed integrations for many agent frameworks (Google ADK, Google Antigravity, LangGraph, CrewAI, Microsoft Agent Framework, AWS Strands Agents, Pydantic AI, LlamaIndex and Mastra among them) and SDKs in several languages. A client does not have to be a web page either:

> The protocol describes an event stream rather than a rendering target, so a terminal, a mobile app, or a chat platform can each act as a client.

**7. It can be debugged and tested.** Everything that happens is one ordered stream. This demo's protocol inspector lists every event and every request, and that is where each fault during development was found. The live tests assert on the order of events, which is a far steadier target than the wording of an answer.

**8. It runs on ordinary web plumbing.** One endpoint, one streamed response. The usual tools still apply: an access token in a request header, a rate limit, a size limit, a content security policy ([security notes](security-notes.md)).

**9. There is room for what the protocol did not foresee.** Custom events carry anything else. Here they carry health alerts, which land in a list and on the vitals, outside the conversation.

## What it does not do for you

- **It does not make the agent right, or safe.** The protocol carries what the agent does. Rules, checks on what comes from the browser, and sign-in are still yours. This demo writes its safety rules down and tests them (see the [test report](test-report.md)); one of them was found broken by a test and fixed.
- **It does not design the interface.** Deciding that a sleep result should be a chart, or what an approval card needs, is still design work.
- **The pieces around it are young and uneven.** Integrations differ in what they pass through and in small wire details. On the ADK bridge, there were no events for progress, steps or alerts, and one step that mixed server and browser tools sent results without their calls; both were worked around. On the Antigravity bridge, shared state and custom interrupts live behind `experimental_*` helpers, state writes arrive as snapshots rather than deltas, reasoning needed an explicit thinking level on the endpoint, and the harness's built-in file and shell tools had to be switched off. Every difference seen in real runs is written up in [gotchas](gotchas.md). Pin versions, and test against the real thing.
- **It is more than a chat box needs.** For plain question and answer, streaming text alone may be enough.

A rule of thumb: the protocol earns its place as soon as the agent uses tools a person should see, changes anything, shares something a person can edit, or works for long enough that silence would be worrying. A health assistant does all four.

## The building blocks, and which ones this demo uses

The documentation lists these building blocks, "today & upcoming". The demo uses seven of them.

| Building block | Used here | Where |
| --- | --- | --- |
| Streaming chat | Yes | [Flow 2](flows.md#2-a-question-and-an-answer), and Stop in [flow 8](flows.md#8-stopping-a-reply) |
| Backend tool rendering | Yes | Every tool result is drawn as a card ([flow 2](flows.md#2-a-question-and-an-answer)) |
| Frontend tool calls | Yes | `focus_chart` ([flow 3](flows.md#3-the-agent-uses-the-page-one-turn-two-runs)) |
| Shared state | Yes | The plan, goals and reminders ([flow 6](flows.md#6-a-plan-through-shared-state)) |
| Interrupts (human in the loop) | Yes | Goals and reminders ([flow 7](flows.md#7-a-change-that-waits-for-a-yes)) |
| Thinking steps | Yes | The "Thought summary" block, and the progress card ([flow 5](flows.md#5-a-full-check-progress-steps-and-alerts)) |
| Custom events | Yes | Health alerts ([flow 5](flows.md#5-a-full-check-progress-steps-and-alerts)) |
| Multimodality | No | Text only |
| Generative UI (static, declarative) | No | The page's components are fixed; the agent does not send interface |
| Sub-agents and composition | No | One agent |
| Agent steering | No | |
| Tool output streaming | No | Tool results arrive whole |

## Read more

- [AG-UI overview](https://docs.ag-ui.com/introduction): the source for this page
- [Core architecture](https://docs.ag-ui.com/concepts/architecture) and [events](https://docs.ag-ui.com/concepts/events) in the AG-UI documentation
- In this repository: [how it works](how-it-works.md), the [flows](flows.md), the [event map](event-map.md) and the [walkthrough](walkthrough.md)
