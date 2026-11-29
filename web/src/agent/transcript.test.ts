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

import type { Interrupt, Message } from '@ag-ui/client';
import { describe, expect, it } from 'vitest';

import { buildTranscript, readInterrupt, UNANNOUNCED_CALL, type ToolBlock } from './transcript';

// Message shapes below follow what the client library held after real runs
// against the demo server (ids shortened).

const user = (id: string, content: string): Message => ({ id, role: 'user', content });
const text = (id: string, content: string): Message => ({ id, role: 'assistant', content });
const call = (id: string, name: string, args: unknown): Message => ({
  id,
  role: 'assistant',
  toolCalls: [{ id, type: 'function', function: { name, arguments: JSON.stringify(args) } }],
});
const result = (id: string, toolCallId: string, value: unknown): Message => ({ id, role: 'tool', toolCallId, content: JSON.stringify(value) });
const reasoning = (id: string, content: string): Message => ({ id, role: 'reasoning', content });

const tools = (blocks: ReturnType<typeof buildTranscript>) => blocks.filter((b): b is ToolBlock => b.kind === 'tool');

const GOAL_INTERRUPT: Interrupt = {
  id: 'adk-7af1',
  reason: 'confirmation',
  message: 'Change your nightly sleep goal from 7.5 to 8.0 hours?',
  toolCallId: 'adk-7af1',
  metadata: {
    adk: {
      originalFunctionCall: { id: 'call_1149', args: { target: 8, goal: 'sleep_hours' }, name: 'update_goal' },
      toolConfirmation: {
        hint: 'Change your nightly sleep goal from 7.5 to 8.0 hours?',
        confirmed: false,
        payload: { kind: 'goal', goal: 'sleep_hours', current: 7.5, target: 8, unit: 'hours', min: 6, max: 9.5 },
      },
    },
  },
};

const AWAITING = { status: 'awaiting_approval', note: 'The user has been asked to approve this change. Nothing has changed yet.' };
const CONFIRMATION_CALL = call('adk-7af1', 'adk_request_confirmation', { originalFunctionCall: { id: 'call_1149' } });

describe('buildTranscript', () => {
  it('pairs a tool call with its result', () => {
    const blocks = buildTranscript(
      [user('u1', 'How did I sleep?'), call('c1', 'get_sleep_nights', { days: 7 }), result('t1', 'c1', { nights: [] }), text('a1', 'You slept well.')],
      [],
      false,
    );
    expect(blocks.map((b) => b.kind)).toEqual(['user', 'tool', 'assistant']);
    expect(tools(blocks)[0]).toMatchObject({ id: 'c1', name: 'get_sleep_nights', args: { days: 7 }, result: { nights: [] }, status: 'done', approval: null });
  });

  it('shows an open approval on the call it is about and hides the bookkeeping call', () => {
    const messages = [user('u1', 'Set my sleep goal to 8 hours'), call('call_1149', 'update_goal', { target: 8, goal: 'sleep_hours' }), result('t1', 'call_1149', AWAITING), CONFIRMATION_CALL];
    const blocks = buildTranscript(messages, [GOAL_INTERRUPT], false);
    expect(blocks.map((b) => b.kind)).toEqual(['user', 'tool']);
    const [goal] = tools(blocks);
    expect(goal.status).toBe('awaiting_approval');
    expect(goal.approval).toEqual({
      interruptId: 'adk-7af1',
      message: 'Change your nightly sleep goal from 7.5 to 8.0 hours?',
      payload: { kind: 'goal', goal: 'sleep_hours', current: 7.5, target: 8, unit: 'hours', min: 6, max: 9.5 },
    });
  });

  it('uses the later of two results once the approval has been answered', () => {
    const updated = { status: 'updated', goal: 'sleep_hours', previous: 7.5, target: 8, unit: 'hours', adjusted_by_user: false };
    const messages = [
      user('u1', 'Set my sleep goal to 8 hours'),
      call('call_1149', 'update_goal', { target: 8, goal: 'sleep_hours' }),
      result('t1', 'call_1149', AWAITING),
      result('t2', 'call_1149', updated),
      CONFIRMATION_CALL,
      text('a1', 'Your nightly sleep goal has been updated to 8.0 hours.'),
    ];
    const blocks = buildTranscript(messages, [], false);
    expect(blocks.map((b) => b.kind)).toEqual(['user', 'tool', 'assistant']);
    expect(tools(blocks)[0]).toMatchObject({ status: 'done', result: updated, approval: null });
  });

  it('still offers an approval when its call is missing from the messages', () => {
    const blocks = buildTranscript([user('u1', 'Set my sleep goal to 8 hours')], [GOAL_INTERRUPT], false);
    const [orphan] = tools(blocks);
    expect(orphan).toMatchObject({ id: 'call_1149', name: 'update_goal', status: 'awaiting_approval', args: { target: 8, goal: 'sleep_hours' } });
    expect(orphan.approval?.interruptId).toBe('adk-7af1');
  });

  it('marks a call without a result as running only in the current turn', () => {
    const cutShort = [user('u1', 'Anything unusual?'), call('c1', 'check_health_domain', { domain: 'sleep', days: 30 })];
    expect(tools(buildTranscript(cutShort, [], true))[0].status).toBe('running');
    expect(tools(buildTranscript(cutShort, [], false))[0].status).toBe('stopped');

    const nextTurn = [...cutShort, user('u2', 'Never mind'), call('c2', 'get_health_overview', {})];
    const statuses = tools(buildTranscript(nextTurn, [], true)).map((b) => b.status);
    expect(statuses).toEqual(['stopped', 'running']);
  });

  it('keeps arguments that are still streaming as text', () => {
    const partial: Message = { id: 'c1', role: 'assistant', toolCalls: [{ id: 'c1', type: 'function', function: { name: 'get_metric_series', arguments: '{"metric":"st' } }] };
    const [block] = tools(buildTranscript([user('u1', 'Steps?'), partial], [], true));
    expect(block.args).toBeUndefined();
    expect(block.argsText).toBe('{"metric":"st');
  });

  it('shows repeated reasoning once per turn, keeping the fuller version in place', () => {
    const full = '**Checking sleep**\n\nLooking at nights.\n\n**Ranking findings**\n\nMost important first.';
    const tail = '**Ranking findings**\n\nMost important first.';
    const blocks = buildTranscript([user('u1', 'Anything unusual?'), reasoning('r1', full), text('a1', 'Here is what stands out.'), reasoning('r2', tail)], [], false);
    expect(blocks.map((b) => b.kind)).toEqual(['user', 'reasoning', 'assistant']);

    const grown = buildTranscript([user('u1', 'q'), reasoning('r1', tail), text('a1', 'answer'), reasoning('r2', full)], [], false);
    expect(grown.map((b) => b.kind)).toEqual(['user', 'reasoning', 'assistant']);
    expect(grown[1]).toMatchObject({ kind: 'reasoning', id: 'r1', text: full });
  });

  it('shows the same reasoning again in a later turn', () => {
    const thought = '**Thinking**\n\nSame words.';
    const blocks = buildTranscript([user('u1', 'q1'), reasoning('r1', thought), text('a1', 'one'), user('u2', 'q2'), reasoning('r2', thought), text('a2', 'two')], [], false);
    expect(blocks.filter((b) => b.kind === 'reasoning')).toHaveLength(2);
  });

  it('marks the last text as streaming while a run is active', () => {
    const messages = [user('u1', 'Hi'), text('a1', 'Hel')];
    expect(buildTranscript(messages, [], true).at(-1)).toMatchObject({ kind: 'assistant', streaming: true });
    expect(buildTranscript(messages, [], false).at(-1)).toMatchObject({ kind: 'assistant', streaming: false });
  });

  it('passes activity messages through and reads text from content parts', () => {
    const activity: Message = { id: 'scan-1', role: 'activity', activityType: 'health_scan', content: { title: 'Health check', checks: [] } };
    const parts: Message = { id: 'u1', role: 'user', content: [{ type: 'text', text: 'Hello ' }, { type: 'text', text: 'there' }] };
    const blocks = buildTranscript([parts, activity], [], false);
    expect(blocks[0]).toEqual({ kind: 'user', id: 'u1', text: 'Hello there' });
    expect(blocks[1]).toEqual({ kind: 'activity', id: 'scan-1', activityType: 'health_scan', content: { title: 'Health check', checks: [] } });
  });

  it('puts a progress card above the tool call that started it', () => {
    const scan: Message = { id: 'scan-1', role: 'activity', activityType: 'health_scan', content: { title: 'Health check', checks: [{ domain: 'sleep' }] } };
    const blocks = buildTranscript(
      [
        user('u1', 'Anything unusual?'),
        reasoning('r1', 'Checking each area.'),
        call('c1', 'check_health_domain', { domain: 'sleep', days: 30 }),
        scan,
        result('t1', 'c1', { findings: [] }),
        call('c2', 'check_health_domain', { domain: 'heart', days: 30 }),
        result('t2', 'c2', { findings: [] }),
      ],
      [],
      true,
    );
    expect(blocks.map((b) => `${b.kind}:${b.id}`)).toEqual(['user:u1', 'reasoning:r1', 'activity:scan-1', 'tool:c1', 'tool:c2']);
  });

  it('drops assistant messages that carry neither text nor a visible call', () => {
    const blocks = buildTranscript([user('u1', 'q'), CONFIRMATION_CALL, text('a1', '   ')], [], false);
    expect(blocks.map((b) => b.kind)).toEqual(['user']);
  });
});

describe('a result whose call never arrived', () => {
  // Seen in real runs before the server announced every call: the model asked for a
  // browser tool and two server tools in one step, and only the browser tool's call was sent.
  const messages: Message[] = [
    user('u1', 'How did I sleep this week?'),
    call('focus-1', 'focus_chart', { metric: 'sleep_hours', start_date: '2026-11-21', end_date: '2026-11-27' }),
    result('m1', 'sleep-1', { days: 7, unit: 'h', usual_hours: 7.3 }),
    result('m2', 'summary-1', { metric: 'sleep_hours', label: 'Sleep', unit: 'h' }),
    result('m3', 'focus-1', { status: 'shown' }),
    text('a1', 'Over the past week you averaged 7.3 hours of sleep per night.'),
  ];

  it('is shown as it is, after the calls that were announced', () => {
    const cards = tools(buildTranscript(messages, [], false));
    expect(cards.map((card) => [card.id, card.name, card.status])).toEqual([
      ['focus-1', 'focus_chart', 'done'],
      ['sleep-1', UNANNOUNCED_CALL, 'done'],
      ['summary-1', UNANNOUNCED_CALL, 'done'],
    ]);
    expect(cards[1].result).toEqual({ days: 7, unit: 'h', usual_hours: 7.3 });
    expect(cards[1].args).toBeUndefined();
  });

  it('is not added when the call is known, however many results it has', () => {
    const known: Message[] = [user('u1', 'Set my step goal to 9,000.'), call('goal-1', 'update_goal', { goal: 'steps', target: 9000 }), result('m1', 'goal-1', { status: 'awaiting_approval' }), result('m2', 'goal-1', { status: 'updated' })];
    const cards = tools(buildTranscript(known, [], false));
    expect(cards.map((card) => card.name)).toEqual(['update_goal']);
    expect(cards[0].result).toEqual({ status: 'updated' });
  });

  it('is not added for the bookkeeping call the page hides', () => {
    const hidden: Message[] = [user('u1', 'Set my step goal to 9,000.'), call('adk-1', 'adk_request_confirmation', {}), result('m1', 'adk-1', { confirmed: true })];
    expect(tools(buildTranscript(hidden, [], false))).toEqual([]);
  });
});

describe('readInterrupt', () => {
  it('falls back to the interrupt itself when the metadata is missing', () => {
    const bare: Interrupt = { id: 'i1', reason: 'confirmation', toolCallId: 'c9' };
    expect(readInterrupt(bare)).toEqual({
      toolCallId: 'c9',
      name: null,
      args: undefined,
      request: { interruptId: 'i1', message: 'The agent is asking for your approval.', payload: null },
    });
  });

  it('reads a framework-neutral proposal from metadata.proposal using interrupt.toolCallId', () => {
    const agInterrupt: Interrupt = {
      id: 'ag-int-1',
      reason: 'confirmation',
      message: 'Change your daily step goal from 8,000 to 9,000 steps?',
      toolCallId: 'call-99',
      metadata: {
        proposal: { kind: 'goal', goal: 'steps', current: 8000, target: 9000, unit: 'steps', min: 2000, max: 20000 },
      },
    };
    expect(readInterrupt(agInterrupt)).toEqual({
      toolCallId: 'call-99',
      name: null,
      args: undefined,
      request: {
        interruptId: 'ag-int-1',
        message: 'Change your daily step goal from 8,000 to 9,000 steps?',
        payload: { kind: 'goal', goal: 'steps', current: 8000, target: 9000, unit: 'steps', min: 2000, max: 20000 },
      },
    });
  });
});
