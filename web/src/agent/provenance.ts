/**
 * Copyright 2026 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/**
 * Parses AG-UI custom `mcp.tool_provenance` events emitted when a server tool
 * reads through the governed FHIR MCP server.
 */
import { list, num, rec, str } from '../lib/read';

export const MCP_PROVENANCE_EVENT = 'mcp.tool_provenance';

export interface ToolProvenance {
  toolCallId: string;
  tool: string;
  server: string;
  transport: string;
  store: string;
  patientScope: string;
  readOnly: boolean;
  syntheticOnly: boolean;
  fhirResources: string[];
  loincCodes: string[];
  rowsRead: number;
  queriesExecuted: number;
  serverMs: number;
  latencyMs: number;
}

function stringsOf(value: unknown): string[] {
  return list(value)
    .map(str)
    .filter((item): item is string => item !== null && item.length > 0);
}

/** Reads one `mcp.tool_provenance` payload defensively; returns null if incomplete. */
export function readProvenance(value: unknown): ToolProvenance | null {
  const raw = rec(value);
  if (!raw) {
    return null;
  }
  const toolCallId = str(raw.toolCallId);
  const tool = str(raw.tool);
  const store = str(raw.store);
  if (!toolCallId || !tool || !store) {
    return null;
  }
  return {
    toolCallId,
    tool,
    server: str(raw.server) ?? 'mcp',
    transport: str(raw.transport) ?? 'stdio',
    store,
    patientScope: str(raw.patientScope) ?? '',
    readOnly: raw.readOnly !== false,
    syntheticOnly: raw.syntheticOnly !== false,
    fhirResources: stringsOf(raw.fhirResources),
    loincCodes: stringsOf(raw.loincCodes),
    rowsRead: num(raw.rowsRead) ?? 0,
    queriesExecuted: num(raw.queriesExecuted) ?? 0,
    serverMs: num(raw.serverMs) ?? 0,
    latencyMs: num(raw.latencyMs) ?? 0,
  };
}

/** One-line governance summary for the protocol inspector or tool card disclosure. */
export function formatProvenanceLine(item: ToolProvenance): string {
  const parts = [item.store, item.tool];
  if (item.rowsRead > 0) {
    parts.push(`${item.rowsRead} ${item.rowsRead === 1 ? 'row' : 'rows'}`);
  }
  parts.push(`${Math.round(item.latencyMs)} ms`);
  if (item.readOnly) {
    parts.push('read-only');
  }
  return parts.join(' · ');
}
