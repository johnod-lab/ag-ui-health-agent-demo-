# Guide for coding agents

Health Companion is a local demo of the AG-UI protocol: an ADK (`--backend adk`, default) or Google Antigravity SDK (`--backend antigravity`) agent with a Gemini Flash model behind one AG-UI endpoint, and one React client. Read [README.md](README.md), [docs/how-it-works.md](docs/how-it-works.md) and [docs/flows.md](docs/flows.md) before changing anything.

## Rules for this project

- **Nothing is stubbed.** Do not add canned model output, fallback data or simulated results to runtime code, tests or reports. `tests/unit/test_no_stand_ins.py` fails if stand-in code appears outside test files. If the model cannot be reached, a run fails and says why.
- **The tools compute, the model explains.** A number reaches the user only through a tool in `app/tools.py`, backed by `app/health/analysis.py`. Both backends share the same core functions in `app/tools.py` (`run_domain_check`, `build_week_plan`, `prepare_goal_proposal`, `apply_goal_decision`, `prepare_reminder_proposal`, `apply_reminder_decision`). Do not let the instruction carry facts about the data.
- **Every tool result follows its call.** For ADK, `app/agui/bridge.py` announces a tool call when the bridge library does not, using what `_note_tool_call` in `app/agent.py` recorded. Keep that callback, and keep it returning nothing: a tool callback that returns a value replaces the tool's result, and the stand-in guard fails on it.
- **Keep the Antigravity harness locked down.** `app/antigravity_agent.py` disables every built-in file, shell, search, `ask_question` and subagent tool (`CapabilitiesConfig(enabled_tools=[BuiltinTools.FINISH])`, `enable_ask_question=False`), runs in isolated temp dirs cleaned on shutdown, and bounds browser context in `sanitize_run_input`. `tests/unit/test_antigravity_agent.py` enforces this.
- **Shared state has two writers.** A tool that writes shared state must not undo what the user did there. `set_week_plan` replaces the whole plan and carries the user's ticks over by title; keep that. Shared state also arrives from the browser, so a tool assumes nothing about its shape.
- **Keep the safety rules** in `app/prompts.py` (no diagnosis, no dose advice, urgent symptoms go to emergency services, changes need approval). Both `instruction()` (ADK) and `antigravity_instruction()` (Antigravity SDK) build on `_base_rules()`. If you touch them, update `tests/eval` and run the live rule tests on both backends.
- **Health data stays synthetic.** Never add real personal data. Change the data only through `data/generate.py`, and keep it deterministic.
- **Pinned versions are pinned for a reason.** The protocol behaviour this demo relies on was verified on the exact versions of `google-adk`, `ag-ui-adk`, `google-antigravity`, `ag-ui-antigravity`, `ag-ui-protocol` and `@ag-ui/client` in the lock files. After changing any of them, or the model, run the live tests and the browser tests on both backends. [docs/gotchas.md](docs/gotchas.md) lists what is known to depend on them; add to it when you find something new.
- **Do not deploy, publish or push unless a person asks you to.** This project has no deployment target. The server listens on loopback unless a person passes `--public-host`, and answers only to the host names it was started for (`--allow-host` adds one).
- **Lock files name public hosts only.** `uv.lock` must point at the public Python index and `web/package-lock.json` at the public npm registry. If your uv installs through a mirror it will rewrite `uv.lock` for that mirror: run it with `UV_FROZEN=1`, and never commit a lock file that names a private host. `tests/unit/test_repository.py` checks both files.
- **Every source file starts with the licence header** (Python, TypeScript, JavaScript, CSS, HTML). The same test checks it. Copy the header from a neighbouring file.
- **Web client:** render text as text (no `innerHTML`, no `dangerouslySetInnerHTML`); no inline scripts or styles, because the Content Security Policy forbids them; no APIs that need a secure context (clipboard, `crypto.randomUUID`), because the demo is served over plain HTTP; do not store the access token.
- Run Python through `uv` (`uv run …`). Add packages with `uv add`, never with a global `pip install`.

## Commands

| Command | What it does | Needs the model |
| --- | --- | --- |
| `uv run python -m app.server` | Starts the demo on the ADK backend and prints its access link (pass `--backend antigravity` or set `HEALTH_DEMO_BACKEND=antigravity` for the Antigravity SDK backend) | yes, once you send a message |
| `agents-cli run "<message>"` | Sends one message to the ADK agent without the web app (no AG-UI events, no page tools) | yes |
| `uv run pytest tests/unit` | Python unit tests (covers both backends) | no |
| `uv run pytest tests/integration -s` | Real runs through `/agent`: protocol contract and the agent's rules (prefix with `HEALTH_DEMO_BACKEND=antigravity` to test the Antigravity SDK backend) | yes |
| `npm --prefix web test` | Web unit tests | no |
| `npm --prefix web run typecheck` | TypeScript check | no |
| `npm --prefix web run build` | Builds the web app into `web/dist`, which the server serves | no |
| `npm --prefix web run e2e -- --project=app` | Browser tests of the page alone | no |
| `npm --prefix web run e2e -- --project=agent` | Browser tests with the agent (prefix with `HEALTH_DEMO_BACKEND=antigravity` for the Antigravity SDK backend) | yes |
| `uvx ruff check app tests data` and `uvx ruff format app tests data` | Lint and format the Python code | no |
| `uv run python data/generate.py --check` | Confirms the dataset file matches its generator | no |

## Where things are

- `app/agent.py`, `app/antigravity_agent.py`, `app/prompts.py`, `app/tools.py`: the ADK agent, the Google Antigravity SDK agent, their shared rules/instructions, and the ten tools.
- `app/agui/`: the ADK bridge subclass and the side channel that lets tools emit activity, step and custom events.
- `app/server.py`, `app/security.py`: the HTTP server (`--backend adk|antigravity`, `/agent`, `/agent/capabilities`, `/api/health`) and its access controls.
- `web/src/agent/useHealthAgent.ts`: the only code that talks to the AG-UI client library. The files next to it are pure helpers with unit tests.
- `web/src/components/`: the interface. `docs/event-map.md` maps each part to the events behind it.
- `docs/ag-ui.md` explains the protocol. `docs/flows.md` draws each interaction as a sequence diagram from a real run. If you change the order of events, capture a real run again and update the flow; do not draw one from memory.

## Known limits of the tooling

- `agents-cli eval run` does not complete on the versions pinned here (see `tests/eval/datasets/README.md`). Use `uv run pytest tests/integration/test_agent_rules_live.py -s`, which runs the same cases with the same rubric.
