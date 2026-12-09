# AG-UI + A2A: Specialist Sub-Agent Handoffs & Cross-Protocol Approvals

Episode 3 connects three specialist **Agent2Agent (A2A)** sub-agents behind Health Companion's single AG-UI host orchestrator (working identically on both `--backend adk` and `--backend antigravity`), completing all three open agent protocols in one running app:

```mermaid
flowchart LR
  UI["Browser<br/>React + AG-UI client"] -- "RunAgentInput" --> Host["POST /agent<br/>ADK or Antigravity SDK<br/>Host Orchestrator"]
  Host -- "SSE: ACTIVITY_* (lane badges)<br/>CUSTOM(a2a.handoff + mcp.tool_provenance)<br/>RUN_FINISHED(outcome: interrupt)" --> UI
  Host -- "A2A JSON-RPC 2.0 + SSE<br/>message/stream · tasks/get · tasks/cancel" --> A2A["app.a2a.server<br/>3 Specialist A2A Agents"]
  A2A -- "MCP JSON-RPC 2.0<br/>(stdio / Streamable HTTP)" --> MCP["app.mcp.server<br/>Read-only FHIR R4 SQLite / BigQuery"]
```

## The three specialist A2A agents

Every specialist publishes an A2A Agent Card at `GET /a2a/<agent_id>/.well-known/agent-card.json` (plus `/.well-known/agent.json`) and serves JSON-RPC 2.0 (`message/stream`, `message/send`, `tasks/get`, `tasks/cancel`) at `POST /a2a/<agent_id>`:

| Agent ID | Display label | Skills advertised | Downstream boundary |
| --- | --- | --- | --- |
| `sleep-recovery-agent` | **Sleep & Recovery** | `check_sleep_domain`, `check_activity_domain`, `sleep_nights_review` | Governed MCP FHIR read tools (`Observation`, LOINC `93832-4`, `55423-8`) |
| `cardio-medication-agent` | **Cardio & Medication** | `check_heart_domain`, `check_blood_pressure_domain`, `medication_adherence_review` | Governed MCP FHIR read tools (`Observation`, `MedicationStatement`) |
| `care-plan-coach-agent` | **Care-Plan & Approval Coach** | `compose_week_plan`, `propose_goal_change`, `propose_reminder` | Pure shared validators (`app/health/care_plan.py`) + stateful A2A `input-required` `TaskStore` |

With a valid bearer token, `GET /api/a2a/agents` on the main server returns all discovered Agent Cards and the active transport (`a2a-asgi-sse` or `a2a-http-sse`).

## Bridging A2A `input-required` to AG-UI `interrupt`

Goal updates and reminders require explicit human confirmation before shared state changes:

1. **Phase 1 (propose -> pause):** The host orchestrator delegates `update_goal` / `add_reminder` to `care-plan-coach-agent` over A2A `message/stream` with a least-privilege state slice (`goals` or `reminders` only; internal ADK keys are stripped and untrusted browser values are sanitized to strict RFC 8259 JSON).
2. The specialist validates bounds, emits an `approval_proposal` artifact, parks the task in **`input-required`** inside its `TaskStore`, and closes the SSE stream (`final: true`).
3. The host emits AG-UI `CUSTOM` **`a2a.handoff`** (`phase: "input_required"`, `a2aState: "input-required"`, `taskId`, `contextId`) and triggers an AG-UI **`interrupt`** (`tool_context.request_confirmation` on ADK; `await experimental_interrupt` on Antigravity SDK).
4. **Phase 2 (resume or abandon):**
   - **Approve (with optional edit) or Decline:** The host resumes the **exact same `taskId` and `contextId`** on `care-plan-coach-agent` over A2A `message/stream`. The specialist re-validates browser-edited values and transitions the task to `completed` (saved), `canceled` (declined), or `failed` (tampered out-of-range edit). The host emits a second `a2a.handoff` (`phase: "resumed"`, same `taskId`) and applies the validated state patch to AG-UI shared state.
   - **Abandon (Antigravity SDK):** If the user sends a new message instead of answering a parked approval, the host calls A2A **`tasks/cancel`** on `care-plan-coach-agent` so no remote task leaks in `input-required`.

## Running each mode

```bash
# Default: embedded ASGI A2A specialist hub + governed stdio MCP FHIR SQLite
uv run --frozen python -m app.server

# Same multi-agent A2A + MCP topology behind the Google Antigravity SDK backend
uv run --frozen python -m app.server --backend antigravity

# Separate OS process A2A specialist server over real loopback TCP HTTP + SSE
uv run --frozen python -m app.a2a.server --port 8770
uv run --frozen python -m app.server --a2a-url http://127.0.0.1:8770

# Episode 2 baseline (MCP only, A2A delegation off) for A/B benchmarking
uv run --frozen python -m app.server --a2a-mode off
```
