# Health Companion

> **Companion blog series on Medium (Google Cloud):**
> - **Episode 1 (`ep-01`):** [Beyond the Chat Box: Building a Health App on AG-UI with ADK and Google Antigravity](https://medium.com/google-cloud/beyond-the-chat-box-building-a-health-app-on-ag-ui-with-adk-and-google-antigravity-d25052cfa6ed)
> - **Episode 2 (`ep-02`):** [AG-UI + MCP in Practice: Moving Health Companion Off Local Files to Governed Data Tools](https://medium.com/google-cloud/ag-ui-mcp-in-practice-moving-health-companion-off-local-files-to-governed-data-tools-1f5251e1852b)
> - **Episode 3 (`ep-03`):** [AG-UI + A2A Together: Streaming Multi-Agent Handoffs and Approvals Into One Screen](https://medium.com/google-cloud/ag-ui-a2a-together-streaming-multi-agent-handoffs-and-approvals-into-one-screen-8629a673653d)

A personal health monitoring demo built to show the [AG-UI protocol](https://docs.ag-ui.com/introduction): the open, event-based protocol that connects an AI agent to the application a person is using.

You ask about 90 days of wearable and home blood pressure data. The agent answers in streaming text, draws its tool results as charts, points the main chart at what it is describing, fills a weekly plan you can edit, asks before it changes a goal, and raises alerts. A protocol inspector shows every event as it crosses the wire.

![Health Companion after a full check of the data: findings in the conversation, alerts on the left, the protocol inspector along the bottom](docs/screens/04-findings-and-alerts.png)

> **This is a demo, not a health product.** All data is synthetic and describes a fictional person. Nothing here is medical advice, and the app says so on every screen.

**Built with [Google Antigravity](https://antigravity.google).** Its agent wrote the code, the tests and these documents from a plain-language request. A person set the goal, approved the plan and decided what was published. The [test report](docs/test-report.md) says what it ran and what failed along the way.

**Two agent backends, one page.** The server runs either the [Agent Development Kit](https://adk.dev/) (ADK, default) or the [Google Antigravity SDK](https://github.com/google-antigravity/antigravity-sdk-python) (`--backend antigravity`) behind the same AG-UI endpoint and the same React client. Both are tested end to end against the real model.

## What AG-UI is

AG-UI (the Agent–User Interaction protocol) is an open standard for the connection between an AI agent and the application a person is using. The application sends the agent one request. The agent answers with a stream of small, typed events: text, tool calls and their results, changes to shared state, progress, a request for approval. The application decides how to show each one.

That is what lets this demo be more than a chat box. You see what the agent is doing. Results arrive as data the page can draw. You and the agent edit the same plan. Nothing is changed without your yes.

[What AG-UI is, and why it helps](docs/ag-ui.md) explains the protocol in plain terms, where it sits beside MCP and A2A, and what you gain from it.

## What it shows

Each row is one part of AG-UI, and something to type to see it. Open the protocol inspector (the **Protocol** button) and watch the events arrive.

| AG-UI building block | Try this | What happens |
| --- | --- | --- |
| Streaming text and run lifecycle | "How did I sleep this week?" | The reply grows piece by piece. Send turns into Stop while the run is active |
| Tool calls drawn as interface | the same question | The tool's result becomes a card with a chart of sleep stages, not a wall of JSON |
| Tools that run in the browser | the same question, or "Highlight my steps from November 3 to 23 on the chart." | The agent calls `focus_chart`, a tool the page offers. The main chart switches measure and highlights the dates |
| Activity, steps and custom events | "Is anything unusual this month?" | A progress card gains a row per area checked, and findings arrive as alerts outside the conversation |
| Reasoning | any question | A closed "Thought summary" block holds the model's summary of its thinking |
| Shared state | "Plan my next week around what you found." | The plan board fills in from state, not from the reply. Tick or rename an item, then ask about your plan: the agent sees your edits. Ask it to add an item: your ticks stay |
| Approval before a change (interrupts) | "Set my daily step goal to 9,000." | The run pauses. You can change the number, approve or decline. Nothing is saved until you answer |
| Context from the page | pick a measure in the vitals list, then "What am I looking at on the chart right now?" | The page tells the agent what is on screen with every message |

The [walkthrough](docs/walkthrough.md) goes through these with screenshots. The [flows](docs/flows.md) draw each one as a sequence diagram. The [event map](docs/event-map.md) lists the exact events behind each one.

## How it is built

```mermaid
flowchart LR
  B["Browser<br/>React + AG-UI client"] -- "RunAgentInput" --> S["POST /agent"]
  S -- "typed events (SSE)" --> B
  S --> A["ADK or Antigravity SDK<br/>Gemini Flash"] --> T["Tools: plain statistics<br/>over synthetic data"]
```

- **Agent (two selectable backends)**: [Agent Development Kit](https://adk.dev/) (ADK, default) or the Google Antigravity SDK (`--backend antigravity`), both calling a Gemini Flash model. Ten tools read the data or write shared state; both backends run the exact same statistics, validation and safety rules. The tools do the arithmetic; the model explains it and is told never to state a number a tool did not return.
- **Protocol**: either the ADK bridge (`ag-ui-adk`, with a small side channel for activity, steps and alerts) or the Antigravity bridge (`ag-ui-antigravity`, with built-in file/shell tools switched off) serves `POST /agent`.
- **Web client**: React and the AG-UI client library, with no UI kit on top of the protocol, so each part of it is visible in the code. Swapping the backend behind this page took nine lines of frontend glue.
- **One process, one origin**: a FastAPI server serves the built web app, the chart data and the agent.

[How it works](docs/how-it-works.md) explains each part and what goes over the wire. [Flows](docs/flows.md) shows how the parts work together, one interaction at a time, in diagrams drawn from real runs. [Gotchas](docs/gotchas.md) lists what went wrong along the way: version mismatches first, then everything else worth watching for.

## Run it

You need:

- Python 3.11 to 3.13 and [uv](https://docs.astral.sh/uv/)
- Node.js 22 or later
- Access to a Gemini Flash model, through either Vertex AI on a Google Cloud project or a Gemini API key

```bash
# 1. Say how to reach the model
cp .env.example .env        # then edit .env: a project id, or an API key
gcloud auth application-default login   # only for the Vertex AI option

# 2. Install and build
uv sync
npm --prefix web ci --ignore-scripts
npm --prefix web run build

# 3. Start (ADK backend by default, or add --backend antigravity)
uv run python -m app.server
```

The server prints a link that ends in `#token=…`. Open that link. The token is made fresh at every start, so links from an earlier start stop working.

If your machine installs Python packages through a mirror, read [gotchas, entry 12](docs/gotchas.md#12-a-lock-file-remembers-the-package-index-it-was-made-with) before `uv sync`: uv will rewrite `uv.lock` for your mirror.

| Option | What it does |
| --- | --- |
| `--backend adk\|antigravity` | Choose the agent framework behind `POST /agent`: `adk` (default) or `antigravity` (Google Antigravity SDK) |
| `HEALTH_DEMO_BACKEND` | The same as `--backend` (`adk` or `antigravity`) |
| `--data-source mcp\|local` | Where read tools and `/api/health` fetch synthetic data: `mcp` (default, real MCP 2.x server) or `local` (direct JSON) |
| `HEALTH_DEMO_DATA_SOURCE` | The same as `--data-source` (`mcp` or `local`) |
| `--mcp-store sqlite\|bigquery` | Governed read-only store behind `app.mcp.server`: `sqlite` (default, synthetic FHIR R4 SQLite) or `bigquery` (parameterized BigQuery REST) |
| `--mcp-url URL` | Optional Streamable HTTP MCP endpoint (e.g. standalone `app.mcp.server` or MCP Toolbox for Databases) |
| `--sqlite-path PATH` | Optional path to the synthetic FHIR SQLite database |
| `--a2a-mode embedded\|http\|off` | How specialist sub-agents are invoked: `embedded` (default, A2A JSON-RPC 2.0 + SSE over ASGI), `http` (standalone `app.a2a.server`), or `off` |
| `HEALTH_DEMO_A2A_MODE` | The same as `--a2a-mode` (`embedded`, `http`, or `off`) |
| `--a2a-url URL` | Optional standalone A2A specialist hub URL (e.g., `http://127.0.0.1:8770`). Also read from `HEALTH_A2A_URL` |
| `--port 5173` | Port to listen on (default 5173) |
| `--public-host my-workstation.example.com` | Also listen on that host's addresses, so you can open the app from another machine. Default: this machine only. There is no TLS, so use this only on a network you trust |
| `--allow-host name` | Also answer requests addressed to this host name. Repeat it for more names. A leading dot allows every name under a domain: `--allow-host .proxy.example.com`. You need it when the app is reached under a name the server was not started with, for example through a proxy |
| `HEALTH_DEMO_ALLOWED_HOSTS` | The same as `--allow-host`, as a comma-separated list |
| `HEALTH_DEMO_TOKEN` | Use this token (32 characters or more) instead of a fresh one |
| `HEALTH_AGENT_MODEL` | The model id to call (see `.env.example`) |

**If the page says "Invalid host header".** The server answers only to the host names it was started for: this machine, the `--public-host` name, and the addresses it listens on. Anything else is refused, which protects a local server from DNS rebinding. The message names the host that was refused. Start the server again with `--allow-host` and that name.

Model calls are billed to your project or key. A full run of the test suites makes a few dozen short calls.

**Before you change a version.** The protocol and agent libraries are pinned exactly (`google-adk`, `ag-ui-adk`, `ag-ui-antigravity`, `google-antigravity`, `ag-ui-protocol`, `@ag-ui/client`), and the model id is set in `.env`. Several things in this demo depend on how those exact versions behave. [Gotchas](docs/gotchas.md) says which, how you would notice, and what to run after an upgrade.

Every run recorded in the [test report](docs/test-report.md) used the Vertex AI option. The API key option is wired up in the configuration and unit tested there, but no model call was made with it.

## Tests

Nothing in the tests is stubbed. Suites that need the model say so, and are skipped with a reason when no credentials are found.

| Suite | Command | Needs the model | What it covers |
| --- | --- | --- | --- |
| Python unit | `uv run pytest tests/unit` | no | The dataset, the statistics, the tools, the bridge's ordering rules, the server's access controls, the instruction, a guard against stand-in code, and checks on the repository itself (lock files, licence headers) |
| Live protocol and agent rules | `uv run pytest tests/integration -s` | yes | Real runs through `/agent`: event order, state patches, the approval round trip, frontend tools, context, and eight cases for the agent's safety rules |
| Web unit | `npm --prefix web test` | no | Chart maths, Markdown parsing, shared state, transcript building, tool result readers, the event log |
| Browser, page only | `npm --prefix web run e2e -- --project=app` | no | Access link, security headers, charts, keyboard, theme, plan editing, narrow layout |
| Browser, with the agent | `npm --prefix web run e2e -- --project=agent` | yes | Each row of the table above, end to end in Chrome |
| Screenshots | `npm --prefix web run e2e -- --project=screens` | yes | Regenerates `docs/screens` from the running app |

The browser suites build the web app, start the server themselves on a spare port, and drive the Chrome installed on your machine. `npm --prefix web run e2e` runs all three.

The [test report](docs/test-report.md) has the results of the last full run.

## Project layout

```text
app/
  agent.py              the ADK agent: model, tools, planner
  antigravity_agent.py  the Google Antigravity SDK agent: hardened harness, shared tool cores
  prompts.py            shared rules: dynamic prompt for ADK, static prompt + silent tools for Antigravity
  tools.py              10 tools and shared validation/tick logic: 7 read, 3 write (2 ask first)
  health/               the dataset loader, statistics and shared care-plan validators
  mcp/                  governed read-only FHIR R4 SQLite & BigQuery REST MCP server and client
  a2a/                  three specialist A2A agents (JSON-RPC 2.0 + SSE + Agent Cards) and client
  agui/                 the ADK bridge subclass and the side channel for tool events
  server.py             one FastAPI app: /agent (--backend adk|antigravity), /api/health and the web app
  security.py           token check, host name check, rate limit, body limit, response headers
data/
  generate.py         makes the synthetic 90 days (deterministic)
  health_90d.json     its output
web/
  src/agent/          everything that touches the protocol (one hook, plus pure helpers)
  src/components/     the interface
  src/state/          shared state: reading it defensively, editing it
  src/lib/            chart maths, formatting, Markdown, token
  e2e/                Playwright tests
tests/
  unit/  integration/  eval/
docs/
```

The agent code sits in `app/` because the project started from the ADK project template (`agents-cli`). The template's own web server, container file and load tests were removed: this demo serves AG-UI instead and is not deployed anywhere.

## Documentation

| Page | What is in it |
| --- | --- |
| [What AG-UI is, and why it helps](docs/ag-ui.md) | The protocol in plain terms, and what it gives you |
| [How it works](docs/how-it-works.md) | The pieces, one run on the wire, and each building block in turn |
| [MCP governance](docs/mcp-governance.md) | Governed FHIR R4 SQLite & BigQuery REST MCP server, wire provenance, and CLI modes |
| [A2A multi-agent](docs/a2a-multi-agent.md) | Three specialist A2A agents, Agent Cards, lane badges, and cross-protocol `input-required` approvals |
| [Flows](docs/flows.md) | Eight sequence diagrams, drawn from real runs, of how the pieces work together |
| [Event map](docs/event-map.md) | From what you see, to the events behind it, to the code |
| [Walkthrough](docs/walkthrough.md) | A tour of the app with screenshots |
| [Gotchas](docs/gotchas.md) | Version pitfalls first, then everything else to look out for |
| [Security notes](docs/security-notes.md) | What protects the demo server, and what was left out on purpose |
| [Test report](docs/test-report.md) | The results of the last full run, and what the tests found |

## Limits

- **One fictional person, synthetic data.** Four patterns are planted in the data for the tools to find. The data generator and the tools are separate: the tools compute everything from the daily values.
- **A local demo.** Conversations and state live in memory in one process and are gone on restart or page reload. Access is one shared link. There is no TLS. See the [security notes](docs/security-notes.md) for what is in place and what is not.
- **Reminders are not scheduled.** They are saved and shown; nothing notifies anyone.
- **Progress steps are short.** Each check is arithmetic over 90 rows. The progress card shows the agent requesting checks one after another; nothing is delayed for effect.
- **Model output varies.** The wording of answers, and sometimes the tools chosen, differ from run to run. The tests check structure and the numbers fixed by the data.
- **One gap in the ADK bridge is closed here, not upstream.** When the model asks for a browser tool and server tools in one step, the ADK bridge library does not announce the server tools' calls, so this demo's server announces them itself, a little late (see [how it works](docs/how-it-works.md#when-the-agent-asks-for-both-kinds-of-tool-in-one-step)). The Antigravity bridge announces both natively.
- **Not load tested.** Everything here was exercised by one user at a time.

## Licence

Copyright 2026 Google LLC. Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE), and [NOTICE](NOTICE) for the bundled icons and fonts.

This is not an officially supported Google product.
