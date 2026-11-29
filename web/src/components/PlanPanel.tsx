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

import { useState, type FormEvent } from 'react';

import type { Day } from '../data/health';
import type { IconName } from '../icons';
import { addDays, formatDay, formatDayWithWeekday, formatNumber, formatTimeOfDay, formatWeekday } from '../lib/format';
import {
  addPlanItem,
  MAX_PLAN_ITEMS,
  PLAN_DAYS,
  planByDay,
  removePlanItem,
  removeReminder,
  renamePlanItem,
  togglePlanItem,
  type Goals,
  type Plan,
  type PlanCategory,
  type PlanDay,
  type PlanItem,
  type Reminder,
  type SharedState,
} from '../state/sharedState';
import { Icon } from './Icon';

const CATEGORY: Record<PlanCategory, { icon: IconName; label: string }> = {
  sleep: { icon: 'bedtime', label: 'Sleep' },
  activity: { icon: 'directions_walk', label: 'Activity' },
  heart: { icon: 'monitor_heart', label: 'Heart' },
  blood_pressure: { icon: 'blood_pressure', label: 'Blood pressure' },
  medication: { icon: 'pill', label: 'Medication' },
  other: { icon: 'task_alt', label: 'Other' },
};

const REPEAT_LABELS: Record<Reminder['days'], string> = { daily: 'Every day', weekdays: 'Weekdays', weekends: 'Weekends' };

interface PlanPanelProps {
  shared: SharedState;
  days: Day[];
  /** The Monday a plan the user starts by hand belongs to. */
  weekOf: string;
  /** While a run is active the board is read-only: the run's final state would overwrite an edit. */
  busy: boolean;
  /** Changes each time the agent updates shared state, to replay the "just updated" cue. */
  stateUpdates: number;
  onEdit: (patch: { plan?: Plan; reminders?: Reminder[] }) => void;
}

function GoalRows({ goals, days }: { goals: Goals; days: Day[] }) {
  const week = days.slice(-7);
  const rows: Array<{ key: keyof Goals; icon: IconName; label: string; target: string; met: number }> = [
    { key: 'steps', icon: 'directions_walk', label: 'Steps', target: `${formatNumber(goals.steps)} a day`, met: week.filter((day) => day.steps >= goals.steps).length },
    { key: 'sleep_hours', icon: 'bedtime', label: 'Sleep', target: `${formatNumber(goals.sleep_hours, 1)} h a night`, met: week.filter((day) => day.sleep.hours >= goals.sleep_hours).length },
    {
      key: 'active_minutes',
      icon: 'target',
      label: 'Active minutes',
      target: `${formatNumber(goals.active_minutes)} min a day`,
      met: week.filter((day) => day.active_minutes >= goals.active_minutes).length,
    },
  ];
  return (
    <ul className="goals list-reset">
      {rows.map((row) => (
        <li key={row.key} className="goal" id={`goal-${row.key}`}>
          <span className="badge-icon badge-icon--small">
            <Icon name={row.icon} />
          </span>
          <span className="goal__label">{row.label}</span>
          <span className="goal__target">{row.target}</span>
          <span className="goal__met">met {formatNumber(row.met)} of the last 7 days</span>
        </li>
      ))}
    </ul>
  );
}

function PlanRow({ plan, item, busy, onEdit }: { plan: Plan; item: PlanItem; busy: boolean; onEdit: PlanPanelProps['onEdit'] }) {
  const [draft, setDraft] = useState<string | null>(null);
  const category = CATEGORY[item.category];
  const checkboxId = `plan-item-${item.id}-done`;

  const save = (event: FormEvent) => {
    event.preventDefault();
    if (draft !== null && draft.trim() !== '') {
      onEdit({ plan: renamePlanItem(plan, item.id, draft) });
    }
    setDraft(null);
  };

  return (
    <li className={item.done ? 'plan-item plan-item--done' : 'plan-item'}>
      <input type="checkbox" id={checkboxId} className="plan-item__check" checked={item.done} disabled={busy} onChange={() => onEdit({ plan: togglePlanItem(plan, item.id) })} />
      <div className="plan-item__body">
        {draft === null ? (
          <label htmlFor={checkboxId} className="plan-item__title">
            {item.title}
          </label>
        ) : (
          <form className="plan-item__edit" onSubmit={save}>
            <label htmlFor={`plan-item-${item.id}-title-input`} className="visually-hidden">
              Title of this plan item
            </label>
            {/* The user just pressed Edit, so the cursor goes straight into the field. */}
            <input id={`plan-item-${item.id}-title-input`} className="field" type="text" value={draft} maxLength={60} autoFocus onChange={(event) => setDraft(event.target.value)} />
            <button type="submit" id={`plan-item-${item.id}-save-button`} className="btn btn--small btn--primary">
              Save
            </button>
            <button type="button" id={`plan-item-${item.id}-cancel-button`} className="btn btn--small" onClick={() => setDraft(null)}>
              Cancel
            </button>
          </form>
        )}
        {item.detail && <p className="plan-item__detail">{item.detail}</p>}
        <p className="plan-item__category">
          <Icon name={category.icon} />
          {category.label}
        </p>
      </div>
      {draft === null && (
        <div className="plan-item__actions">
          <button type="button" id={`plan-item-${item.id}-edit-button`} className="btn btn--quiet btn--icon btn--small" disabled={busy} onClick={() => setDraft(item.title)}>
            <Icon name="edit" />
            <span className="visually-hidden">Edit “{item.title}”</span>
          </button>
          <button type="button" id={`plan-item-${item.id}-remove-button`} className="btn btn--quiet btn--icon btn--small" disabled={busy} onClick={() => onEdit({ plan: removePlanItem(plan, item.id) })}>
            <Icon name="delete" />
            <span className="visually-hidden">Remove “{item.title}”</span>
          </button>
        </div>
      )}
    </li>
  );
}

function AddItemForm({ plan, weekOf, busy, onEdit }: { plan: Plan | null; weekOf: string; busy: boolean; onEdit: PlanPanelProps['onEdit'] }) {
  const [day, setDay] = useState<PlanDay>('Mon');
  const [title, setTitle] = useState('');
  const full = (plan?.items.length ?? 0) >= MAX_PLAN_ITEMS;
  const monday = plan?.week_of || weekOf;

  const add = (event: FormEvent) => {
    event.preventDefault();
    const next = addPlanItem(plan, weekOf, day, title);
    if (next && next !== plan) {
      onEdit({ plan: next });
      setTitle('');
    }
  };

  return (
    <form className="plan-add" onSubmit={add}>
      <label htmlFor="plan-add-day-select" className="visually-hidden">
        Day for the new item
      </label>
      <select id="plan-add-day-select" className="field plan-add__day" value={day} disabled={busy || full} onChange={(event) => setDay(event.target.value as PlanDay)}>
        {PLAN_DAYS.map((option, index) => (
          <option key={option} value={option}>
            {formatWeekday(addDays(monday, index))}
          </option>
        ))}
      </select>
      <label htmlFor="plan-add-title-input" className="visually-hidden">
        New plan item
      </label>
      <input
        id="plan-add-title-input"
        className="field plan-add__title"
        type="text"
        value={title}
        maxLength={60}
        placeholder={full ? 'The plan is full' : 'Add your own item'}
        disabled={busy || full}
        onChange={(event) => setTitle(event.target.value)}
      />
      <button type="submit" id="plan-add-button" className="btn btn--small" disabled={busy || full || title.trim() === ''}>
        <Icon name="add" />
        Add
      </button>
    </form>
  );
}

/**
 * Goals, the plan for next week, and reminders: the state the agent and the
 * user share. The agent writes it with tools (changes arrive as STATE_DELTA);
 * the user edits it here, and the edits go back with the next message.
 */
export function PlanPanel({ shared, days, weekOf, busy, stateUpdates, onEdit }: PlanPanelProps) {
  const { plan, goals, reminders } = shared;
  const monday = plan?.week_of || weekOf;
  const groups = plan ? planByDay(plan) : [];
  const done = plan ? plan.items.filter((item) => item.done).length : 0;

  return (
    <>
      <section className="card" aria-labelledby="goals-title">
        <header className="card__head">
          <h2 id="goals-title" className="card__title">
            Goals
          </h2>
          <span className="ptag">interrupt · resume</span>
        </header>
        <GoalRows goals={goals} days={days} />
        <p className="card__foot">The agent can propose a new goal. Nothing changes until you approve it.</p>
      </section>

      <section className="card" aria-labelledby="plan-title">
        <header className="card__head">
          <h2 id="plan-title" className="card__title">
            Plan for the week of {formatDay(monday)}
          </h2>
          {/* Remounting on each update replays the cue that the agent just wrote to shared state. */}
          <span key={stateUpdates} className={stateUpdates > 0 ? 'ptag ptag--flash' : 'ptag'}>
            shared state
          </span>
        </header>
        {plan && plan.items.length > 0 ? (
          <>
            <p className="plan__status">
              {plan.updated_by === 'user' ? (
                <>
                  <Icon name="person" />
                  Edited by you. The agent sees your changes with your next message.
                </>
              ) : (
                <>
                  <Icon name="smart_toy" />
                  Written by the agent. Tick, rename, remove or add items; it will see what you changed.
                </>
              )}
            </p>
            <p className="plan__progress">
              {formatNumber(done)} of {formatNumber(plan.items.length)} done
            </p>
            <ol className="plan list-reset">
              {groups.map((group) => (
                <li key={group.day} className="plan__day">
                  <h3 className="plan__day-name">{formatDayWithWeekday(addDays(monday, PLAN_DAYS.indexOf(group.day)))}</h3>
                  <ul className="plan__items list-reset">
                    {group.items.map((item) => (
                      <PlanRow key={item.id} plan={plan} item={item} busy={busy} onEdit={onEdit} />
                    ))}
                  </ul>
                </li>
              ))}
            </ol>
          </>
        ) : (
          <p className="empty">No plan yet. Ask the agent to plan your week. It writes the plan here through shared state, and you can then edit it.</p>
        )}
        <AddItemForm plan={plan} weekOf={weekOf} busy={busy} onEdit={onEdit} />
        {busy && <p className="card__foot">The board is read-only while the agent is working.</p>}
      </section>

      <section className="card" aria-labelledby="reminders-title">
        <header className="card__head">
          <h2 id="reminders-title" className="card__title">
            Reminders
          </h2>
          <span className="ptag">interrupt · resume</span>
        </header>
        {reminders.length === 0 ? (
          <p className="empty">None yet. Ask the agent to add one; it will ask you to approve it first.</p>
        ) : (
          <ul className="reminders list-reset">
            {reminders.map((reminder) => (
              <li key={reminder.id} className="reminder">
                <Icon name="notifications" />
                <span className="reminder__time">{formatTimeOfDay(reminder.time)}</span>
                <span className="reminder__title">{reminder.title}</span>
                <span className="reminder__days">{REPEAT_LABELS[reminder.days]}</span>
                <button type="button" id={`reminder-${reminder.id}-remove-button`} className="btn btn--quiet btn--icon btn--small" disabled={busy} onClick={() => onEdit({ reminders: removeReminder(reminders, reminder.id) })}>
                  <Icon name="delete" />
                  <span className="visually-hidden">Remove the reminder “{reminder.title}”</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        <p className="card__foot">Reminders are saved in this demo only. No notification is scheduled.</p>
      </section>
    </>
  );
}
