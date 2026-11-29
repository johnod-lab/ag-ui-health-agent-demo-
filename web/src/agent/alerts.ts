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
 * Alerts the agent raises while it checks the data.
 *
 * They arrive as AG-UI CUSTOM events named "health.alert": an application-defined
 * event that sits outside the conversation. The page keeps them in a list and
 * shows a notification when new ones come in.
 */
import { isMetricKey, type MetricKey } from '../data/health';
import { isIsoDay } from '../lib/format';
import { rec, str } from '../lib/read';

export const ALERT_EVENT = 'health.alert';

export type Severity = 'attention' | 'watch' | 'info';

export interface HealthAlert {
  id: string;
  domain: string;
  severity: Severity;
  title: string;
  summary: string;
  start: string;
  end: string;
  metric: MetricKey | null;
}

/** How far a finding sits from the person's own usual level. Not a clinical grading. */
export const SEVERITY_LABEL: Record<Severity, string> = {
  attention: 'Needs attention',
  watch: 'Worth watching',
  info: 'In the usual range',
};

const SEVERITY_ORDER: Record<Severity, number> = { attention: 0, watch: 1, info: 2 };

export function readSeverity(value: unknown): Severity {
  return value === 'attention' || value === 'watch' ? value : 'info';
}

/** Reads the value of a "health.alert" event. Returns null when it is not a usable alert. */
export function readAlert(value: unknown): HealthAlert | null {
  const raw = rec(value);
  const id = str(raw?.id);
  const title = str(raw?.title);
  if (!raw || !id || !title || !isIsoDay(raw.start_date) || !isIsoDay(raw.end_date)) {
    return null;
  }
  return {
    id: id.slice(0, 120),
    domain: (str(raw.domain) ?? '').slice(0, 40),
    severity: readSeverity(raw.severity),
    title: title.slice(0, 120),
    summary: (str(raw.summary) ?? '').slice(0, 300),
    start: raw.start_date,
    end: raw.end_date,
    metric: isMetricKey(raw.metric) ? raw.metric : null,
  };
}

/** Adds or refreshes an alert. The list is kept most serious first, then most recent first. */
export function mergeAlert(current: HealthAlert[], incoming: HealthAlert): { alerts: HealthAlert[]; added: boolean } {
  const added = !current.some((alert) => alert.id === incoming.id);
  const alerts = [...current.filter((alert) => alert.id !== incoming.id), incoming].sort(
    (a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] || b.start.localeCompare(a.start),
  );
  return { alerts, added };
}
