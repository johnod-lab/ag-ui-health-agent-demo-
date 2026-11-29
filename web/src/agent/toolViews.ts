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
 * Reads the results of the agent's tools into shapes the tool cards can draw.
 *
 * A tool result is text produced by a server and passed through a model run, so
 * nothing is assumed about it: each reader checks what it needs and gives up
 * (kind "unknown") when the result does not look right. The card then falls
 * back to showing the raw JSON.
 */
import { isMetricKey, type MetricKey } from '../data/health';
import { formatDayRange, isIsoDay } from '../lib/format';
import { list, num, rec, str, type Rec } from '../lib/read';
import { readSeverity, type Severity } from './alerts';

const METRIC_NAMES: Record<string, string> = {
  steps: 'Steps',
  active_minutes: 'Active minutes',
  resting_hr: 'Resting heart rate',
  hrv: 'Heart rate variability',
  sleep_hours: 'Sleep',
  deep_sleep_hours: 'Deep sleep',
  rem_sleep_hours: 'REM sleep',
  spo2: 'Blood oxygen',
  weight: 'Weight',
  bp_systolic: 'Systolic blood pressure',
  bp_diastolic: 'Diastolic blood pressure',
  mood: 'Mood',
  energy: 'Energy',
};

const DOMAIN_NAMES: Record<string, string> = { sleep: 'Sleep', heart: 'Heart', activity: 'Activity', blood_pressure: 'Blood pressure' };

const GOAL_NAMES: Record<string, string> = { steps: 'daily step goal', sleep_hours: 'nightly sleep goal', active_minutes: 'daily active minutes goal' };

const ONE_DECIMAL: ReadonlySet<string> = new Set(['sleep_hours', 'deep_sleep_hours', 'rem_sleep_hours', 'weight']);
const DRAWN_AS_BARS: ReadonlySet<string> = new Set(['steps', 'active_minutes', 'sleep_hours', 'deep_sleep_hours', 'rem_sleep_hours']);

function lookup(names: Record<string, string>, key: unknown): string | null {
  return typeof key === 'string' && Object.hasOwn(names, key) ? names[key] : null;
}

export function metricName(key: unknown): string {
  return lookup(METRIC_NAMES, key) ?? 'A measure';
}

export function domainName(key: unknown): string {
  return lookup(DOMAIN_NAMES, key) ?? 'Health';
}

export function goalName(key: unknown): string {
  return lookup(GOAL_NAMES, key) ?? 'goal';
}

/** How many decimal places a measure is shown with. */
export function decimalsFor(metric: string): number {
  return ONE_DECIMAL.has(metric) ? 1 : 0;
}

/** Totals per day read best as bars; levels read best as a line. */
export function chartKindFor(metric: string): 'bars' | 'line' {
  return DRAWN_AS_BARS.has(metric) ? 'bars' : 'line';
}

export interface DatedValue {
  date: string;
  value: number;
}

export interface SleepNightView {
  date: string;
  hours: number;
  deep: number;
  rem: number;
  light: number;
  awake: number;
}

export interface OverviewRow {
  metric: string;
  label: string;
  unit: string;
  average: number;
  usual: number | null;
  difference: number | null;
}

export interface FindingView {
  id: string;
  severity: Severity;
  title: string;
  summary: string;
  start: string;
  end: string;
  metric: MetricKey | null;
}

export type ToolView =
  | { kind: 'error'; message: string }
  | { kind: 'series'; metric: string; label: string; unit: string; start: string; end: string; usual: number | null; goal: number | null; points: DatedValue[] }
  | { kind: 'sleep'; start: string; end: string; usual: number | null; goal: number | null; nights: SleepNightView[] }
  | {
      kind: 'summary';
      metric: string;
      label: string;
      unit: string;
      start: string;
      end: string;
      average: number;
      lowest: DatedValue;
      highest: DatedValue;
      latest: DatedValue;
      usual: number | null;
      difference: number | null;
    }
  | { kind: 'no_readings'; label: string }
  | { kind: 'overview'; asOf: string; rows: OverviewRow[]; dosesTaken: number | null }
  | { kind: 'check'; domain: string; label: string; days: number | null; findings: FindingView[] }
  | { kind: 'compare'; a: string; b: string; lagDays: number; pairedDays: number; correlation: number | null; strength: string; direction: string | null; note: string }
  | { kind: 'medication'; medication: string; start: string; end: string; taken: number; expected: number; percent: number | null; missed: string[] }
  | { kind: 'plan_saved'; items: number; weekOf: string | null }
  | { kind: 'goal'; status: 'updated' | 'declined' | 'unchanged' | 'awaiting_approval'; goal: string; previous: number | null; target: number | null; unit: string; adjustedByUser: boolean }
  | { kind: 'reminder'; status: 'added' | 'declined' | 'awaiting_approval'; title: string | null; time: string | null; days: string | null }
  | { kind: 'focus'; metric: MetricKey; start: string; end: string }
  | { kind: 'unknown' };

const UNKNOWN: ToolView = { kind: 'unknown' };

function dated(value: unknown, key = 'value'): DatedValue | null {
  const raw = rec(value);
  const amount = num(raw?.[key]);
  return raw && isIsoDay(raw.date) && amount !== null ? { date: raw.date, value: amount } : null;
}

function window(raw: Rec): { start: string; end: string } | null {
  return isIsoDay(raw.start_date) && isIsoDay(raw.end_date) ? { start: raw.start_date, end: raw.end_date } : null;
}

function readSeries(raw: Rec): ToolView {
  const span = window(raw);
  const points = list(raw.points)
    .map((point) => dated(point))
    .filter((point): point is DatedValue => point !== null);
  const metric = str(raw.metric);
  if (!span || !metric || points.length === 0) {
    return UNKNOWN;
  }
  return { kind: 'series', metric, label: str(raw.label) ?? metricName(metric), unit: str(raw.unit) ?? '', ...span, usual: num(raw.usual), goal: num(raw.goal), points };
}

function readSleep(raw: Rec): ToolView {
  const span = window(raw);
  const nights: SleepNightView[] = [];
  for (const item of list(raw.nights)) {
    const night = rec(item);
    const hours = num(night?.hours);
    if (night && isIsoDay(night.date) && hours !== null) {
      nights.push({ date: night.date, hours, deep: num(night.deep) ?? 0, rem: num(night.rem) ?? 0, light: num(night.light) ?? 0, awake: num(night.awake) ?? 0 });
    }
  }
  if (!span || nights.length === 0) {
    return UNKNOWN;
  }
  return { kind: 'sleep', ...span, usual: num(raw.usual_hours), goal: num(raw.goal_hours), nights };
}

function readSummary(raw: Rec): ToolView {
  const span = window(raw);
  const metric = str(raw.metric);
  const label = str(raw.label) ?? metricName(metric);
  if (!span || !metric) {
    return UNKNOWN;
  }
  const average = num(raw.average);
  const lowest = dated(raw.lowest);
  const highest = dated(raw.highest);
  const latest = dated(raw.latest);
  if (average === null || !lowest || !highest || !latest) {
    return num(raw.days_with_data) === 0 ? { kind: 'no_readings', label } : UNKNOWN;
  }
  return { kind: 'summary', metric, label, unit: str(raw.unit) ?? '', ...span, average, lowest, highest, latest, usual: num(raw.usual), difference: num(raw.difference_from_usual) };
}

function readOverview(raw: Rec): ToolView {
  const rows: OverviewRow[] = [];
  for (const item of list(raw.metrics)) {
    const row = rec(item);
    const metric = str(row?.metric);
    const average = num(row?.last_7_days_average);
    if (row && metric && average !== null) {
      rows.push({ metric, label: str(row.label) ?? metricName(metric), unit: str(row.unit) ?? '', average, usual: num(row.usual), difference: num(row.difference_from_usual) });
    }
  }
  if (!isIsoDay(raw.as_of) || rows.length === 0) {
    return UNKNOWN;
  }
  return { kind: 'overview', asOf: raw.as_of, rows, dosesTaken: num(raw.doses_taken_last_7) };
}

function readCheck(raw: Rec): ToolView {
  const domain = str(raw.domain);
  if (!domain || !Array.isArray(raw.findings)) {
    return UNKNOWN;
  }
  const findings: FindingView[] = [];
  for (const item of raw.findings) {
    const finding = rec(item);
    const title = str(finding?.title);
    if (finding && title && isIsoDay(finding.start_date) && isIsoDay(finding.end_date)) {
      findings.push({
        id: str(finding.id) ?? `${domain}.${finding.start_date}.${findings.length}`,
        severity: readSeverity(finding.severity),
        title,
        summary: str(finding.summary) ?? '',
        start: finding.start_date,
        end: finding.end_date,
        metric: isMetricKey(finding.metric) ? finding.metric : null,
      });
    }
  }
  return { kind: 'check', domain, label: str(raw.label) ?? domainName(domain), days: num(raw.days), findings };
}

function readCompare(raw: Rec): ToolView {
  const a = str(raw.metric_a);
  const b = str(raw.metric_b);
  const strength = str(raw.strength);
  if (!a || !b || !strength) {
    return UNKNOWN;
  }
  return {
    kind: 'compare',
    a,
    b,
    lagDays: num(raw.lag_days) ?? 0,
    pairedDays: num(raw.paired_days) ?? 0,
    correlation: num(raw.correlation),
    strength,
    direction: str(raw.direction),
    note: str(raw.note) ?? '',
  };
}

function readMedication(raw: Rec): ToolView {
  const span = window(raw);
  const taken = num(raw.doses_taken);
  const expected = num(raw.doses_expected);
  if (!span || taken === null || expected === null) {
    return UNKNOWN;
  }
  return {
    kind: 'medication',
    medication: str(raw.medication) ?? 'Medication',
    ...span,
    taken,
    expected,
    percent: num(raw.adherence_percent),
    missed: list(raw.missed_dates).filter(isIsoDay),
  };
}

function readGoal(raw: Rec, args: unknown): ToolView {
  const status = raw.status;
  if (status !== 'updated' && status !== 'declined' && status !== 'unchanged' && status !== 'awaiting_approval') {
    return UNKNOWN;
  }
  const asked = rec(args);
  return {
    kind: 'goal',
    status,
    goal: str(raw.goal) ?? str(asked?.goal) ?? '',
    previous: num(raw.previous),
    target: num(raw.target) ?? num(asked?.target),
    unit: str(raw.unit) ?? '',
    adjustedByUser: raw.adjusted_by_user === true,
  };
}

function readReminder(raw: Rec, args: unknown): ToolView {
  const status = raw.status;
  if (status !== 'added' && status !== 'declined' && status !== 'awaiting_approval') {
    return UNKNOWN;
  }
  const saved = rec(raw.reminder) ?? rec(args);
  return { kind: 'reminder', status, title: str(saved?.title), time: str(saved?.time), days: str(saved?.days) };
}

function readFocus(raw: Rec): ToolView {
  if (raw.status !== 'shown' || !isMetricKey(raw.metric) || !isIsoDay(raw.start_date) || !isIsoDay(raw.end_date)) {
    return UNKNOWN;
  }
  return { kind: 'focus', metric: raw.metric, start: raw.start_date, end: raw.end_date };
}

/** Reads one tool's result. `args` are the arguments of the call, used to fill gaps in terse results. */
export function readToolView(name: string, result: unknown, args?: unknown): ToolView {
  const raw = rec(result);
  if (!raw) {
    return UNKNOWN;
  }
  if (raw.status === 'error' && typeof raw.error === 'string') {
    return { kind: 'error', message: raw.error.slice(0, 400) };
  }
  switch (name) {
    case 'get_metric_series':
      return readSeries(raw);
    case 'get_sleep_nights':
      return readSleep(raw);
    case 'summarize_metric':
      return readSummary(raw);
    case 'get_health_overview':
      return readOverview(raw);
    case 'check_health_domain':
      return readCheck(raw);
    case 'compare_metrics':
      return readCompare(raw);
    case 'get_medication_log':
      return readMedication(raw);
    case 'set_week_plan': {
      const items = num(raw.items_saved);
      return raw.status === 'saved' && items !== null ? { kind: 'plan_saved', items, weekOf: isIsoDay(raw.week_of) ? raw.week_of : null } : UNKNOWN;
    }
    case 'update_goal':
      return readGoal(raw, args);
    case 'add_reminder':
      return readReminder(raw, args);
    case 'focus_chart':
      return readFocus(raw);
    default:
      return UNKNOWN;
  }
}

function lastDays(args: Rec | null, unit: string): string {
  const days = num(args?.days);
  return days === null ? '' : ` · last ${days} ${unit}`;
}

/** A short title for a tool call, built from its name and arguments. */
export function describeCall(name: string, args: unknown): string {
  const a = rec(args);
  switch (name) {
    case 'get_health_overview':
      return 'Overview of the last 7 days';
    case 'get_metric_series':
      return `${metricName(a?.metric)}${lastDays(a, 'days')}`;
    case 'get_sleep_nights':
      return `Sleep by night${lastDays(a, 'nights')}`;
    case 'summarize_metric':
      return isIsoDay(a?.start_date) && isIsoDay(a?.end_date)
        ? `Summary of ${metricName(a?.metric).toLowerCase()} · ${formatDayRange(a.start_date, a.end_date)}`
        : `Summary of ${metricName(a?.metric).toLowerCase()}`;
    case 'check_health_domain':
      return `${domainName(a?.domain)} check${lastDays(a, 'days')}`;
    case 'compare_metrics':
      return `${metricName(a?.metric_a)} compared with ${metricName(a?.metric_b).toLowerCase()}`;
    case 'get_medication_log':
      return `Medication log${lastDays(a, 'days')}`;
    case 'set_week_plan':
      return 'Plan for next week';
    case 'update_goal':
      return `Change the ${goalName(a?.goal)}`;
    case 'add_reminder':
      return 'Add a reminder';
    case 'focus_chart':
      return 'Highlight on the chart';
    case 'unannounced_call':
      return 'A result without its call';
    default:
      return name;
  }
}
