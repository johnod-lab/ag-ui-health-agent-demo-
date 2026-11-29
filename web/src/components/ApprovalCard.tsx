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

import { useId, useState, type FormEvent } from 'react';

import type { ApprovalRequest } from '../agent/transcript';
import type { ApprovalAnswer } from '../agent/useHealthAgent';
import { formatNumber } from '../lib/format';
import { num, str } from '../lib/read';
import { Icon } from './Icon';

interface ApprovalCardProps {
  request: ApprovalRequest;
  /** Set once the user has answered and the answer is waiting to be sent with others. */
  answered: ApprovalAnswer | undefined;
  onAnswer: (interruptId: string, response: ApprovalAnswer) => void;
}

const GOAL_STEPS: Record<string, number> = { steps: 500, hours: 0.5, minutes: 5 };
const REPEATS: Array<{ value: string; label: string }> = [
  { value: 'daily', label: 'Every day' },
  { value: 'weekdays', label: 'Weekdays' },
  { value: 'weekends', label: 'Weekends' },
];

/** A whole number without decimals, anything else with one. */
function formatAmount(value: number): string {
  return formatNumber(value, Number.isInteger(value) ? 0 : 1);
}

function Actions({ id, approveLabel, canApprove, onDecline }: { id: string; approveLabel: string; canApprove: boolean; onDecline: () => void }) {
  return (
    <div className="approval__actions">
      <button type="submit" id={`approval-${id}-approve-button`} className="btn btn--primary" disabled={!canApprove}>
        <Icon name="check" />
        {approveLabel}
      </button>
      <button type="button" id={`approval-${id}-decline-button`} className="btn" onClick={onDecline}>
        <Icon name="close" />
        Decline
      </button>
    </div>
  );
}

function GoalForm({ request, onAnswer }: Pick<ApprovalCardProps, 'request' | 'onAnswer'>) {
  const payload = request.payload ?? {};
  const proposed = num(payload.target) ?? 0;
  const min = num(payload.min);
  const max = num(payload.max);
  const unit = str(payload.unit) ?? '';
  const [value, setValue] = useState(String(proposed));
  const fieldId = useId();
  const parsed = Number(value);
  const inRange = value.trim() !== '' && Number.isFinite(parsed) && (min === null || parsed >= min) && (max === null || parsed <= max);
  const changed = inRange && parsed !== proposed;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (inRange) {
      // The edited number goes back in the resume payload. The server checks it again before saving.
      onAnswer(request.interruptId, changed ? { confirmed: true, payload: { target: parsed } } : { confirmed: true });
    }
  };

  return (
    <form className="approval__form" onSubmit={submit} noValidate>
      <div className="field-row">
        <label htmlFor={fieldId} className="field-label">
          New target{unit ? ` (${unit})` : ''}
        </label>
        <input
          id={fieldId}
          className="field field--number"
          type="number"
          inputMode="decimal"
          value={value}
          min={min ?? undefined}
          max={max ?? undefined}
          step={GOAL_STEPS[unit] ?? 1}
          aria-invalid={!inRange}
          aria-describedby={`${fieldId}-hint`}
          onChange={(event) => setValue(event.target.value)}
        />
        <p id={`${fieldId}-hint`} className={inRange ? 'field-hint' : 'field-hint field-hint--error'}>
          {!inRange && <Icon name="error" />}
          {min !== null && max !== null ? `Between ${formatAmount(min)} and ${formatAmount(max)}. You can change the number before approving.` : 'You can change the number before approving.'}
        </p>
      </div>
      <Actions id={request.interruptId} approveLabel={changed ? `Approve ${formatAmount(parsed)}` : 'Approve'} canApprove={inRange} onDecline={() => onAnswer(request.interruptId, { confirmed: false })} />
    </form>
  );
}

function ReminderForm({ request, onAnswer }: Pick<ApprovalCardProps, 'request' | 'onAnswer'>) {
  const payload = request.payload ?? {};
  const proposed = { title: str(payload.title) ?? '', time: str(payload.time) ?? '08:00', days: str(payload.days) ?? 'daily' };
  const [title, setTitle] = useState(proposed.title);
  const [time, setTime] = useState(proposed.time);
  const [days, setDays] = useState(proposed.days);
  const fieldId = useId();
  const valid = title.trim() !== '' && /^([01]\d|2[0-3]):[0-5]\d$/.test(time);
  const changed = title.trim() !== proposed.title || time !== proposed.time || days !== proposed.days;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (valid) {
      onAnswer(request.interruptId, changed ? { confirmed: true, payload: { title: title.trim(), time, days } } : { confirmed: true });
    }
  };

  return (
    <form className="approval__form" onSubmit={submit} noValidate>
      <div className="field-grid">
        <div className="field-row field-row--wide">
          <label htmlFor={`${fieldId}-title`} className="field-label">
            Reminder
          </label>
          <input id={`${fieldId}-title`} className="field" type="text" value={title} maxLength={60} aria-invalid={title.trim() === ''} onChange={(event) => setTitle(event.target.value)} />
        </div>
        <div className="field-row">
          <label htmlFor={`${fieldId}-time`} className="field-label">
            Time
          </label>
          <input id={`${fieldId}-time`} className="field" type="time" value={time} onChange={(event) => setTime(event.target.value)} />
        </div>
        <div className="field-row">
          <label htmlFor={`${fieldId}-days`} className="field-label">
            Repeats
          </label>
          <select id={`${fieldId}-days`} className="field" value={days} onChange={(event) => setDays(event.target.value)}>
            {REPEATS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </div>
      <p className="field-hint">You can change any of these before approving. Reminders are saved in this demo only; nothing is scheduled.</p>
      <Actions id={request.interruptId} approveLabel={changed ? 'Approve with changes' : 'Approve'} canApprove={valid} onDecline={() => onAnswer(request.interruptId, { confirmed: false })} />
    </form>
  );
}

/**
 * The agent has paused and is asking before it changes something.
 *
 * In AG-UI terms: the run ended with outcome "interrupt". Whatever the user
 * decides here is sent back in the `resume` field of the next run, and the
 * tool picks up where it stopped.
 */
export function ApprovalCard({ request, answered, onAnswer }: ApprovalCardProps) {
  const kind = str(request.payload?.kind);
  return (
    <div className="approval">
      <p className="approval__question">
        <Icon name="front_hand" />
        <span>{request.message}</span>
      </p>
      {answered ? (
        <p className="outcome outcome--neutral" role="status">
          <Icon name="info" />
          <span>Your answer is noted. It will be sent once you have answered the other request.</span>
        </p>
      ) : kind === 'goal' ? (
        <GoalForm request={request} onAnswer={onAnswer} />
      ) : kind === 'reminder' ? (
        <ReminderForm request={request} onAnswer={onAnswer} />
      ) : (
        <form
          className="approval__form"
          onSubmit={(event) => {
            event.preventDefault();
            onAnswer(request.interruptId, { confirmed: true });
          }}
        >
          <Actions id={request.interruptId} approveLabel="Approve" canApprove onDecline={() => onAnswer(request.interruptId, { confirmed: false })} />
        </form>
      )}
    </div>
  );
}
