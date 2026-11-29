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
 * Tools the browser offers to the agent.
 *
 * AG-UI lets the frontend define tools and pass them with each run
 * (RunAgentInput.tools). When the agent calls one, the server does not run it:
 * the call arrives as TOOL_CALL_* events, the run ends, the page runs the tool
 * here, and the result goes back as a tool message on the next run.
 */
import type { Tool } from '@ag-ui/client';

import { isMetricKey, METRIC_KEYS, type MetricKey } from '../data/health';
import { isIsoDay } from '../lib/format';

export const FOCUS_CHART_TOOL_NAME = 'focus_chart';

export const FOCUS_CHART_TOOL: Tool = {
  name: FOCUS_CHART_TOOL_NAME,
  description:
    'Shows one measure on the main chart the user is looking at and highlights a date range, so the user can see what you are describing.',
  parameters: {
    type: 'object',
    properties: {
      metric: { type: 'string', enum: [...METRIC_KEYS], description: 'The measure to show.' },
      start_date: { type: 'string', description: 'First day to highlight, as YYYY-MM-DD.' },
      end_date: { type: 'string', description: 'Last day to highlight, as YYYY-MM-DD.' },
      label: { type: 'string', description: 'A few words naming what is highlighted, for example "Short nights".' },
    },
    required: ['metric', 'start_date', 'end_date'],
  },
};

export const FRONTEND_TOOLS: Tool[] = [FOCUS_CHART_TOOL];

export interface ChartFocus {
  metric: MetricKey;
  start: string;
  end: string;
  label: string;
  source: 'agent' | 'user';
}

export type FocusOutcome = { ok: true; focus: ChartFocus; result: Record<string, unknown> } | { ok: false; result: Record<string, unknown> };

/**
 * Checks the arguments the agent sent for focus_chart and turns them into a
 * chart focus. The arguments come from a model, so nothing is assumed about them.
 */
export function readFocusArgs(args: unknown, bounds: { start: string; end: string }): FocusOutcome {
  const fail = (error: string): FocusOutcome => ({ ok: false, result: { status: 'error', error } });
  if (typeof args !== 'object' || args === null || Array.isArray(args)) {
    return fail('Arguments must be an object.');
  }
  const { metric, start_date: start, end_date: end, label } = args as Record<string, unknown>;
  if (!isMetricKey(metric)) {
    return fail(`Unknown metric. Choose one of: ${METRIC_KEYS.join(', ')}.`);
  }
  if (!isIsoDay(start) || !isIsoDay(end)) {
    return fail('start_date and end_date must look like YYYY-MM-DD.');
  }
  if (end < start) {
    return fail('end_date must not be before start_date.');
  }
  if (end < bounds.start || start > bounds.end) {
    return fail(`No data in that range. Data covers ${bounds.start} to ${bounds.end}.`);
  }
  const clippedStart = start < bounds.start ? bounds.start : start;
  const clippedEnd = end > bounds.end ? bounds.end : end;
  const text = typeof label === 'string' ? label.replace(/\s+/g, ' ').trim().slice(0, 60) : '';
  return {
    ok: true,
    focus: { metric, start: clippedStart, end: clippedEnd, label: text, source: 'agent' },
    result: { status: 'shown', metric, start_date: clippedStart, end_date: clippedEnd },
  };
}
