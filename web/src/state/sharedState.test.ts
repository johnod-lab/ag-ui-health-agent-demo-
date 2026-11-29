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

import {
  addPlanItem,
  MAX_PLAN_ITEMS,
  planByDay,
  readSharedState,
  removePlanItem,
  removeReminder,
  renamePlanItem,
  togglePlanItem,
  type Goals,
  type Plan,
} from './sharedState';

const DEFAULTS: Goals = { steps: 8000, sleep_hours: 7.5, active_minutes: 30 };

function plan(): Plan {
  return {
    week_of: '2026-11-30',
    revision: 2,
    updated_by: 'agent',
    items: [
      { id: 'p1', day: 'Mon', title: 'Lights out by 10:30pm', detail: 'Sleep was short for nine nights.', category: 'sleep', done: false },
      { id: 'p2', day: 'Wed', title: 'Walk 20 minutes after lunch', detail: '', category: 'activity', done: false },
      { id: 'p3', day: 'Mon', title: 'Take the morning pill', detail: '', category: 'medication', done: true },
    ],
  };
}

describe('readSharedState', () => {
  it('uses the defaults when the agent has not written anything yet', () => {
    expect(readSharedState(undefined, DEFAULTS)).toEqual({ plan: null, goals: DEFAULTS, reminders: [] });
    expect(readSharedState({ _ag_ui_thread_id: 't1', pending_tool_calls: [] }, DEFAULTS)).toEqual({ plan: null, goals: DEFAULTS, reminders: [] });
  });

  it('reads a plan, goals and reminders written by the agent', () => {
    const state = readSharedState(
      { plan: plan(), goals: { steps: 8500 }, reminders: [{ id: 'r-1', title: 'Take pill', time: '08:00', days: 'daily' }] },
      DEFAULTS,
    );
    expect(state.plan?.items).toHaveLength(3);
    expect(state.goals).toEqual({ steps: 8500, sleep_hours: 7.5, active_minutes: 30 });
    expect(state.reminders).toEqual([{ id: 'r-1', title: 'Take pill', time: '08:00', days: 'daily' }]);
  });

  it('drops anything that does not have the expected shape instead of trusting it', () => {
    const state = readSharedState(
      {
        plan: {
          week_of: '2026-11-30',
          items: [
            { id: 'p1', day: 'Someday', title: '  Stretch \n daily  ', category: 'vibes', done: 'yes' },
            { id: 'p2', title: '' },
            'not an item',
            null,
          ],
        },
        goals: { steps: -5, sleep_hours: 'lots', active_minutes: Number.NaN },
        reminders: [{ id: 'r1', title: 'Bad time', time: '25:99' }, { title: 'No id', time: '08:00' }, 7],
      },
      DEFAULTS,
    );
    expect(state.plan?.items).toEqual([{ id: 'p1', day: 'Mon', title: 'Stretch daily', detail: '', category: 'other', done: false }]);
    expect(state.goals).toEqual(DEFAULTS);
    expect(state.reminders).toEqual([]);
  });

  it('caps the length of text and the number of items', () => {
    const many = Array.from({ length: 25 }, (_, i) => ({ id: `p${i}`, day: 'Mon', title: 'x'.repeat(500), detail: 'y'.repeat(500) }));
    const state = readSharedState({ plan: { week_of: '2026-11-30', items: many } }, DEFAULTS);
    expect(state.plan?.items).toHaveLength(MAX_PLAN_ITEMS);
    expect(state.plan?.items[0].title).toHaveLength(60);
    expect(state.plan?.items[0].detail).toHaveLength(160);
  });
});

describe('editing the plan', () => {
  it('toggles one item and records that the user made the edit', () => {
    const next = togglePlanItem(plan(), 'p1');
    expect(next.items.map((item) => item.done)).toEqual([true, false, true]);
    expect(next.updated_by).toBe('user');
    expect(next.revision).toBe(3);
  });

  it('does not change the plan it was given', () => {
    const original = plan();
    togglePlanItem(original, 'p1');
    removePlanItem(original, 'p2');
    renamePlanItem(original, 'p1', 'Changed');
    expect(original).toEqual(plan());
  });

  it('removes and renames items', () => {
    expect(removePlanItem(plan(), 'p2').items.map((item) => item.id)).toEqual(['p1', 'p3']);
    expect(renamePlanItem(plan(), 'p2', '  Walk 30   minutes ').items[1].title).toBe('Walk 30 minutes');
    expect(renamePlanItem(plan(), 'p2', '   ')).toEqual(plan());
  });

  it('adds an item the user typed, with an id that does not clash', () => {
    const next = addPlanItem(plan(), '2026-11-30', 'Fri', 'Call the pharmacy');
    expect(next?.items.at(-1)).toEqual({ id: 'u4', day: 'Fri', title: 'Call the pharmacy', detail: '', category: 'other', done: false });
    expect(next?.updated_by).toBe('user');
  });

  it('starts a plan when there is none, and refuses blank titles and full plans', () => {
    const started = addPlanItem(null, '2026-11-30', 'Mon', 'First thing');
    expect(started?.week_of).toBe('2026-11-30');
    expect(started?.items).toHaveLength(1);
    expect(addPlanItem(null, '2026-11-30', 'Mon', '  ')).toBeNull();

    let full: Plan | null = null;
    for (let i = 0; i < MAX_PLAN_ITEMS; i += 1) {
      full = addPlanItem(full, '2026-11-30', 'Mon', `Item ${i}`);
    }
    expect(full?.items).toHaveLength(MAX_PLAN_ITEMS);
    expect(addPlanItem(full, '2026-11-30', 'Mon', 'One too many')).toBe(full);
  });

  it('groups items by day in week order and skips empty days', () => {
    expect(planByDay(plan()).map((group) => [group.day, group.items.map((item) => item.id)])).toEqual([
      ['Mon', ['p1', 'p3']],
      ['Wed', ['p2']],
    ]);
  });
});

describe('removeReminder', () => {
  it('removes by id', () => {
    const reminders = [
      { id: 'r1', title: 'A', time: '08:00', days: 'daily' as const },
      { id: 'r2', title: 'B', time: '21:30', days: 'weekdays' as const },
    ];
    expect(removeReminder(reminders, 'r1')).toEqual([reminders[1]]);
    expect(removeReminder(reminders, 'nope')).toEqual(reminders);
  });
});
