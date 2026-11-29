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
 * The synthetic dataset as the page uses it, and the measures the page can chart.
 */
import type { IconName } from '../icons';
import { median } from '../lib/chart';
import { tokenHeaders } from '../lib/token';
import type { Goals } from '../state/sharedState';

export interface SleepNight {
  hours: number;
  deep: number;
  rem: number;
  light: number;
  awake: number;
  bedtime: string;
  wake: string;
}

export interface Day {
  date: string;
  steps: number;
  active_minutes: number;
  resting_hr: number;
  hrv_ms: number;
  sleep: SleepNight;
  spo2: number;
  weight_kg: number;
  bp: { systolic: number; diastolic: number } | null;
  mood: number;
  energy: number;
  workout: { type: string; minutes: number } | null;
  medication_taken: boolean;
}

export interface HealthMeta {
  synthetic: true;
  notice: string;
  start_date: string;
  end_date: string;
  days: number;
  persona: { name: string; age: number; note: string };
  goals: Goals;
  medication: { id: string; name: string; schedule: string };
}

export interface HealthData {
  meta: HealthMeta;
  days: Day[];
}

export type Domain = 'sleep' | 'heart' | 'activity' | 'blood_pressure';

export const METRIC_KEYS = ['sleep_hours', 'resting_hr', 'hrv', 'steps', 'bp_systolic', 'spo2', 'weight'] as const;
export type MetricKey = (typeof METRIC_KEYS)[number];

export interface MetricInfo {
  key: MetricKey;
  label: string;
  unit: string;
  decimals: number;
  icon: IconName;
  domain: Domain | null;
  chart: 'line' | 'bars';
  goal?: keyof Goals;
  /** Said next to the chart title when the label alone would mislead. */
  note?: string;
  value: (day: Day) => number | null;
}

export const METRICS: Record<MetricKey, MetricInfo> = {
  sleep_hours: { key: 'sleep_hours', label: 'Sleep', unit: 'h', decimals: 1, icon: 'bedtime', domain: 'sleep', chart: 'bars', goal: 'sleep_hours', value: (d) => d.sleep.hours },
  resting_hr: { key: 'resting_hr', label: 'Resting heart rate', unit: 'bpm', decimals: 0, icon: 'monitor_heart', domain: 'heart', chart: 'line', value: (d) => d.resting_hr },
  hrv: { key: 'hrv', label: 'Heart rate variability', unit: 'ms', decimals: 0, icon: 'vital_signs', domain: 'heart', chart: 'line', value: (d) => d.hrv_ms },
  steps: { key: 'steps', label: 'Steps', unit: 'steps', decimals: 0, icon: 'directions_walk', domain: 'activity', chart: 'bars', goal: 'steps', value: (d) => d.steps },
  bp_systolic: { key: 'bp_systolic', label: 'Blood pressure', unit: 'mmHg', decimals: 0, icon: 'blood_pressure', domain: 'blood_pressure', chart: 'line', note: 'Systolic, the upper number', value: (d) => d.bp?.systolic ?? null },
  spo2: { key: 'spo2', label: 'Blood oxygen', unit: '%', decimals: 0, icon: 'spo2', domain: 'heart', chart: 'line', value: (d) => d.spo2 },
  weight: { key: 'weight', label: 'Weight', unit: 'kg', decimals: 1, icon: 'monitor_weight', domain: null, chart: 'line', value: (d) => d.weight_kg },
};

/** The measures listed in the vitals panel, in order. */
export const VITAL_ROWS: MetricKey[] = ['sleep_hours', 'resting_hr', 'hrv', 'steps', 'bp_systolic', 'spo2'];

export function isMetricKey(value: unknown): value is MetricKey {
  return typeof value === 'string' && (METRIC_KEYS as readonly string[]).includes(value);
}

export interface SeriesPoint {
  date: string;
  value: number | null;
}

export function metricSeries(days: Day[], key: MetricKey): SeriesPoint[] {
  const read = METRICS[key].value;
  return days.map((day) => ({ date: day.date, value: read(day) }));
}

/** A person's usual level for a measure: the median of all their readings. */
export function usualLevel(days: Day[], key: MetricKey): number | null {
  const read = METRICS[key].value;
  return median(days.map(read).filter((v): v is number => v !== null));
}

/** The most recent day that has a reading for this measure. */
export function latestReading(days: Day[], key: MetricKey): { day: Day; value: number } | null {
  const read = METRICS[key].value;
  for (let i = days.length - 1; i >= 0; i -= 1) {
    const value = read(days[i]);
    if (value !== null) {
      return { day: days[i], value };
    }
  }
  return null;
}

export class AccessError extends Error {}

/** Loads the dataset from the server. Throws AccessError when the token is rejected. */
export async function fetchHealthData(token: string, signal?: AbortSignal): Promise<HealthData> {
  const response = await fetch('/api/health', { headers: tokenHeaders(token), signal, cache: 'no-store' });
  if (response.status === 401) {
    throw new AccessError('The access token was not accepted.');
  }
  if (!response.ok) {
    throw new Error(`The server answered ${response.status}.`);
  }
  const data = (await response.json()) as HealthData;
  if (data?.meta?.synthetic !== true || !Array.isArray(data.days) || data.days.length === 0) {
    throw new Error('The server sent data this page does not recognise.');
  }
  return data;
}
