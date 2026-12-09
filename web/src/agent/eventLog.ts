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
 * The model behind the protocol inspector: every AG-UI event the page receives,
 * and every run input it sends, as a row.
 *
 * Streaming deltas arrive as many small events. Consecutive deltas for the same
 * message or tool call are folded into one row with a count, so the list stays
 * readable; the row keeps the combined text.
 */

import { A2A_HANDOFF_EVENT, formatHandoffLine, readHandoff } from './handoffs';
import { formatProvenanceLine, MCP_PROVENANCE_EVENT, readProvenance } from './provenance';

export type Family = 'request' | 'lifecycle' | 'text' | 'tool' | 'state' | 'activity' | 'reasoning' | 'custom';

export const FAMILIES: Array<{ id: Family; label: string }> = [
  { id: 'request', label: 'Requests' },
  { id: 'lifecycle', label: 'Runs and steps' },
  { id: 'text', label: 'Text' },
  { id: 'tool', label: 'Tool calls' },
  { id: 'state', label: 'State' },
  { id: 'activity', label: 'Activity' },
  { id: 'reasoning', label: 'Reasoning' },
  { id: 'custom', label: 'Custom' },
];

export interface LogEntry {
  seq: number;
  /** Milliseconds since the run this entry belongs to was sent. */
  at: number;
  run: number;
  direction: 'out' | 'in';
  type: string;
  family: Family;
  summary: string;
  /** How many wire events this row stands for (more than 1 for folded deltas). */
  count: number;
  payload: unknown;
}

const MAX_ENTRIES = 1500;
const FOLDABLE: Record<string, 'messageId' | 'toolCallId'> = {
  TEXT_MESSAGE_CONTENT: 'messageId',
  REASONING_MESSAGE_CONTENT: 'messageId',
  TOOL_CALL_ARGS: 'toolCallId',
};

export function familyOf(type: string): Family {
  if (type.startsWith('RUN_') || type.startsWith('STEP_') || type.startsWith('SUBAGENT_')) return 'lifecycle';
  if (type.startsWith('TEXT_MESSAGE_')) return 'text';
  if (type.startsWith('TOOL_CALL_')) return 'tool';
  if (type.startsWith('STATE_') || type === 'MESSAGES_SNAPSHOT') return 'state';
  if (type.startsWith('ACTIVITY_')) return 'activity';
  if (type.startsWith('REASONING_')) return 'reasoning';
  return 'custom';
}

function clip(value: unknown, max = 96): string {
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  if (text === undefined) return '';
  const flat = text.replace(/\s+/g, ' ');
  return flat.length > max ? `${flat.slice(0, max - 1)}…` : flat;
}

function paths(ops: unknown): string {
  if (!Array.isArray(ops)) return '';
  return ops
    .map((op) => (typeof op === 'object' && op !== null ? `${(op as { op?: string }).op ?? '?'} ${(op as { path?: string }).path ?? ''}` : '?'))
    .join(', ');
}

/** One line describing an event, for the inspector's list. */
export function summarize(event: Record<string, unknown>): string {
  const type = String(event.type);
  switch (type) {
    case 'RUN_STARTED':
      return `run ${clip(event.runId, 18)}`;
    case 'RUN_FINISHED': {
      const outcome = event.outcome as { type?: string; interrupts?: unknown[] } | undefined;
      if (outcome?.type === 'interrupt') {
        return `outcome: interrupt (${outcome.interrupts?.length ?? 0} waiting for the user)`;
      }
      return `outcome: ${outcome?.type ?? 'success'}`;
    }
    case 'RUN_ERROR':
      return clip(`${event.code ? `${String(event.code)}: ` : ''}${String(event.message ?? '')}`, 140);
    case 'STEP_STARTED':
    case 'STEP_FINISHED':
      return String(event.stepName ?? '');
    case 'TEXT_MESSAGE_START':
      return `message ${clip(event.messageId, 12)}`;
    case 'TEXT_MESSAGE_CONTENT':
    case 'REASONING_MESSAGE_CONTENT':
      return clip(event.delta);
    case 'TOOL_CALL_START':
      return String(event.toolCallName ?? '');
    case 'TOOL_CALL_ARGS':
      return clip(event.delta);
    case 'TOOL_CALL_RESULT':
      return clip(event.content);
    case 'STATE_SNAPSHOT':
      return `keys: ${Object.keys((event.snapshot as object | null) ?? {})
        .filter((key) => !key.startsWith('_'))
        .join(', ') || '(none)'}`;
    case 'STATE_DELTA':
      return paths(event.delta);
    case 'MESSAGES_SNAPSHOT':
      return `${Array.isArray(event.messages) ? event.messages.length : 0} messages`;
    case 'ACTIVITY_SNAPSHOT':
      return `${String(event.activityType ?? '')}: ${clip(event.content, 70)}`;
    case 'ACTIVITY_DELTA':
      return `${String(event.activityType ?? '')}: ${paths(event.patch)}`;
    case 'CUSTOM': {
      if (event.name === MCP_PROVENANCE_EVENT) {
        const prov = readProvenance(event.value);
        if (prov) {
          return `${MCP_PROVENANCE_EVENT}: ${formatProvenanceLine(prov)}`;
        }
      }
      if (event.name === A2A_HANDOFF_EVENT) {
        const handoff = readHandoff(event.value);
        if (handoff) {
          return `${A2A_HANDOFF_EVENT}: ${formatHandoffLine(handoff)}`;
        }
      }
      return `${String(event.name ?? '')}: ${clip(event.value, 70)}`;
    }
    default:
      return '';
  }
}

/** One line describing a run input the page sent. */
export function summarizeRequest(input: Record<string, unknown>): string {
  const messages = Array.isArray(input.messages) ? input.messages.length : 0;
  const tools = Array.isArray(input.tools) ? input.tools.length : 0;
  const resume = Array.isArray(input.resume) ? input.resume.length : 0;
  const stateKeys = Object.keys((input.state as object | null) ?? {}).filter((key) => !key.startsWith('_'));
  const parts = [`${messages} message${messages === 1 ? '' : 's'}`, `${tools} frontend tool${tools === 1 ? '' : 's'}`];
  if (stateKeys.length > 0) parts.push(`state: ${stateKeys.join(', ')}`);
  if (resume > 0) parts.push(`resume: ${resume} answer${resume === 1 ? '' : 's'}`);
  return parts.join(' · ');
}

function trim(log: LogEntry[]): LogEntry[] {
  return log.length > MAX_ENTRIES ? log.slice(log.length - MAX_ENTRIES) : log;
}

/** Adds a received event to the log, folding it into the previous row when it continues the same stream. */
export function appendEvent(log: LogEntry[], event: Record<string, unknown>, meta: { seq: number; at: number; run: number }): LogEntry[] {
  const type = String(event.type);
  const idKey = FOLDABLE[type];
  const last = log[log.length - 1];
  if (idKey && last && last.direction === 'in' && last.type === type && last.run === meta.run) {
    const previous = last.payload as Record<string, unknown>;
    if (previous[idKey] === event[idKey]) {
      const delta = `${String(previous.delta ?? '')}${String(event.delta ?? '')}`;
      const merged: LogEntry = { ...last, count: last.count + 1, summary: clip(delta), payload: { ...previous, delta } };
      return [...log.slice(0, -1), merged];
    }
  }
  return trim([
    ...log,
    { seq: meta.seq, at: meta.at, run: meta.run, direction: 'in', type, family: familyOf(type), summary: summarize(event), count: 1, payload: event },
  ]);
}

/** Adds a run input the page sent to the log. */
export function appendRequest(log: LogEntry[], input: Record<string, unknown>, meta: { seq: number; run: number }): LogEntry[] {
  return trim([
    ...log,
    { seq: meta.seq, at: 0, run: meta.run, direction: 'out', type: 'RunAgentInput', family: 'request', summary: summarizeRequest(input), count: 1, payload: input },
  ]);
}

/** Totals per family, counting every wire event (folded rows count for all the events in them). */
export function countByFamily(log: LogEntry[]): Record<Family, number> {
  const totals: Record<Family, number> = { request: 0, lifecycle: 0, text: 0, tool: 0, state: 0, activity: 0, reasoning: 0, custom: 0 };
  for (const entry of log) {
    totals[entry.family] += entry.count;
  }
  return totals;
}
