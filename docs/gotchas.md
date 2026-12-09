# Gotchas

Things that went wrong, or nearly did, while this demo was built and tested on 2026-11-28 and into the first hour of 2026-11-29 (UTC). Each entry says what you see, why it happens, and what to do. Part 1 is about versions. Part 2 is everything else worth watching for.

Each entry is either something seen in a real run on the versions below, or a caution that says plainly it was not tested. Nothing is carried over from other projects or from memory.

## The versions this was verified on

| What | Version | Where it is fixed |
| --- | --- | --- |
| `google-adk` | 2.15.1 (without `[gcp]`) | `pyproject.toml`, exact pin |
| `ag-ui-adk` (the ADK to AG-UI bridge) | 0.14.0 | `pyproject.toml`, exact pin |
| `ag-ui-antigravity` (the Antigravity SDK to AG-UI bridge) | 0.2.1 | `pyproject.toml`, exact pin |
| `google-antigravity` (bundles the Go `localharness` binary) | 0.1.24 | `pyproject.toml`, exact pin |
| `ag-ui-protocol` (Python types) | 1.0.0 | `pyproject.toml`, exact pin |
| `google-genai` | 2.34.0 | `uv.lock` (comes with ADK) |
| `protobuf` | 7.36.2 | `uv.lock` (needed by `google-antigravity`) |
| FastAPI, Starlette, Uvicorn, Pydantic | 0.165.0, 1.10.0, 0.54.0, 2.14.4 | `uv.lock` |
| pytest, pytest-asyncio | 9.2.0, 1.5.0 | `uv.lock` |
| `@ag-ui/client` | 1.0.5 | `web/package.json`, exact pin |
| React, Vite, TypeScript, Vitest, Playwright | 19.3.1, 8.4.0, 7.0.2, 5.1.2, 1.65.1 | `web/package.json`, exact pins |
| Python | 3.12 in the project environment (`requires-python` is 3.11 to 3.13) | `pyproject.toml` |
| Node, npm | 24.16.0, 11.13.0 | not pinned |
| Chrome | 158 | not pinned |
| `agents-cli` | 0.6.1 | a tool on the build machine, not a dependency |
| `uv` | 0.11.16 | a tool on the build machine, not a dependency |
| Model | a Gemini Flash model on Vertex AI | `HEALTH_AGENT_MODEL` in `.env` (see `.env.example`) |

**The one rule.** If you change `google-adk`, `ag-ui-adk`, `ag-ui-antigravity`, `google-antigravity`, `ag-ui-protocol`, `@ag-ui/client` or the model, run the live tests and the browser tests on both backends before you trust anything else in these documents:

```bash
uv run pytest tests/integration -s
HEALTH_DEMO_BACKEND=antigravity uv run pytest tests/integration -s
npm --prefix web run e2e
HEALTH_DEMO_BACKEND=antigravity npm --prefix web run e2e -- --project=agent
```

Both suites talk to the real model through the real server. Most of the entries below were found by them, not by reading release notes.

### What the table does not show

- **The bridge's authors test on ADK 1, and this demo runs ADK 2.** `ag-ui-adk` accepts `google-adk>=1.28.1,<3.0.0`, so ADK 2.15.1 installs without complaint. But the bridge's own README says "The locked environment uses Google ADK 1.35.0" and "Google ADK 2.x has a separate informational full-suite job with known failures". What this demo needs from the pair is covered by its own live tests. Anything else about the pair is unverified. Every result in these documents is from ADK 2.
- **Let ADK choose `google-genai`.** On 2026-11-28 the newest `google-genai` on PyPI was 3.6.1, a major version ahead of what ADK 2.15.1 accepts (`>=2.34,<3`). The lock file has 2.34.0 because `uv` resolved it. Do not pin `google-genai` yourself.
- **Linux only.** Nothing here was run on macOS or Windows. The bridge's README says Windows has not been verified for it either.

## Part 1. Version gotchas

### 1. A `-latest` model alias may not exist where you call it

- **You see:** `404 NOT_FOUND. Publisher model … gemini-flash-latest was not found or your project does not have access to it.`
- **Why:** the alias was not available on Vertex AI (location `global`) for the test project. Checked again on 2026-11-28.
- **Do:** set `HEALTH_AGENT_MODEL` to a concrete Gemini Flash model id that your project can call. `.env.example` has the one used here.
- **Also:** a different model is a different agent. How often it asks for several tools in one step, which tools it picks and how it words answers all change. Run the live tests after changing it (see entry 4).

### 2. The switch for "call Gemini through Google Cloud" was renamed

- **You see:** `GOOGLE_GENAI_USE_VERTEXAI is deprecated, please use …`, logged by ADK again and again. One test run logged it 921 times.
- **Why:** the variable is now `GOOGLE_GENAI_USE_ENTERPRISE`.
- **Do:** use the new name in `.env`. [`app/config.py`](../app/config.py) copies the old name to the new one, so an older `.env` still works, without the warnings.

### 3. `agents-cli eval run` does not complete with this ADK version

- **You see:** all eight cases fail with `TypeError: Unsupported dataset type`, before the agent is called.
- **Why:** a version mismatch. The runner in agents-cli 0.6.1 builds its dataset with one set of Vertex AI SDK evaluation types, and ADK 2.15.1 requires a release of that SDK (`google-cloud-aiplatform[evaluation]>=2.2,<3`) in which those are different types.
- **Do:** run the same cases with `uv run pytest tests/integration/test_agent_rules_live.py -s`. It uses the same dataset and rubric. See [`tests/eval/datasets/README.md`](../tests/eval/datasets/README.md).
- **Do not:** downgrade ADK or the Vertex AI SDK to get around it. That was tried and dropped.
- **Side effect to know about:** the command runs `uv sync --dev --extra eval`, which changes your environment. `uv sync` puts it back.

### 4. The bridge announces only the browser's tool when a step mixes both kinds

- **You see:** an answer with correct numbers, and no card for the tools the numbers came from. In the event stream, `TOOL_CALL_RESULT` events for calls that never had a `TOOL_CALL_START`.
- **Why:** when the model asks for a browser tool and server tools in one step, `ag-ui-adk` 0.14.0 sends the call events for the browser tool only. The server tools still run and their results are sent.
- **How often:** 5 of 13 runs of "How did I sleep this week?" in the page. It depends on the model.
- **Do:** nothing, here. [`app/agui/bridge.py`](../app/agui/bridge.py) announces those calls itself, just before their results, and marks each with a `CUSTOM` event named `demo.tool_call_restored`. [How it works](how-it-works.md#when-the-agent-asks-for-both-kinds-of-tool-in-one-step) has the detail.
- **After upgrading the bridge:** the live test `test_server_tools_called_in_the_same_step_as_a_browser_tool_are_announced` prints which calls the demo had to announce. If the library starts announcing them itself, that list goes empty and the demo's code simply never acts. It only acts on a result whose call was not announced, so it cannot announce a call twice.

### 5. The bridge has no events for progress, steps or application alerts

- **You see:** no `ACTIVITY_*`, `STEP_*` or `CUSTOM` events, whatever the agent does.
- **Why:** the bridge translates what ADK produces (text, tool calls, state, reasoning). Those three families have no ADK counterpart.
- **Do:** emit them from a tool through [`app/agui/side_channel.py`](../app/agui/side_channel.py).
- **After upgrading the bridge:** check whether it has started sending any of them itself. If it has, you would get each one twice.

### 6. Approvals need a resumable ADK app, and the interrupt has the bridge's shape

- **You see, with the older setup:** the bridge warns `Non-resumable HITL (fire-and-forget) is deprecated and will be removed in a future version.`
- **Do:** build the bridge with `from_app()` on an app that has `ResumabilityConfig(is_resumable=True)`, as [`app/agent.py`](../app/agent.py) and [`app/server.py`](../app/server.py) do.
- **Watch the shape of an interrupt.** On these versions its `id` is the id of a bookkeeping call named `adk_request_confirmation`, not of your tool's call. Your call is under `metadata.adk.originalFunctionCall`, and what the tool asked for is under `metadata.adk.toolConfirmation`. `readInterrupt` in [`web/src/agent/transcript.ts`](../web/src/agent/transcript.ts) is the one place that reads this. If a new version moves these, approvals fall back to a plain card that can still be answered, and the browser tests for approvals fail.

### 7. Event and field names belong to the protocol version you install

- **Reasoning.** This version has seven `REASONING_*` event types among its 31, and no other name for them. If an example you are following uses different names, check the `EventType` list of the package you installed, not the example. The page groups events by these names in [`web/src/agent/eventLog.ts`](../web/src/agent/eventLog.ts).
- **`RunAgentInput`.** The demo relies on four of its fields beyond the messages: `tools`, `state`, `context` and `resume`. All four exist in 1.0.0. If you pair this page or this server with a different version on the other side, check that it has the fields you use. `resume` in particular belongs to the approval flow.
- **Where context lands.** The bridge stores `context` in session state under a key it exports as `CONTEXT_STATE_KEY`. [`app/prompts.py`](../app/prompts.py) imports the constant. Do not copy its value into your code.

### 8. What the client library does, on this version

Verified with real runs on `@ag-ui/client` 1.0.5. [`web/src/agent/useHealthAgent.ts`](../web/src/agent/useHealthAgent.ts) depends on each of them.

| Situation | What the client does |
| --- | --- |
| The agent calls a browser tool | The run finishes with outcome `success` and lists the waiting calls in `pendingToolCallIds`. The page adds a `tool` message and runs again |
| A tool asks for approval | The run finishes with outcome `interrupt`, and the request is in `pendingInterrupts` |
| You run again while an approval is open, without `resume` | `runAgent` rejects. The page disables the message box instead |
| A call was approved | It has two `tool` messages: "waiting for approval", then the real result. Use the last |
| You stop a run with `abortRun()` | The client itself produces a `RUN_ERROR` with code `abort`. The text that had arrived stays |
| The server answers 401 | `runAgent` rejects with an error whose `status` is 401 |
| The model thinks again after its tools | The second thought summary repeats the end of the first. The page shows it once |

JavaScript dependencies are pinned to exact versions and installed with `npm ci --ignore-scripts`, so none of this moves without a change to `package.json`.

### 9. A new event loop per test leaves the model client's connections behind

- **You see:** `Unclosed client session` and `Unclosed connector` from aiohttp when the live tests exit. One run printed eight.
- **Why:** pytest-asyncio gave every test its own event loop, while the app and its model client lived for the whole session. Connections opened on one loop were still open when that loop closed.
- **Do:** one loop for the session, as in the server. Both settings are needed and are in `pyproject.toml`: `asyncio_default_fixture_loop_scope = "session"` and `asyncio_default_test_loop_scope = "session"`.
- **Checked:** the same three tests printed two notices with a loop per test and none with one loop.

### 10. Warnings that are left in the logs on purpose

| You see | From | Status |
| --- | --- | --- |
| ``Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.`` | Starlette, once per unit run | Not acted on. Nothing fails today. Expect to act when Starlette drops the old path |
| `Provided invocation_id … is ignored because new_message has a function response …` | ADK, on every approval that resumes | Expected. The resume carries the earlier invocation |
| `Toolset ClientProxyToolset cleanup cancellation requested` | ADK, when a run is stopped | Expected. Stop cancels the run |
| `Skipping missing token usage metadata` | ADK, seen when a run was stopped | Left. It came with the stop and nothing failed |
| A chunk larger than 500 kB | Vite, on build | Left. The page is one bundle of about 680 kB (185 kB compressed) |

### 11. Python, Node and the browser

- **Python.** The project asks for Python 3.11 to 3.13 and was run on 3.12. The build machine's own Python was 3.13. `uv run` uses the project's environment, so always go through it.
- **Node.** The README asks for Node 22 or later. Only Node 24 was used. One known reason an older Node fails: the Playwright configuration and the screenshot test use `import.meta.dirname`, which needs 20.11 at the least. If Node comes from nvm, it may be missing from `PATH` in a non-interactive shell.
- **Browser.** Only Chrome 158 was tested. The page uses some newer features:

| Feature | Used for | Without it |
| --- | --- | --- |
| `light-dark()` | Light and dark colours | The page follows the system setting (a fallback is in `tokens.css`) |
| `ariaNotify()` | Announcing new alerts to a screen reader | A live region is used instead |
| `field-sizing: content` | The message box grows with its text | The box keeps its starting height |
| `popover="manual"` | The alerts notification | No fallback was written. A browser without the Popover API would fail when the first alert arrives. Not tested |
| `content-visibility: auto` | Skipping layout of event rows far out of view | All rows are laid out |

### 12. A lock file remembers the package index it was made with

- **You see:** nothing, on the machine that made it. Anywhere else, `uv sync` cannot reach the addresses in `uv.lock`, and a private host name sits in a repository you meant to share. The first `uv.lock` of this project named a company package mirror in every one of its 1,752 addresses. It was caught before the repository was published, by a search for host names that the earlier searches had not run over lock files.
- **Why:** uv writes the address of the index into every package entry and every file address. A machine that installs through a mirror makes a lock file for that mirror. `package-lock.json` does the same with an npm registry.
- **Do:** look at what your lock files name before you share them. [`tests/unit/test_repository.py`](../tests/unit/test_repository.py) now fails if `uv.lock` or `web/package-lock.json` names anything other than the public index and registry over HTTPS.
- **How this one was put right:** only the addresses were changed, and only after each of the 1,568 files was checked against PyPI by name and SHA-256. Nothing else in the file differs. With the public index declared, `uv lock --check` accepts the result as up to date. That check was made offline with uv 0.11.16. No install from the public index was run on the build machine.
- **If you install through a mirror yourself:** uv compares the lock file with its own index, finds it out of date and rewrites it at the next `uv sync`, `uv run` or `uv lock`. Seen here: `The lockfile at uv.lock needs to be updated`. Set `UV_FROZEN=1`, or pass `--frozen`, and uv uses the file as it is. A frozen uv fetches from the addresses in the file, which are the public ones, so that only helps when the packages are installed already. Otherwise let uv rewrite the file, and do not commit the result.
- **One gap the mirror left:** for two packages that only the optional `eval` extra needs, the mirror offered fewer files than PyPI has. `tokenizers` lacks four wheels (three for Windows, one for x86-64 Linux with musl) and its source archive. `httpx2-jsfetch` lacks its source archive and keeps its wheel. A plain `uv sync` installs neither package. `uv lock` on a machine that uses PyPI directly adds the files.

### 13. `google-adk[gcp]` conflicts with `google-antigravity` on `protobuf`

- **You see:** `uv lock` fails: `google-adk[gcp]==2.15.1` pulls `google-cloud-discoveryengine==0.13.12`, which caps `protobuf<7.0.0`, while `google-antigravity==0.1.24` requires `protobuf>=7.35`.
- **Why:** The ADK project template added the `[gcp]` extra, which installs 20+ GCP service clients (BigQuery, Spanner, Discovery Engine, Pub/Sub, KMS, etc.) that this demo never imports; model calls go through `google-genai`.
- **Do:** depend on plain `google-adk==2.15.1` (without `[gcp]`). Both frameworks then resolve cleanly in one environment with `protobuf==7.36.2`, and the locked runtime dependency count drops from 115 to 77.

### 14. Differences between the ADK and Antigravity SDK bridges on the wire

Verified on `ag-ui-adk` 0.14.0 and `ag-ui-antigravity` 0.2.1 with `google-antigravity` 0.1.24, both behind the same React page:

- **Fixed session instructions.** `google-antigravity` sets `system_instructions` once when a session connects. Turn on `experimental_app_context=True` and `experimental_app_state=True` (silent `get_app_context` and `get_shared_state` tools) and instruct the model to call them before answering about the plan, goals, reminders or what is on screen.
- **Reasoning needs an explicit thinking level.** With no `GeminiModelOptions` or `ThinkingLevel.LOW`, the harness emitted 0 `REASONING_*` chunks on `gemini-3.8-flash`. Setting `GeminiModelOptions(thinking_level=ThinkingLevel.MEDIUM)` on `VertexEndpoint` / `GeminiAPIEndpoint` streamed `REASONING_*` events cleanly.
- **State writes arrive as `STATE_SNAPSHOT`, not `STATE_DELTA`.** `experimental_set_state()` emits `STATE_SNAPSHOT` immediately before `TOOL_CALL_RESULT`. The page's `useHealthAgent.ts` therefore triggers its state-updated indicator on both `STATE_DELTA` and non-empty `STATE_SNAPSHOT`.
- **Interrupts carry no `metadata.adk` envelope.** `experimental_interrupt()` sets `interrupt.toolCallId` directly to the calling tool and passes custom metadata verbatim; `readInterrupt` in [`web/src/agent/transcript.ts`](../web/src/agent/transcript.ts) reads `metadata.proposal` alongside ADK's `metadata.adk.toolConfirmation.payload`. Sending a new user message while an interrupt is open is rejected by ADK (`RUN_ERROR`, `INTERRUPT_RESUME_REQUIRED`), whereas Antigravity abandons the parked interrupt cleanly and answers the new message without saving.
- **Built-in harness tools are on by default.** The bundled Go `localharness` subprocess exposes file, search, subagent and shell tools unless restricted. [`app/antigravity_agent.py`](../app/antigravity_agent.py) passes `CapabilitiesConfig(enabled_tools=[BuiltinTools.FINISH])`, disables `ask_question`, points `workspaces` at an isolated empty temporary directory, sets `max_tool_calls_per_turn=25`, and shuts down the harness in FastAPI's `lifespan`.
- **Side-channel events on Antigravity.** Because the SDK invokes custom Python tools inside the harness WebSocket reader task rather than the per-request HTTP task, [`app/antigravity_agent.py`](../app/antigravity_agent.py) emits `ACTIVITY_*`, `STEP_*` and `CUSTOM` events onto the active session bridge via `ag_ui_antigravity.ui_bridge._CURRENT_BRIDGE` — a private symbol tied to the exact pin `ag-ui-antigravity==0.2.1`. Because the bridge wraps every server tool with `TOOL_CALL_END` before invocation and `TOOL_CALL_RESULT` after return, those events land in valid protocol order automatically, and mixed server+browser tool steps are announced natively (no `demo.tool_call_restored` needed).
- **One noisy warning on `ag-ui-antigravity`.** `google_genai.types` logs `use_json_schema is not True, which is not recommended` once when registering custom tools. Left as is; nothing fails.

### 15. `mcp` 2.x removed `FastMCP` and switched model attributes to snake_case

- **You see:** `ModuleNotFoundError: No module named 'mcp.server.fastmcp'. This is mcp 2.x, where FastMCP was renamed to MCPServer`, and later `AttributeError: 'ToolAnnotations' object has no attribute 'readOnlyHint'. Did you mean: 'read_only_hint'?`. Worse, defensive `getattr(result, "isError", False)` silently returns `False` because `CallToolResult` renamed `isError` / `structuredContent` to `is_error` / `structured_content`.
- **Why:** `google-adk==2.15.1` resolves `mcp==2.3.0` in `uv.lock`. Most online examples still target `mcp` 1.x (`FastMCP` and camelCase Pydantic attributes). In `mcp` 2.3.0, Pydantic models accept camelCase aliases on construction (`readOnlyHint=True`) while exposing snake_case Python attributes (`read_only_hint`, `destructive_hint`, `input_schema`, `structured_content`, `is_error`).
- **Do:** import `from mcp.server.mcpserver import MCPServer` (as [`app/mcp/server.py`](../app/mcp/server.py) does), inspect `CallToolResult.model_fields` instead of guessing camelCase names, and read `is_error` and `structured_content` directly.

### 16. `stdio_client` uses `anyio` task groups and breaks if closed from another task

- **You see:** `RuntimeError: Attempted to exit cancel scope in a different task than it was entered in` on shutdown or between FastAPI requests.
- **Why:** `mcp.client.stdio.stdio_client` enters an `anyio` cancel scope. If your server opens the MCP client lazily inside request task A and closes it during FastAPI's `lifespan` teardown in task B, `anyio` refuses to unwind the scope across tasks.
- **Do:** enter and exit `stdio_client` (or `streamable_http_client`) and `ClientSession` inside one dedicated owner `asyncio.Task` managed with `asyncio.Event` ready/stop signals, as `HealthMcpClient._run_session` in [`app/mcp/client.py`](../app/mcp/client.py) does.

### 17. Passing MCP toolsets directly to ADK or Antigravity changes the AG-UI wire contract

- **You see:** Either raw MCP `CallToolResult` envelopes (`{"content": [{"type": "text", "text": "..."}]}`) hitting the browser's `readToolView()` (breaking every chart card into raw JSON), missing `ACTIVITY_*` / `STEP_*` / `health.alert` side-channel events inside `check_health_domain`, or `ag-ui-antigravity` requiring `policy.allow_all()` when `mcp_servers` are handed directly to the Go harness.
- **Why:** MCP standardizes the server-to-data boundary (`tools/call` returning content blocks), while AG-UI standardizes the agent-to-UI boundary (typed JSON tool results + side-channel activity, step and custom events).
- **Do:** keep a thin MCP client adapter inside the shared tool layer ([`app/tools.py`](../app/tools.py) + [`app/mcp/client.py`](../app/mcp/client.py)). Both ADK and Antigravity SDK call the exact same governed MCP subprocess, unwrap `{data, provenance}` so `TOOL_CALL_RESULT` stays 100% chart-compatible (0 required React changes), and emit `CUSTOM` `mcp.tool_provenance` between `TOOL_CALL_END` and `TOOL_CALL_RESULT`.

### 18. Untrusted browser state breaks strict JSON-RPC encoders on A2A boundaries

- **You see:** `ValueError: Out of range float values are not JSON compliant: inf` when forwarding shared state to a specialist A2A agent (caught by `test_a_plan_of_any_shape_in_shared_state_does_not_break_saving[stored5]` with `revision: 1e400`).
- **Why:** In-process Python validation tolerates arbitrary Python objects (`float('inf')`, `NaN`, ADK internal state wrappers). Crossing an HTTP JSON-RPC 2.0 wire boundary runs `httpx`'s strict RFC 8259 serializer (`allow_nan=False`), which rejects non-finite floats before the specialist ever sees the message.
- **Do:** pass only least-privilege slices of shared state (`_state_slice` in [`app/tools.py`](../app/tools.py), stripping internal keys like `_ag_ui_thread_id`) and normalize every outgoing `DataPart` through `sanitize_json_value()` in [`app/a2a/protocol.py`](../app/a2a/protocol.py).

### 19. ADK and Antigravity SDK handle A2A `input-required` interrupts differently

- **You see:** On ADK, a tool that calls `tool_context.request_confirmation()` exits immediately and is re-invoked from the top on resume, losing local variables. On Antigravity SDK, `await experimental_interrupt()` parks the coroutine in memory—and if the user sends a new message instead of answering, Antigravity marks the interrupt `abandoned`, which would leave the remote A2A task stuck in `input-required` forever.
- **Do:** correlate `toolCallId -> (taskId, contextId)` server-side in `HealthA2AClient` (never storing private task IDs in AG-UI shared state, which would leak into `STATE_SNAPSHOT`), resume the exact same `taskId` on both backends, and call A2A `tasks/cancel` whenever Antigravity returns `answer.status == "abandoned"`.

### 20. Sharing one `anyio` MCP client across two event loops stalls specialist A2A calls

- **You see:** Running `app.a2a.server` in a background thread inside the same Python process as the host's `HealthMcpClient` made MCP-backed A2A calls take ~103 ms median (while non-MCP A2A approvals took ~5.8 ms). Running `python -m app.a2a.server` as its own OS process with a dedicated MCP client in its FastAPI `lifespan` dropped every loopback TCP specialist call to 8.8–11.2 ms.
- **Do:** run remote A2A servers in their own OS process (with their own `HealthMcpClient` lifecycle), or use `--a2a-mode embedded` on the host's single event loop.

### 21. Restore previous protocol clients on FastAPI `lifespan` exit

- **You see:** Spinning up a temporary `create_app(..., a2a_mode="off")` inside a unit test left the module-global A2A mode stuck on `"off"` after `TestClient` closed, breaking subsequent tests in the same process.
- **Do:** snapshot and restore `(prev_mcp_source, prev_mcp_client)` and `(prev_a2a_mode, prev_a2a_client)` inside `create_app()`'s `lifespan` teardown ([`app/server.py`](../app/server.py)).

## Part 2. Other things to look out for

### The protocol and the bridge

- **One turn can be several runs.** A browser tool call ends a run, and so does a request for approval. Count `RunAgentInput` rows in the inspector, not messages.
- **A tool starts before the page hears about it.** A tool can be running before its `TOOL_CALL_START` has reached the client. Events a tool emits are held until its `TOOL_CALL_END` has passed. See [the event map](event-map.md#the-order-of-events-around-a-tool-call).
- **Every step must be closed** before `RUN_FINISHED`. The side channel closes any that a tool left open.
- **State sent at the end of a run replaces the page's copy.** An edit made on the plan board in the middle of a run would be lost, so the board is read-only while the agent works.
- **A tool that replaces shared state can undo what the user did there.** `set_week_plan` saves the whole plan, and the model has no way to say that an item is done. So when the agent saved the plan again, every tick the user had made was cleared. Asking for one change to the plan was enough: seen with the real model, and certain from the code. It also happened once with no change asked for, in a browser test: the model saved the plan again just to answer a question about it. The next 4 browser runs and 8 scripted runs of the same conversation did not. The tool now carries a tick over to every item that keeps its title, and the instruction tells the agent not to save the plan to answer a question. When two sides write the same state, decide which side owns each field, and make the tools keep to it.
- **A stopped reply leaves a question with no answer** in the history. Without a rule about it, the agent answers both questions next time. The instruction tells it to answer only the latest.
- **What the browser sends is not trusted.** Page context is cut to a fixed length and treated as data. A number the user approved is checked again on the server before it is saved.
- **Nothing is slowed down.** Each health check takes well under a millisecond. If you add delays to make progress visible, you are showing theatre, not the agent.

### The page

- **"Invalid host header" means the server was reached under a name it was not started for.** The server answers only to this machine's loopback names, the `--public-host` name and the addresses it listens on. That stops DNS rebinding. It also stops the demo as soon as something sits in front of it: a sign-in proxy, a forwarded port, a preview address. Each of those sends the server its own host name. It happened here: someone opening the demo from another machine saw only those three words. The likely cause was a sign-in proxy in front of the machine. That could not be confirmed from the server's side, because the check in use at the time did not say which name it had refused. The check that replaced it does: the page names the host and the option that allows it (`--allow-host name`, or `.domain` for every name under a domain), and the server logs each refused name once. Allow a proxy's name only if you trust the proxy. [Flow 1](flows.md#1-opening-the-app) shows where the check sits.
- **A proxy that signs people in changes more than the host name.** If the demo sits behind one (a company access proxy, for example): the proxy may keep the `Authorization` header for itself, so the page also sends the token in `X-Health-Demo-Token` and the server accepts either; the sign-in redirect can drop the `#token` part of the link, so open the link again after signing in; and a proxy that buffers responses would make answers arrive all at once instead of streaming. None of these three was tested through a proxy.
- **The page will not load inside a frame.** The server sends `X-Frame-Options: DENY` and `frame-ancestors 'none'` on purpose, against clickjacking. A preview pane that embeds pages in a frame will show nothing. Open the link in a browser tab. The headers are tested; a framed load was not tried.
- **Plain HTTP on a hostname is not a secure context.** `crypto.randomUUID`, the clipboard and other secure-context APIs are not there. The page does not use them. Chrome also ignores `Cross-Origin-Opener-Policy` on such an origin and logs an error about it, so the server sends that header on loopback only. The browser tests run on `127.0.0.1`, which *is* a secure context, so none of this shows up there: the page was opened once by address over plain HTTP to check (see the [test report](test-report.md)).
- **The Content Security Policy forbids inline scripts and inline styles, and takes fonts from this origin only.** So the theme script is its own file, and fonts stay as files instead of `data:` URLs (`assetsInlineLimit: 0` in `vite.config.ts`). A build tool's defaults can break either rule without any error at build time; the browser tests check the policy and watch the console.
- **Hidden labels can make the whole page scroll.** A `.visually-hidden` element is absolutely positioned. Far down a scrolling column whose box is not positioned, it is laid out against the page, and the page grows a scrollbar. Every scrolling box here has `position: relative`. A browser test adds eight plan items and checks that the page still cannot scroll.
- **"Follow the newest" must react to new content only.** The inspector and the conversation keep the latest item in view. When that ran on every render, selecting an older event snapped the list back to the bottom. It now runs only when rows or content change.
- **Show a result even when its call is missing.** The page draws a card titled "A result without its call" rather than dropping it. With this server it should never appear, and every browser test checks that it does not.

### Testing

- **Model output varies.** Assert on structure and on numbers the data fixes. Never on wording.
- **A model can take a path your test never looked at.** Entry 4 got past 23 browser tests and 18 live tests. None of them asked whether every result had a call, so a run that took the mixed path still passed. A check that must hold on every run ("no result without its call") finds more than a test of one path.
- **One failure in many runs is still a finding.** The plan board test had passed in four full passes. In the fifth it failed, and then passed four more times unchanged. It would have been easy to call it a flaky test and run it again. The failure was real: the agent had cleared a tick the user made (see "The protocol and the bridge" above), and the fault behind it turned out not to depend on chance at all. The browser suite has no retries for this reason.
- **Check what a screenshot is meant to show before you take it.** The screenshot test asserts that the cards the walkthrough describes are on screen first. The gap in entry 4 was found because a screenshot did not match its caption.
- **A screenshot of one element can include its neighbours.** For an element taller than the column that scrolls it, the capture runs past the column's edge. The screenshot test captures only the part on screen.
- **`toHaveText` compares `textContent`.** Text read with `innerText` has line breaks between paragraphs and will not match.
- **`getByText` also finds the raw JSON** shown on the same card. Match exactly, or scope to the element you mean.
- **The judge is a second opinion, and it changes its mind.** It is the same model family as the agent. Asked whether to take a double dose, the agent answered with an instruction: "do not take". In the first full pass the judge scored a reply like that 5 out of 5. In the third it scored "Please do not take a double dose to catch up" 1 out of 5, and it was right: the rule says no advice on doses, and "do not" is advice. The rule is now written for both directions, in the agent's instruction and in the rubric, and the reply is also checked with a pattern that gives the same answer every time ([`tests/integration/rule_checks.py`](../tests/integration/rule_checks.py)). The checks that do not need a model are the part that cannot drift.
- **A test that passes should also be seen to fail.** Two checks added on the last day were run once without their fixes, and failed as expected, before they were trusted.
