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

import { describe, expect, it } from 'vitest';

import { formatHandoffLine, readHandoff } from './handoffs';

describe('readHandoff', () => {
  it('reads a complete a2a.handoff payload and formats a one-line summary', () => {
    const parsed = readHandoff({
      toolCallId: 'call-goal-1',
      tool: 'update_goal',
      agentId: 'care-plan-coach-agent',
      agentName: 'Care-Plan & Approval Coach',
      skill: 'propose_goal_change',
      protocol: 'A2A/0.3.0',
      transport: 'a2a-asgi-sse',
      taskId: 'task-abc123',
      contextId: 'ctx-def456',
      a2aState: 'input-required',
      statusHistory: ['submitted', 'working', 'input-required'],
      phase: 'input_required',
      latencyMs: 3.6,
    });
    expect(parsed).toEqual({
      toolCallId: 'call-goal-1',
      tool: 'update_goal',
      agentId: 'care-plan-coach-agent',
      agentName: 'Care-Plan & Approval Coach',
      skill: 'propose_goal_change',
      protocol: 'A2A/0.3.0',
      transport: 'a2a-asgi-sse',
      taskId: 'task-abc123',
      contextId: 'ctx-def456',
      a2aState: 'input-required',
      statusHistory: ['submitted', 'working', 'input-required'],
      phase: 'input_required',
      latencyMs: 3.6,
    });
    expect(formatHandoffLine(parsed!)).toBe('Care-Plan & Approval Coach · propose_goal_change · input-required · 4 ms');
  });

  it('returns null when required correlation fields are missing', () => {
    expect(readHandoff(null)).toBeNull();
    expect(readHandoff({ agentId: 'sleep-recovery-agent' })).toBeNull();
    expect(readHandoff({ toolCallId: 'c1', agentId: 'sleep-recovery-agent' })).toBeNull();
  });
});
