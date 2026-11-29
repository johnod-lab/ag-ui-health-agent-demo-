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

import type { ChartFocus } from '../agent/frontendTools';
import { METRICS, metricSeries, usualLevel, type Day, type MetricKey } from '../data/health';
import { formatDayRange } from '../lib/format';
import type { Goals } from '../state/sharedState';
import { Icon } from './Icon';
import { ChartLegend, TimeChart } from './TimeChart';

export type ChartRange = 30 | 90;
const RANGES: ChartRange[] = [30, 90];

interface FocusChartProps {
  days: Day[];
  metric: MetricKey;
  goals: Goals;
  range: ChartRange;
  highlight: ChartFocus | null;
  onRangeChange: (range: ChartRange) => void;
  onClearHighlight: () => void;
}

/**
 * The main chart. The user picks what it shows from the vitals list; the agent
 * can also point it at a measure and a date range, through the focus_chart tool
 * that the page offers.
 */
export function FocusChart({ days, metric, goals, range, highlight, onRangeChange, onClearHighlight }: FocusChartProps) {
  const info = METRICS[metric];
  const points = metricSeries(days.slice(-range), metric);
  const usual = usualLevel(days, metric);
  const goal = info.goal ? goals[info.goal] : null;
  const band = highlight && highlight.metric === metric ? { start: highlight.start, end: highlight.end, label: highlight.label } : null;

  return (
    <section className="card focus" aria-labelledby="focus-chart-title">
      <header className="card__head">
        <span className="badge-icon">
          <Icon name={info.icon} />
        </span>
        <h2 id="focus-chart-title" className="card__title">
          {info.label}
          {info.note && <span className="card__note"> · {info.note}</span>}
        </h2>
        <div className="segmented" role="group" aria-label="Period shown">
          {RANGES.map((option) => (
            <button key={option} type="button" id={`chart-range-${option}-button`} className="segmented__option" aria-pressed={range === option} onClick={() => onRangeChange(option)}>
              {option} days
            </button>
          ))}
        </div>
      </header>
      <TimeChart points={points} kind={info.chart} label={info.label} unit={info.unit} decimals={info.decimals} usual={usual} goal={goal} band={band} interactive />
      <ChartLegend usual={usual} goal={goal} unit={info.unit} decimals={info.decimals} />
      {band && highlight && (
        <div className="focus__highlight">
          <span className="legend__swatch legend__swatch--band" aria-hidden="true" />
          <p className="focus__highlight-text">
            <strong>{highlight.label || 'Highlighted'}</strong>
            <span className="focus__highlight-detail">
              {formatDayRange(band.start, band.end)}
              {highlight.source === 'agent' && ' · shown by the agent'}
            </span>
          </p>
          <button type="button" id="chart-highlight-clear-button" className="btn btn--small" onClick={onClearHighlight}>
            Clear
          </button>
          {highlight.source === 'agent' && <span className="ptag focus__highlight-tag">frontend tool</span>}
        </div>
      )}
    </section>
  );
}
