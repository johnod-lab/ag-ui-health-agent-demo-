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

import { chartKindFor, decimalsFor, describeCall, metricName, readToolView } from './toolViews';

// Result shapes follow what the server's tools return (see app/health/analysis.py and app/tools.py).

describe('readToolView', () => {
  it('reads a tool error whatever the tool', () => {
    expect(readToolView('get_metric_series', { status: 'error', error: 'Unknown metric.' })).toEqual({ kind: 'error', message: 'Unknown metric.' });
  });

  it.each([undefined, null, 'text', 42, []])('gives up on a result that is not an object: %j', (value) => {
    expect(readToolView('get_metric_series', value)).toEqual({ kind: 'unknown' });
  });

  it('gives up on a tool it does not know', () => {
    expect(readToolView('transfer_money', { status: 'ok' })).toEqual({ kind: 'unknown' });
  });

  it('reads a series and drops points it cannot use', () => {
    const view = readToolView('get_metric_series', {
      metric: 'steps',
      label: 'Steps',
      unit: 'steps',
      start_date: '2026-11-25',
      end_date: '2026-11-27',
      days: 3,
      usual: 8141,
      goal: 8000,
      points: [{ date: '2026-11-25', value: 5200 }, { date: 'yesterday', value: 1 }, { date: '2026-11-26', value: null }, { date: '2026-11-27', value: 6100 }],
    });
    expect(view).toEqual({
      kind: 'series',
      metric: 'steps',
      label: 'Steps',
      unit: 'steps',
      start: '2026-11-25',
      end: '2026-11-27',
      usual: 8141,
      goal: 8000,
      points: [{ date: '2026-11-25', value: 5200 }, { date: '2026-11-27', value: 6100 }],
    });
    expect(readToolView('get_metric_series', { metric: 'steps', start_date: '2026-11-25', end_date: '2026-11-27', points: [] })).toEqual({ kind: 'unknown' });
  });

  it('reads sleep nights', () => {
    const view = readToolView('get_sleep_nights', {
      start_date: '2026-11-26',
      end_date: '2026-11-27',
      days: 2,
      unit: 'h',
      usual_hours: 7.3,
      goal_hours: 7.5,
      nights: [
        { date: '2026-11-26', hours: 6.6, deep: 1.1, rem: 1.4, light: 4.1, awake: 0.4, bedtime: '23:40', wake: '06:40' },
        { date: '2026-11-27', hours: 7.4, deep: 1.3, rem: 1.7, light: 4.4, awake: 0.3, bedtime: '23:05', wake: '06:50' },
      ],
    });
    expect(view).toMatchObject({ kind: 'sleep', usual: 7.3, goal: 7.5 });
    expect(view.kind === 'sleep' && view.nights[0]).toEqual({ date: '2026-11-26', hours: 6.6, deep: 1.1, rem: 1.4, light: 4.1, awake: 0.4 });
  });

  it('reads a summary, and a range with no readings', () => {
    const base = { metric: 'resting_hr', label: 'Resting heart rate', unit: 'bpm', start_date: '2026-11-21', end_date: '2026-11-27', days: 7 };
    expect(
      readToolView('summarize_metric', {
        ...base,
        days_with_data: 7,
        average: 61.3,
        lowest: { date: '2026-11-22', value: 60 },
        highest: { date: '2026-11-27', value: 62 },
        latest: { date: '2026-11-27', value: 62 },
        usual: 61,
        difference_from_usual: 0.3,
        percent_difference_from_usual: 0.5,
      }),
    ).toMatchObject({ kind: 'summary', average: 61.3, lowest: { date: '2026-11-22', value: 60 }, usual: 61, difference: 0.3 });
    expect(readToolView('summarize_metric', { ...base, days_with_data: 0, note: 'No readings in this range.' })).toEqual({ kind: 'no_readings', label: 'Resting heart rate' });
  });

  it('reads the overview', () => {
    const view = readToolView('get_health_overview', {
      as_of: '2026-11-27',
      window: { start_date: '2026-11-21', end_date: '2026-11-27', days: 7 },
      metrics: [
        { metric: 'sleep_hours', label: 'Sleep', unit: 'h', last_7_days_average: 7.3, usual: 7.3, difference_from_usual: 0, latest: { date: '2026-11-27', value: 7.4 } },
        { metric: 'steps', label: 'Steps', unit: 'steps', last_7_days_average: 5576, usual: 8141, difference_from_usual: -2565, latest: { date: '2026-11-27', value: 5900 } },
        { label: 'no metric key' },
      ],
      goals: {},
      doses_taken_last_7: 4,
    });
    expect(view).toMatchObject({ kind: 'overview', asOf: '2026-11-27', dosesTaken: 4 });
    expect(view.kind === 'overview' && view.rows.map((row) => row.metric)).toEqual(['sleep_hours', 'steps']);
  });

  it('reads a check and normalises what it does not recognise', () => {
    const view = readToolView('check_health_domain', {
      domain: 'sleep',
      label: 'Sleep',
      start_date: '2026-10-29',
      end_date: '2026-11-27',
      days: 30,
      needs_attention: 1,
      findings: [
        { id: 'sleep.short_stretch.2026-11-09', domain: 'sleep', severity: 'attention', title: '9 short nights in a row', summary: 'Sleep averaged 5.6 h.', start_date: '2026-11-09', end_date: '2026-11-17', metric: 'sleep_hours', evidence: {} },
        { severity: 'severe', title: 'Odd one', start_date: '2026-11-01', end_date: '2026-11-02', metric: 'mood' },
        { title: 'No dates' },
      ],
    });
    expect(view).toMatchObject({ kind: 'check', domain: 'sleep', label: 'Sleep', days: 30 });
    if (view.kind !== 'check') throw new Error('expected a check');
    expect(view.findings).toHaveLength(2);
    expect(view.findings[0]).toMatchObject({ severity: 'attention', metric: 'sleep_hours', start: '2026-11-09', end: '2026-11-17' });
    expect(view.findings[1]).toMatchObject({ severity: 'info', metric: null, summary: '' });
  });

  it('reads a comparison, with and without a correlation', () => {
    const base = { metric_a: 'sleep_hours', metric_b: 'resting_hr', lag_days: 1, start_date: '2026-10-29', end_date: '2026-11-27', days: 30, note: 'Correlation shows that two measures move together.' };
    expect(readToolView('compare_metrics', { ...base, paired_days: 29, correlation: -0.62, strength: 'strong', direction: 'move in opposite directions' })).toMatchObject({
      kind: 'compare',
      a: 'sleep_hours',
      b: 'resting_hr',
      lagDays: 1,
      pairedDays: 29,
      correlation: -0.62,
      direction: 'move in opposite directions',
    });
    expect(readToolView('compare_metrics', { ...base, paired_days: 4, correlation: null, strength: 'not enough paired days to say' })).toMatchObject({ correlation: null, direction: null });
  });

  it('reads the medication log', () => {
    expect(
      readToolView('get_medication_log', {
        medication: 'Morning blood pressure pill',
        schedule: 'Once daily',
        start_date: '2026-11-21',
        end_date: '2026-11-27',
        days: 7,
        doses_expected: 7,
        doses_taken: 4,
        adherence_percent: 57,
        missed_dates: ['2026-11-22', 'bad', '2026-11-25', '2026-11-26'],
      }),
    ).toEqual({ kind: 'medication', medication: 'Morning blood pressure pill', start: '2026-11-21', end: '2026-11-27', taken: 4, expected: 7, percent: 57, missed: ['2026-11-22', '2026-11-25', '2026-11-26'] });
  });

  it('reads the results of the tools that write', () => {
    expect(readToolView('set_week_plan', { status: 'saved', week_of: '2026-11-30', items_saved: 5 })).toEqual({ kind: 'plan_saved', items: 5, weekOf: '2026-11-30' });
    expect(readToolView('update_goal', { status: 'updated', goal: 'steps', previous: 8000, target: 8500, unit: 'steps', adjusted_by_user: true })).toEqual({
      kind: 'goal',
      status: 'updated',
      goal: 'steps',
      previous: 8000,
      target: 8500,
      unit: 'steps',
      adjustedByUser: true,
    });
    expect(readToolView('add_reminder', { status: 'added', reminder: { id: 'r-1', title: 'Take pill', time: '08:00', days: 'daily' }, note: 'Saved.' })).toEqual({
      kind: 'reminder',
      status: 'added',
      title: 'Take pill',
      time: '08:00',
      days: 'daily',
    });
  });

  it('fills a terse result from the arguments of the call', () => {
    const waiting = { status: 'awaiting_approval', note: 'The user has been asked to approve this change.' };
    expect(readToolView('update_goal', waiting, { goal: 'steps', target: 9000 })).toMatchObject({ kind: 'goal', status: 'awaiting_approval', goal: 'steps', target: 9000 });
    expect(readToolView('add_reminder', { status: 'declined', note: 'The user declined.' }, { title: 'Take pill', time: '08:00', days: 'daily' })).toEqual({
      kind: 'reminder',
      status: 'declined',
      title: 'Take pill',
      time: '08:00',
      days: 'daily',
    });
  });

  it('reads what the page itself answered for focus_chart', () => {
    expect(readToolView('focus_chart', { status: 'shown', metric: 'sleep_hours', start_date: '2026-11-09', end_date: '2026-11-17' })).toEqual({
      kind: 'focus',
      metric: 'sleep_hours',
      start: '2026-11-09',
      end: '2026-11-17',
    });
    expect(readToolView('focus_chart', { status: 'shown', metric: 'mood', start_date: '2026-11-09', end_date: '2026-11-17' })).toEqual({ kind: 'unknown' });
  });
});

describe('describeCall', () => {
  it('titles calls from their arguments', () => {
    expect(describeCall('get_metric_series', { metric: 'steps', days: 30 })).toBe('Steps · last 30 days');
    expect(describeCall('get_sleep_nights', { days: 7 })).toBe('Sleep by night · last 7 nights');
    expect(describeCall('check_health_domain', { domain: 'blood_pressure', days: 30 })).toBe('Blood pressure check · last 30 days');
    expect(describeCall('compare_metrics', { metric_a: 'sleep_hours', metric_b: 'resting_hr' })).toBe('Sleep compared with resting heart rate');
    expect(describeCall('update_goal', { goal: 'steps', target: 9000 })).toBe('Change the daily step goal');
    expect(describeCall('summarize_metric', { metric: 'hrv', start_date: '2026-11-21', end_date: '2026-11-27' })).toMatch(/^Summary of heart rate variability · .*21.*27/);
  });

  it('copes with arguments that are missing or still streaming', () => {
    expect(describeCall('get_metric_series', undefined)).toBe('A measure');
    expect(describeCall('check_health_domain', { domain: '__proto__' })).toBe('Health check');
    expect(describeCall('summarize_metric', { metric: 'hrv', start_date: 'soon' })).toBe('Summary of heart rate variability');
    expect(describeCall('some_new_tool', {})).toBe('some_new_tool');
  });
});

describe('measure helpers', () => {
  it('names measures and never reads inherited keys', () => {
    expect(metricName('bp_systolic')).toBe('Systolic blood pressure');
    expect(metricName('constructor')).toBe('A measure');
    expect(metricName(12)).toBe('A measure');
  });

  it('picks decimals and chart kinds', () => {
    expect(decimalsFor('sleep_hours')).toBe(1);
    expect(decimalsFor('steps')).toBe(0);
    expect(chartKindFor('steps')).toBe('bars');
    expect(chartKindFor('resting_hr')).toBe('line');
  });
});
