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

import { appendEvent, appendRequest, countByFamily, familyOf, summarize, summarizeRequest, type LogEntry } from './eventLog';

function build(events: Array<Record<string, unknown>>, run = 1): LogEntry[] {
  return events.reduce<LogEntry[]>((log, event, i) => appendEvent(log, event, { seq: i + 1, at: i * 10, run }), []);
}

describe('familyOf', () => {
  it('sorts every AG-UI event type into a family', () => {
    expect(familyOf('RUN_STARTED')).toBe('lifecycle');
    expect(familyOf('STEP_FINISHED')).toBe('lifecycle');
    expect(familyOf('TEXT_MESSAGE_CONTENT')).toBe('text');
    expect(familyOf('TOOL_CALL_RESULT')).toBe('tool');
    expect(familyOf('STATE_DELTA')).toBe('state');
    expect(familyOf('MESSAGES_SNAPSHOT')).toBe('state');
    expect(familyOf('ACTIVITY_DELTA')).toBe('activity');
    expect(familyOf('REASONING_MESSAGE_CONTENT')).toBe('reasoning');
    expect(familyOf('CUSTOM')).toBe('custom');
    expect(familyOf('RAW')).toBe('custom');
  });
});

describe('summarize', () => {
  it('says how a run ended', () => {
    expect(summarize({ type: 'RUN_FINISHED' })).toBe('outcome: success');
    expect(summarize({ type: 'RUN_FINISHED', outcome: { type: 'interrupt', interrupts: [{ id: 'i1' }] } })).toBe('outcome: interrupt (1 waiting for the user)');
    expect(summarize({ type: 'RUN_ERROR', code: 'INTERRUPT_RESUME_REQUIRED', message: 'Answer the open interrupt first.' })).toBe(
      'INTERRUPT_RESUME_REQUIRED: Answer the open interrupt first.',
    );
  });

  it('shows patch operations and paths for state and activity deltas', () => {
    expect(summarize({ type: 'STATE_DELTA', delta: [{ op: 'add', path: '/plan', value: {} }, { op: 'add', path: '/goals', value: {} }] })).toBe('add /plan, add /goals');
    expect(summarize({ type: 'ACTIVITY_DELTA', activityType: 'health_scan', patch: [{ op: 'replace', path: '/checks/0/status', value: 'done' }] })).toBe(
      'health_scan: replace /checks/0/status',
    );
  });

  it('hides the bridge-internal keys in a state snapshot', () => {
    expect(summarize({ type: 'STATE_SNAPSHOT', snapshot: { _ag_ui_thread_id: 't', plan: {}, goals: {} } })).toBe('keys: plan, goals');
    expect(summarize({ type: 'STATE_SNAPSHOT', snapshot: { _ag_ui_thread_id: 't' } })).toBe('keys: (none)');
  });

  it('names tools, steps and custom events, and clips long text', () => {
    expect(summarize({ type: 'TOOL_CALL_START', toolCallName: 'check_health_domain' })).toBe('check_health_domain');
    expect(summarize({ type: 'STEP_STARTED', stepName: 'check:sleep' })).toBe('check:sleep');
    expect(summarize({ type: 'CUSTOM', name: 'health.alert', value: { id: 'sleep.short_stretch.2026-11-09' } })).toContain('health.alert: ');
    expect(
      summarize({
        type: 'CUSTOM',
        name: 'mcp.tool_provenance',
        value: { toolCallId: 'c1', tool: 'get_sleep_nights', store: 'sqlite-fhir', rowsRead: 98, latencyMs: 11.4, readOnly: true },
      }),
    ).toBe('mcp.tool_provenance: sqlite-fhir · get_sleep_nights · 98 rows · 11 ms · read-only');
    expect(
      summarize({
        type: 'CUSTOM',
        name: 'a2a.handoff',
        value: {
          toolCallId: 'c2',
          agentId: 'care-plan-coach-agent',
          agentName: 'Care-Plan & Approval Coach',
          skill: 'propose_goal_change',
          taskId: 'task-1',
          a2aState: 'input-required',
          latencyMs: 3.4,
        },
      }),
    ).toBe('a2a.handoff: Care-Plan & Approval Coach · propose_goal_change · input-required · 3 ms');
    expect(summarize({ type: 'TOOL_CALL_RESULT', content: 'x'.repeat(500) }).length).toBeLessThanOrEqual(96);
  });
});

describe('appendEvent', () => {
  it('folds a run of text deltas for one message into a single row', () => {
    const log = build([
      { type: 'TEXT_MESSAGE_START', messageId: 'm1' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'Over the last ' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: '7 nights you ' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'averaged 6.2 h.' },
      { type: 'TEXT_MESSAGE_END', messageId: 'm1' },
    ]);
    expect(log.map((e) => [e.type, e.count])).toEqual([
      ['TEXT_MESSAGE_START', 1],
      ['TEXT_MESSAGE_CONTENT', 3],
      ['TEXT_MESSAGE_END', 1],
    ]);
    expect(log[1].summary).toBe('Over the last 7 nights you averaged 6.2 h.');
    expect((log[1].payload as { delta: string }).delta).toBe('Over the last 7 nights you averaged 6.2 h.');
    expect(log[1].seq).toBe(2); // the row keeps its place in the sequence
  });

  it('does not fold deltas that belong to different messages, tool calls or runs', () => {
    const differentMessages = build([
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'a' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm2', delta: 'b' },
    ]);
    expect(differentMessages).toHaveLength(2);

    const args = build([
      { type: 'TOOL_CALL_ARGS', toolCallId: 'c1', delta: '{"days"' },
      { type: 'TOOL_CALL_ARGS', toolCallId: 'c1', delta: ':7}' },
      { type: 'TOOL_CALL_ARGS', toolCallId: 'c2', delta: '{}' },
    ]);
    expect(args.map((e) => e.count)).toEqual([2, 1]);

    const first = build([{ type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'a' }], 1);
    const second = appendEvent(first, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'b' }, { seq: 2, at: 0, run: 2 });
    expect(second).toHaveLength(2);
  });

  it('never folds other event types', () => {
    const log = build([
      { type: 'STATE_DELTA', delta: [{ op: 'add', path: '/plan', value: 1 }] },
      { type: 'STATE_DELTA', delta: [{ op: 'add', path: '/plan', value: 2 }] },
    ]);
    expect(log).toHaveLength(2);
  });

  it('leaves the log it was given untouched', () => {
    const log = build([{ type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'a' }]);
    const before = JSON.stringify(log);
    appendEvent(log, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'b' }, { seq: 2, at: 5, run: 1 });
    expect(JSON.stringify(log)).toBe(before);
  });

  it('keeps only the most recent rows', () => {
    let log: LogEntry[] = [];
    for (let i = 0; i < 1600; i += 1) {
      log = appendEvent(log, { type: 'STEP_STARTED', stepName: `s${i}` }, { seq: i, at: 0, run: 1 });
    }
    expect(log).toHaveLength(1500);
    expect(log[0].summary).toBe('s100');
  });
});

describe('requests', () => {
  it('summarises what the page sent', () => {
    expect(summarizeRequest({ messages: [{}, {}, {}], tools: [{}], state: { goals: {}, _ag_ui_thread_id: 't' } })).toBe('3 messages · 1 frontend tool · state: goals');
    expect(summarizeRequest({ messages: [{}], tools: [], state: {}, resume: [{}] })).toBe('1 message · 0 frontend tools · resume: 1 answer');
  });

  it('is logged as an outgoing row', () => {
    const log = appendRequest([], { messages: [], tools: [] }, { seq: 1, run: 1 });
    expect(log[0]).toMatchObject({ direction: 'out', family: 'request', type: 'RunAgentInput', count: 1 });
  });
});

describe('countByFamily', () => {
  it('counts wire events, not rows', () => {
    const log = build([
      { type: 'RUN_STARTED', runId: 'r1' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'a' },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm1', delta: 'b' },
      { type: 'CUSTOM', name: 'health.alert', value: {} },
      { type: 'RUN_FINISHED' },
    ]);
    expect(countByFamily(log)).toMatchObject({ lifecycle: 2, text: 2, custom: 1, tool: 0 });
  });
});
