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
 * Parses AG-UI custom `a2a.handoff` events emitted when the host orchestrator
 * delegates work to a specialist A2A agent (Sleep & Recovery, Cardio &
 * Medication, or Care-Plan & Approval Coach).
 */
import { list, num, rec, str } from '../lib/read';

export const A2A_HANDOFF_EVENT = 'a2a.handoff';

export interface A2AHandoff {
  toolCallId: string;
  tool: string;
  agentId: string;
  agentName: string;
  skill: string;
  protocol: string;
  transport: string;
  taskId: string;
  contextId: string;
  a2aState: string;
  statusHistory: string[];
  phase: string;
  latencyMs: number;
}

function stringsOf(value: unknown): string[] {
  return list(value)
    .map(str)
    .filter((item): item is string => item !== null && item.length > 0);
}

/** Reads one `a2a.handoff` payload defensively; returns null if incomplete. */
export function readHandoff(value: unknown): A2AHandoff | null {
  const raw = rec(value);
  if (!raw) {
    return null;
  }
  const toolCallId = str(raw.toolCallId);
  const agentId = str(raw.agentId);
  const taskId = str(raw.taskId);
  if (!toolCallId || !agentId || !taskId) {
    return null;
  }
  return {
    toolCallId,
    tool: str(raw.tool) ?? '',
    agentId,
    agentName: str(raw.agentName) ?? agentId,
    skill: str(raw.skill) ?? '',
    protocol: str(raw.protocol) ?? 'A2A/0.3.0',
    transport: str(raw.transport) ?? 'a2a-asgi-sse',
    taskId,
    contextId: str(raw.contextId) ?? '',
    a2aState: str(raw.a2aState) ?? 'completed',
    statusHistory: stringsOf(raw.statusHistory),
    phase: str(raw.phase) ?? 'completed',
    latencyMs: num(raw.latencyMs) ?? 0,
  };
}

/** One-line summary for the protocol inspector list. */
export function formatHandoffLine(item: A2AHandoff): string {
  const parts = [item.agentName];
  if (item.skill) {
    parts.push(item.skill);
  }
  parts.push(item.a2aState);
  parts.push(`${Math.round(item.latencyMs)} ms`);
  return parts.join(' · ');
}
