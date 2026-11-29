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

import { mergeAlert, readAlert, readSeverity, type HealthAlert } from './alerts';

const SLEEP = {
  id: 'sleep.short_stretch.2026-11-09',
  domain: 'sleep',
  severity: 'attention',
  title: '9 short nights in a row',
  summary: 'Sleep averaged 5.6 h a night over 9 nights, against a usual 7.3 h.',
  start_date: '2026-11-09',
  end_date: '2026-11-17',
  metric: 'sleep_hours',
};

describe('readAlert', () => {
  it('reads the value of a health.alert event', () => {
    expect(readAlert(SLEEP)).toEqual({
      id: 'sleep.short_stretch.2026-11-09',
      domain: 'sleep',
      severity: 'attention',
      title: '9 short nights in a row',
      summary: 'Sleep averaged 5.6 h a night over 9 nights, against a usual 7.3 h.',
      start: '2026-11-09',
      end: '2026-11-17',
      metric: 'sleep_hours',
    });
  });

  it('keeps an alert whose measure the page cannot chart, without a measure', () => {
    expect(readAlert({ ...SLEEP, metric: 'mood' })?.metric).toBeNull();
  });

  it.each([null, 'text', [], {}, { ...SLEEP, id: 7 }, { ...SLEEP, title: undefined }, { ...SLEEP, start_date: 'Nov 9' }, { ...SLEEP, end_date: '2026-13-40' }])(
    'rejects %j',
    (value) => {
      expect(readAlert(value)).toBeNull();
    },
  );

  it('bounds the length of text it will show', () => {
    const alert = readAlert({ ...SLEEP, title: 'x'.repeat(500), summary: 'y'.repeat(900) });
    expect(alert?.title).toHaveLength(120);
    expect(alert?.summary).toHaveLength(300);
  });
});

describe('readSeverity', () => {
  it('falls back to info for anything it does not know', () => {
    expect(readSeverity('attention')).toBe('attention');
    expect(readSeverity('watch')).toBe('watch');
    expect(readSeverity('critical')).toBe('info');
    expect(readSeverity(undefined)).toBe('info');
  });
});

describe('mergeAlert', () => {
  const alert = (id: string, severity: HealthAlert['severity'], start: string): HealthAlert => ({
    id,
    domain: 'd',
    severity,
    title: id,
    summary: '',
    start,
    end: start,
    metric: null,
  });

  it('reports whether the alert is new', () => {
    const first = mergeAlert([], alert('a', 'watch', '2026-11-01'));
    expect(first.added).toBe(true);
    const again = mergeAlert(first.alerts, { ...alert('a', 'watch', '2026-11-01'), title: 'updated' });
    expect(again.added).toBe(false);
    expect(again.alerts).toHaveLength(1);
    expect(again.alerts[0].title).toBe('updated');
  });

  it('orders by severity, then by the most recent start', () => {
    let alerts: HealthAlert[] = [];
    for (const next of [alert('old-watch', 'watch', '2026-10-01'), alert('attention', 'attention', '2026-09-01'), alert('new-watch', 'watch', '2026-11-20')]) {
      alerts = mergeAlert(alerts, next).alerts;
    }
    expect(alerts.map((a) => a.id)).toEqual(['attention', 'new-watch', 'old-watch']);
  });
});
