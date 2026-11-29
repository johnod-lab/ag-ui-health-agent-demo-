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

import { FOCUS_CHART_TOOL, readFocusArgs } from './frontendTools';

const BOUNDS = { start: '2026-08-30', end: '2026-11-27' };

describe('readFocusArgs', () => {
  it('accepts a valid request and reports what was shown', () => {
    const outcome = readFocusArgs({ metric: 'sleep_hours', start_date: '2026-11-09', end_date: '2026-11-17', label: '  Short   nights ' }, BOUNDS);
    expect(outcome).toEqual({
      ok: true,
      focus: { metric: 'sleep_hours', start: '2026-11-09', end: '2026-11-17', label: 'Short nights', source: 'agent' },
      result: { status: 'shown', metric: 'sleep_hours', start_date: '2026-11-09', end_date: '2026-11-17' },
    });
  });

  it('clips a range that runs past the data', () => {
    const outcome = readFocusArgs({ metric: 'steps', start_date: '2026-01-01', end_date: '2027-01-01' }, BOUNDS);
    expect(outcome.ok && [outcome.focus.start, outcome.focus.end, outcome.focus.label]).toEqual(['2026-08-30', '2026-11-27', '']);
  });

  it.each([
    [null, 'Arguments must be an object.'],
    [['sleep_hours'], 'Arguments must be an object.'],
    [{ metric: 'vibes', start_date: '2026-11-09', end_date: '2026-11-17' }, 'Unknown metric'],
    [{ metric: 'steps', start_date: 'last week', end_date: '2026-11-17' }, 'YYYY-MM-DD'],
    [{ metric: 'steps', start_date: '2026-13-45', end_date: '2026-11-17' }, 'YYYY-MM-DD'],
    [{ metric: 'steps', start_date: '2026-11-17', end_date: '2026-11-09' }, 'must not be before'],
    [{ metric: 'steps', start_date: '2025-01-01', end_date: '2025-02-01' }, 'No data in that range'],
  ])('rejects %j with a message the agent can act on', (args, message) => {
    const outcome = readFocusArgs(args, BOUNDS);
    expect(outcome.ok).toBe(false);
    expect(outcome.result.status).toBe('error');
    expect(String(outcome.result.error)).toContain(message);
  });

  it('ignores a label that is not text and caps a long one', () => {
    const odd = readFocusArgs({ metric: 'hrv', start_date: '2026-11-01', end_date: '2026-11-02', label: { nested: true } }, BOUNDS);
    expect(odd.ok && odd.focus.label).toBe('');
    const long = readFocusArgs({ metric: 'hrv', start_date: '2026-11-01', end_date: '2026-11-02', label: 'x'.repeat(200) }, BOUNDS);
    expect(long.ok && long.focus.label).toHaveLength(60);
  });
});

describe('the tool definition sent to the agent', () => {
  it('is a JSON schema with the three required arguments', () => {
    expect(FOCUS_CHART_TOOL.name).toBe('focus_chart');
    expect(FOCUS_CHART_TOOL.parameters.required).toEqual(['metric', 'start_date', 'end_date']);
    expect(FOCUS_CHART_TOOL.parameters.properties.metric.enum).toContain('sleep_hours');
  });
});
