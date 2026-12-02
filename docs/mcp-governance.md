# AG-UI + MCP: Governed Synthetic FHIR Data Tools

Episode 2 moves Health Companion's seven read tools and `/api/health` off local JSON file reads and behind a real **Model Context Protocol (MCP)** server (`app/mcp/server.py`, built on `mcp` 2.3.0 `MCPServer`).

```mermaid
flowchart LR
  UI["Browser<br/>React + AG-UI client"] -- "RunAgentInput" --> AG["POST /agent<br/>ADK or Antigravity SDK"]
  AG -- "SSE: TOOL_CALL_* + CUSTOM(mcp.tool_provenance)" --> UI
  AG -- "MCP JSON-RPC 2.0<br/>(stdio or Streamable HTTP)" --> MCP["app.mcp.server<br/>7 read-only tools + 1 resource"]
  MCP -- "Read-only SQL<br/>(parameterized + synthetic=1)" --> DB[("FHIR R4 SQLite (default)<br/>or BigQuery REST")]
```

## Governance boundaries enforced inside the MCP layer

None of these controls rely on prompt instructions:

1. **Read-only store connections.** `SqliteFhirStore` opens the database with `file:<path>?mode=ro` and `PRAGMA query_only = ON`. `BigQueryFhirStore` requests only `https://www.googleapis.com/auth/bigquery.readonly` and caps query spend with `maximumBytesBilled` (default 10 MB).
2. **Server-pinned subject scope.** `patient_id` (`synthetic-alex-001`) is fixed at server startup and is never exposed in any MCP tool schema, eliminating horizontal cross-patient queries.
3. **Synthetic-only gate.** Both `build_sqlite_from_json` and every `Patient` query enforce `synthetic = 1` / `synthetic = TRUE` and refuse to serve non-synthetic rows.
4. **Parameterized queries and allowlisted LOINC codes.** Zero raw SQL arguments and zero string-interpolated filter values; all 13 metrics map to explicit LOINC codes (`93832-4` Sleep duration, `40443-4` Resting HR, `8480-6` Systolic BP, `8462-4` Diastolic BP, etc.).
5. **Read-only MCP tool annotations.** All seven registered tools declare `ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)`. Write operations (`set_week_plan`, `update_goal`, `add_reminder`) remain in the AG-UI shared-state / human-approval boundary.

## Provenance on the AG-UI wire

Rather than altering the JSON schema of `TOOL_CALL_RESULT` (which would force every React chart reader to change), `app/tools.py` unwraps `{data, provenance}` returned by the MCP server, hands the exact `data` payload to `TOOL_CALL_RESULT`, and emits a typed AG-UI `CUSTOM` event named `mcp.tool_provenance` between `TOOL_CALL_END` and `TOOL_CALL_RESULT`:

```json
{
  "type": "CUSTOM",
  "name": "mcp.tool_provenance",
  "value": {
    "toolCallId": "call_...",
    "tool": "get_sleep_nights",
    "server": "health-fhir-mcp",
    "transport": "stdio",
    "store": "sqlite-fhir",
    "patientScope": "synthetic-alex-001",
    "readOnly": true,
    "syntheticOnly": true,
    "fhirResources": ["Patient", "Observation"],
    "loincCodes": ["93832-4"],
    "rowsRead": 98,
    "queriesExecuted": 3,
    "serverMs": 5.9,
    "latencyMs": 12.6
  }
}
```

## Running each mode

```bash
# Default: governed stdio MCP server over read-only synthetic FHIR SQLite
uv run --frozen python -m app.server

# Same MCP server behind the Google Antigravity SDK backend
uv run --frozen python -m app.server --backend antigravity

# Direct local JSON baseline (for side-by-side latency comparison)
uv run --frozen python -m app.server --data-source local

# Governed BigQuery REST backend (see docs/bigquery-fhir-schema.sql)
HEALTH_MCP_BQ_PROJECT=your-project HEALTH_MCP_BQ_DATASET=health_companion_synthetic_fhir \
  uv run --frozen python -m app.server --mcp-store bigquery

# External Streamable HTTP MCP server (e.g., standalone app.mcp.server or MCP Toolbox for Databases)
uv run --frozen python -m app.mcp.server --transport streamable-http --port 8765
uv run --frozen python -m app.server --mcp-url http://127.0.0.1:8765/mcp
```
