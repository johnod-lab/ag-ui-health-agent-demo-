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
 * The state the agent and the page share, and the edits the page makes to it.
 *
 * The agent writes this state with its tools; changes arrive as STATE_DELTA
 * events. The page edits it too (ticking off a plan item, for example); those
 * edits travel back to the agent in the `state` field of the next run.
 *
 * Shared state arrives over the network, so it is read defensively: anything
 * that does not have the expected shape is dropped rather than trusted.
 */

export const PLAN_DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;
export type PlanDay = (typeof PLAN_DAYS)[number];

export const PLAN_CATEGORIES = ['sleep', 'activity', 'heart', 'blood_pressure', 'medication', 'other'] as const;
export type PlanCategory = (typeof PLAN_CATEGORIES)[number];

export interface PlanItem {
  id: string;
  day: PlanDay;
  title: string;
  detail: string;
  category: PlanCategory;
  done: boolean;
}

export interface Plan {
  week_of: string;
  items: PlanItem[];
  updated_by: 'agent' | 'user';
  revision: number;
}

export interface Goals {
  steps: number;
  sleep_hours: number;
  active_minutes: number;
}

export interface Reminder {
  id: string;
  title: string;
  time: string;
  days: 'daily' | 'weekdays' | 'weekends';
}

export interface SharedState {
  plan: Plan | null;
  goals: Goals;
  reminders: Reminder[];
}

export const MAX_PLAN_ITEMS = 10;
const TITLE_MAX = 60;
const DETAIL_MAX = 160;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown, max: number): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, max) : '';
}

function readPlanItem(value: unknown): PlanItem | null {
  if (!isRecord(value)) {
    return null;
  }
  const title = text(value.title, TITLE_MAX);
  const id = text(value.id, 40);
  if (!title || !id) {
    return null;
  }
  return {
    id,
    day: (PLAN_DAYS as readonly string[]).includes(value.day as string) ? (value.day as PlanDay) : 'Mon',
    title,
    detail: text(value.detail, DETAIL_MAX),
    category: (PLAN_CATEGORIES as readonly string[]).includes(value.category as string) ? (value.category as PlanCategory) : 'other',
    done: value.done === true,
  };
}

function readPlan(value: unknown): Plan | null {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    return null;
  }
  const items = value.items.map(readPlanItem).filter((item): item is PlanItem => item !== null).slice(0, MAX_PLAN_ITEMS);
  return {
    week_of: text(value.week_of, 10),
    items,
    updated_by: value.updated_by === 'user' ? 'user' : 'agent',
    revision: typeof value.revision === 'number' && Number.isFinite(value.revision) ? value.revision : 0,
  };
}

function readReminder(value: unknown): Reminder | null {
  if (!isRecord(value)) {
    return null;
  }
  const id = text(value.id, 40);
  const title = text(value.title, TITLE_MAX);
  const time = text(value.time, 5);
  if (!id || !title || !/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) {
    return null;
  }
  const days = value.days === 'weekdays' || value.days === 'weekends' ? value.days : 'daily';
  return { id, title, time, days };
}

function readNumber(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : fallback;
}

/** Turns whatever is in the agent's state into the shape the page renders. */
export function readSharedState(raw: unknown, defaults: Goals): SharedState {
  const state = isRecord(raw) ? raw : {};
  const goals = isRecord(state.goals) ? state.goals : {};
  return {
    plan: readPlan(state.plan),
    goals: {
      steps: readNumber(goals.steps, defaults.steps),
      sleep_hours: readNumber(goals.sleep_hours, defaults.sleep_hours),
      active_minutes: readNumber(goals.active_minutes, defaults.active_minutes),
    },
    reminders: Array.isArray(state.reminders) ? state.reminders.map(readReminder).filter((r): r is Reminder => r !== null) : [],
  };
}

function edited(plan: Plan, items: PlanItem[]): Plan {
  return { ...plan, items, updated_by: 'user', revision: plan.revision + 1 };
}

export function togglePlanItem(plan: Plan, id: string): Plan {
  return edited(
    plan,
    plan.items.map((item) => (item.id === id ? { ...item, done: !item.done } : item)),
  );
}

export function removePlanItem(plan: Plan, id: string): Plan {
  return edited(
    plan,
    plan.items.filter((item) => item.id !== id),
  );
}

export function renamePlanItem(plan: Plan, id: string, title: string): Plan {
  const clean = text(title, TITLE_MAX);
  if (!clean) {
    return plan;
  }
  return edited(
    plan,
    plan.items.map((item) => (item.id === id ? { ...item, title: clean } : item)),
  );
}

/** Adds an item the user typed. Returns the plan unchanged when it is full or the title is empty. */
export function addPlanItem(plan: Plan | null, weekOf: string, day: PlanDay, title: string): Plan | null {
  const clean = text(title, TITLE_MAX);
  const base: Plan = plan ?? { week_of: weekOf, items: [], updated_by: 'user', revision: 0 };
  if (!clean || base.items.length >= MAX_PLAN_ITEMS) {
    return plan;
  }
  const taken = new Set(base.items.map((item) => item.id));
  let n = base.items.length + 1;
  while (taken.has(`u${n}`)) {
    n += 1;
  }
  return edited(base, [...base.items, { id: `u${n}`, day, title: clean, detail: '', category: 'other', done: false }]);
}

export function removeReminder(reminders: Reminder[], id: string): Reminder[] {
  return reminders.filter((reminder) => reminder.id !== id);
}

/** Plan items grouped by day, in week order, skipping days with nothing planned. */
export function planByDay(plan: Plan): Array<{ day: PlanDay; items: PlanItem[] }> {
  return PLAN_DAYS.map((day) => ({ day, items: plan.items.filter((item) => item.day === day) })).filter((group) => group.items.length > 0);
}
