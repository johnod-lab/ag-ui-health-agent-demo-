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
 * How each tool's result is drawn inside its card.
 */
import type { ReactNode } from 'react';

import type { ChartFocus } from '../agent/frontendTools';
import { SEVERITY_LABEL } from '../agent/alerts';
import { chartKindFor, decimalsFor, goalName, metricName, type FindingView, type SleepNightView, type ToolView } from '../agent/toolViews';
import { isMetricKey, METRICS } from '../data/health';
import { scaleLinear, ticks } from '../lib/chart';
import { addDays, formatDay, formatDayRange, formatLongDate, formatNumber, formatSigned, formatTimeOfDay, formatWithUnit } from '../lib/format';
import { Icon } from './Icon';
import { ChartLegend, TimeChart } from './TimeChart';

type View<K extends ToolView['kind']> = Extract<ToolView, { kind: K }>;

interface FigureProps {
  view: ToolView;
  /** True while the run that will deliver the final result is still going. */
  running: boolean;
  onShowOnChart: (focus: ChartFocus) => void;
}

const REPEAT_LABELS: Record<string, string> = { daily: 'every day', weekdays: 'on weekdays', weekends: 'at weekends' };
const GOAL_UNITS: Record<string, string> = { steps: 'steps a day', hours: 'hours a night', minutes: 'minutes a day' };

function ShowOnChartButton({ id, focus, onShowOnChart }: { id: string; focus: ChartFocus; onShowOnChart: (focus: ChartFocus) => void }) {
  return (
    <button type="button" id={id} className="btn btn--small" onClick={() => onShowOnChart(focus)}>
      <Icon name="visibility" />
      Show on chart
    </button>
  );
}

function SeriesFigure({ view, onShowOnChart }: { view: View<'series'>; onShowOnChart: FigureProps['onShowOnChart'] }) {
  const decimals = decimalsFor(view.metric);
  const byDate = new Map(view.points.map((point) => [point.date, point.value]));
  // Fill days without a reading with null so the time axis stays even.
  const points = [];
  for (let date = view.start, guard = 0; date <= view.end && guard < 120; date = addDays(date, 1), guard += 1) {
    points.push({ date, value: byDate.get(date) ?? null });
  }
  const average = view.points.reduce((sum, point) => sum + point.value, 0) / view.points.length;
  return (
    <figure className="figure">
      <TimeChart points={points} kind={chartKindFor(view.metric)} label={view.label} unit={view.unit} decimals={decimals} usual={view.usual} goal={view.goal} compact />
      <figcaption className="figure__caption">
        <span>
          {formatDayRange(view.start, view.end)} · average {formatWithUnit(average, Math.max(decimals, 1), view.unit)}
        </span>
        <ChartLegend usual={view.usual} goal={view.goal} unit={view.unit} decimals={decimals} />
        {isMetricKey(view.metric) && (
          <ShowOnChartButton id={`series-${view.metric}-${view.start}-show-button`} focus={{ metric: view.metric, start: view.start, end: view.end, label: '', source: 'user' }} onShowOnChart={onShowOnChart} />
        )}
      </figcaption>
    </figure>
  );
}

const STAGES: Array<{ key: keyof Omit<SleepNightView, 'date' | 'hours'>; label: string }> = [
  { key: 'deep', label: 'Deep' },
  { key: 'rem', label: 'REM' },
  { key: 'light', label: 'Light' },
  { key: 'awake', label: 'Awake' },
];

function SleepFigure({ view, onShowOnChart }: { view: View<'sleep'>; onShowOnChart: FigureProps['onShowOnChart'] }) {
  const width = 400;
  const height = 132;
  const margin = { top: 8, right: 10, bottom: 20, left: 30 };
  const nights = view.nights;
  const tallest = Math.max(...nights.map((night) => night.deep + night.rem + night.light + night.awake), view.goal ?? 0);
  const top = tallest * 1.06;
  const y = scaleLinear([0, top], [height - margin.bottom, margin.top]);
  const step = (width - margin.left - margin.right) / nights.length;
  const barWidth = Math.min(26, Math.max(2, step * 0.7));
  const shortest = nights.reduce((a, b) => (b.hours < a.hours ? b : a));
  const longest = nights.reduce((a, b) => (b.hours > a.hours ? b : a));
  const last = nights.length - 1;
  const labelled = nights.length < 8 ? nights.map((_, index) => index) : [0, Math.round(last / 2), last];
  const summary = `Sleep stages for ${formatNumber(nights.length)} nights, ${formatDayRange(view.start, view.end)}. Shortest night ${formatWithUnit(shortest.hours, 1, 'h')} on ${formatDay(shortest.date)}, longest ${formatWithUnit(longest.hours, 1, 'h')} on ${formatDay(longest.date)}.`;

  return (
    <figure className="figure">
      <div className="chart chart--compact">
        <svg className="chart__svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={summary}>
          {ticks(0, top, 3).map((tick) => (
            <g key={tick}>
              <line className="chart__grid" x1={margin.left} x2={width - margin.right} y1={y(tick)} y2={y(tick)} />
              <text className="chart__tick" x={margin.left - 6} y={y(tick)} dy="0.32em" textAnchor="end">
                {formatNumber(tick)}
              </text>
            </g>
          ))}
          {nights.map((night, index) => {
            const x = margin.left + step * (index + 0.5) - barWidth / 2;
            let from = 0;
            return (
              <g key={night.date}>
                {STAGES.map((stage) => {
                  const amount = night[stage.key];
                  const base = y(from);
                  from += amount;
                  const edge = y(from);
                  return amount > 0 ? <rect key={stage.key} className={`stage stage--${stage.key}`} x={x} y={edge} width={barWidth} height={Math.max(0, base - edge)} /> : null;
                })}
              </g>
            );
          })}
          {view.goal !== null && <line className="chart__goal" x1={margin.left} x2={width - margin.right} y1={y(view.goal)} y2={y(view.goal)} />}
          {labelled.map((index) => (
            <text key={index} className="chart__tick" x={margin.left + step * (index + 0.5)} y={height - 5} textAnchor="middle">
              {formatDay(nights[index].date)}
            </text>
          ))}
        </svg>
      </div>
      <figcaption className="figure__caption">
        <ul className="legend list-reset">
          {STAGES.map((stage) => (
            <li key={stage.key} className="legend__item">
              <span className={`legend__swatch stage--${stage.key}`} aria-hidden="true" />
              {stage.label}
            </li>
          ))}
          {view.goal !== null && (
            <li className="legend__item">
              <span className="legend__swatch legend__swatch--goal" aria-hidden="true" />
              Goal {formatWithUnit(view.goal, 1, 'h')}
            </li>
          )}
        </ul>
        <span>
          Shortest {formatWithUnit(shortest.hours, 1, 'h')} on {formatDay(shortest.date)} · longest {formatWithUnit(longest.hours, 1, 'h')} on {formatDay(longest.date)}
        </span>
        <ShowOnChartButton id={`sleep-${view.start}-show-button`} focus={{ metric: 'sleep_hours', start: view.start, end: view.end, label: '', source: 'user' }} onShowOnChart={onShowOnChart} />
      </figcaption>
    </figure>
  );
}

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="stat">
      <dt className="stat__label">{label}</dt>
      <dd className="stat__value">
        {value}
        {note && <span className="stat__note">{note}</span>}
      </dd>
    </div>
  );
}

function SummaryFigure({ view }: { view: View<'summary'> }) {
  const decimals = decimalsFor(view.metric);
  const precise = Math.max(decimals, 1);
  return (
    <dl className="stats">
      <Stat label="Average" value={formatWithUnit(view.average, precise, view.unit)} note={view.difference === null ? undefined : `${formatSigned(view.difference, precise)} vs usual`} />
      <Stat label="Lowest" value={formatWithUnit(view.lowest.value, decimals, view.unit)} note={formatDay(view.lowest.date)} />
      <Stat label="Highest" value={formatWithUnit(view.highest.value, decimals, view.unit)} note={formatDay(view.highest.date)} />
      {view.usual !== null && <Stat label="Your usual" value={formatWithUnit(view.usual, precise, view.unit)} />}
    </dl>
  );
}

function OverviewFigure({ view }: { view: View<'overview'> }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <caption className="visually-hidden">The last 7 days against your usual levels, as of {formatLongDate(view.asOf)}</caption>
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col" className="table__num">
              Last 7 days
            </th>
            <th scope="col" className="table__num">
              Your usual
            </th>
            <th scope="col" className="table__num">
              Difference
            </th>
          </tr>
        </thead>
        <tbody>
          {view.rows.map((row) => {
            const decimals = Math.max(decimalsFor(row.metric), row.metric === 'steps' || row.metric === 'active_minutes' ? 0 : 1);
            return (
              <tr key={row.metric}>
                <th scope="row">{row.label}</th>
                <td className="table__num">{formatWithUnit(row.average, decimals, row.unit)}</td>
                <td className="table__num">{row.usual === null ? '–' : formatNumber(row.usual, decimals)}</td>
                <td className="table__num">{row.difference === null ? '–' : formatSigned(row.difference, decimals)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {view.dosesTaken !== null && <p className="figure__note">Doses taken in the last 7 days: {formatNumber(view.dosesTaken)} of 7</p>}
    </div>
  );
}

function Finding({ finding, onShowOnChart }: { finding: FindingView; onShowOnChart: FigureProps['onShowOnChart'] }) {
  return (
    <li className={`finding finding--${finding.severity}`}>
      <p className={`chip chip--${finding.severity}`}>
        <Icon name={finding.severity === 'attention' ? 'error' : finding.severity === 'watch' ? 'warning' : 'check_circle'} />
        {SEVERITY_LABEL[finding.severity]}
      </p>
      <p className="finding__title">{finding.title}</p>
      <p className="finding__summary">
        {formatDayRange(finding.start, finding.end)} · {finding.summary}
      </p>
      {finding.metric && finding.severity !== 'info' && (
        <ShowOnChartButton
          id={`finding-${finding.id}-show-button`}
          focus={{ metric: finding.metric, start: finding.start, end: finding.end, label: finding.title, source: 'user' }}
          onShowOnChart={onShowOnChart}
        />
      )}
    </li>
  );
}

function CompareFigure({ view }: { view: View<'compare'> }) {
  const width = 320;
  const x = scaleLinear([-1, 1], [12, width - 12]);
  const later = view.lagDays === 0 ? 'on the same day' : view.lagDays === 1 ? 'one day later' : `${formatNumber(view.lagDays)} days later`;
  return (
    <div className="compare">
      {view.correlation !== null && (
        <svg className="gauge" viewBox={`0 0 ${width} 40`} role="img" aria-label={`Correlation ${formatSigned(view.correlation, 2)}, on a scale from minus one to plus one.`}>
          <line className="gauge__track" x1={x(-1)} x2={x(1)} y1="14" y2="14" />
          <line className="gauge__zero" x1={x(0)} x2={x(0)} y1="7" y2="21" />
          <circle className="gauge__marker" cx={x(Math.max(-1, Math.min(1, view.correlation)))} cy="14" r="6.5" />
          <text className="chart__tick" x={x(-1)} y="36" textAnchor="start">
            {formatSigned(-1)} opposite
          </text>
          <text className="chart__tick" x={x(0)} y="36" textAnchor="middle">
            0
          </text>
          <text className="chart__tick" x={x(1)} y="36" textAnchor="end">
            together {formatSigned(1)}
          </text>
        </svg>
      )}
      <p className="compare__text">
        <strong>
          {metricName(view.a)} and {metricName(view.b).toLowerCase()} {later}
        </strong>
        : {view.correlation === null ? view.strength : `${view.strength} link (r = ${formatSigned(view.correlation, 2)}), they ${view.direction ?? 'move'}`}, over {formatNumber(view.pairedDays)} paired
        days.
      </p>
      {view.note && <p className="figure__note">{view.note}</p>}
    </div>
  );
}

function MedicationFigure({ view }: { view: View<'medication'> }) {
  const days: string[] = [];
  for (let date = view.start; date <= view.end && days.length < 120; date = addDays(date, 1)) {
    days.push(date);
  }
  const missed = new Set(view.missed);
  const perRow = 30;
  const cell = 13;
  const rows = Math.ceil(days.length / perRow);
  const summary = `${formatNumber(view.taken)} of ${formatNumber(view.expected)} doses taken, ${formatDayRange(view.start, view.end)}.${view.missed.length > 0 ? ` Missed on ${view.missed.map(formatDay).join(', ')}.` : ''}`;
  return (
    <figure className="figure">
      <svg className="doses" viewBox={`0 0 ${perRow * cell} ${rows * cell}`} role="img" aria-label={summary}>
        {days.map((date, index) => {
          const cx = (index % perRow) * cell + cell / 2;
          const cy = Math.floor(index / perRow) * cell + cell / 2;
          return missed.has(date) ? (
            <g key={date} className="dose dose--missed">
              <line x1={cx - 3} y1={cy - 3} x2={cx + 3} y2={cy + 3} />
              <line x1={cx + 3} y1={cy - 3} x2={cx - 3} y2={cy + 3} />
            </g>
          ) : (
            <circle key={date} className="dose dose--taken" cx={cx} cy={cy} r="3.4" />
          );
        })}
      </svg>
      <figcaption className="figure__caption">
        <span>
          <strong>
            {formatNumber(view.taken)} of {formatNumber(view.expected)}
          </strong>{' '}
          doses taken{view.percent === null ? '' : ` (${formatNumber(view.percent)}%)`} · {view.medication}
        </span>
        <ul className="legend list-reset">
          <li className="legend__item">
            <svg className="legend__glyph" viewBox="0 0 13 13" aria-hidden="true">
              <circle className="dose dose--taken" cx="6.5" cy="6.5" r="3.4" />
            </svg>
            Taken
          </li>
          <li className="legend__item">
            <svg className="legend__glyph" viewBox="0 0 13 13" aria-hidden="true">
              <g className="dose dose--missed">
                <line x1="3.5" y1="3.5" x2="9.5" y2="9.5" />
                <line x1="9.5" y1="3.5" x2="3.5" y2="9.5" />
              </g>
            </svg>
            Missed
          </li>
        </ul>
      </figcaption>
    </figure>
  );
}

function Outcome({ icon, tone, children }: { icon: 'check_circle' | 'block' | 'info' | 'progress_activity' | 'error'; tone: 'ok' | 'neutral' | 'attention'; children: ReactNode }) {
  return (
    <p className={`outcome outcome--${tone}`}>
      <Icon name={icon} className={icon === 'progress_activity' ? 'spin' : undefined} />
      <span>{children}</span>
    </p>
  );
}

function GoalFigure({ view, running }: { view: View<'goal'>; running: boolean }) {
  const unit = GOAL_UNITS[view.unit] ?? view.unit;
  const decimals = view.goal === 'sleep_hours' ? 1 : 0;
  switch (view.status) {
    case 'updated':
      return (
        <Outcome icon="check_circle" tone="ok">
          <strong>Goal updated.</strong> Your {goalName(view.goal)} went from {view.previous === null ? 'its old value' : formatNumber(view.previous, decimals)} to{' '}
          {view.target === null ? 'the new value' : formatNumber(view.target, decimals)} {unit}.{view.adjustedByUser ? ' You changed the number the agent proposed.' : ''}
        </Outcome>
      );
    case 'declined':
      return (
        <Outcome icon="block" tone="neutral">
          <strong>You declined.</strong> Your {goalName(view.goal)} was not changed.
        </Outcome>
      );
    case 'unchanged':
      return (
        <Outcome icon="info" tone="neutral">
          That is already your {goalName(view.goal)}.
        </Outcome>
      );
    default:
      return running ? (
        <Outcome icon="progress_activity" tone="neutral">
          Sending your answer to the agent…
        </Outcome>
      ) : (
        <Outcome icon="info" tone="neutral">
          This request was not answered. Nothing was changed.
        </Outcome>
      );
  }
}

function ReminderFigure({ view, running }: { view: View<'reminder'>; running: boolean }) {
  const when = view.time ? `${formatTimeOfDay(view.time)} ${REPEAT_LABELS[view.days ?? ''] ?? ''}`.trim() : '';
  switch (view.status) {
    case 'added':
      return (
        <Outcome icon="check_circle" tone="ok">
          <strong>Reminder added.</strong> {view.title}
          {when && `, ${when}`}. It is saved in this demo only; no notification is scheduled.
        </Outcome>
      );
    case 'declined':
      return (
        <Outcome icon="block" tone="neutral">
          <strong>You declined.</strong> No reminder was added.
        </Outcome>
      );
    default:
      return running ? (
        <Outcome icon="progress_activity" tone="neutral">
          Sending your answer to the agent…
        </Outcome>
      ) : (
        <Outcome icon="info" tone="neutral">
          This request was not answered. Nothing was added.
        </Outcome>
      );
  }
}

/** Draws a tool result. Returns null when the result is not one it knows how to draw. */
export function ToolFigure({ view, running, onShowOnChart }: FigureProps) {
  switch (view.kind) {
    case 'error':
      return (
        <Outcome icon="error" tone="attention">
          <strong>The tool reported a problem.</strong> {view.message}
        </Outcome>
      );
    case 'series':
      return <SeriesFigure view={view} onShowOnChart={onShowOnChart} />;
    case 'sleep':
      return <SleepFigure view={view} onShowOnChart={onShowOnChart} />;
    case 'summary':
      return <SummaryFigure view={view} />;
    case 'no_readings':
      return (
        <Outcome icon="info" tone="neutral">
          No {view.label.toLowerCase()} readings in that period.
        </Outcome>
      );
    case 'overview':
      return <OverviewFigure view={view} />;
    case 'check':
      return (
        <ul className="findings list-reset">
          {view.findings.map((finding) => (
            <Finding key={finding.id} finding={finding} onShowOnChart={onShowOnChart} />
          ))}
        </ul>
      );
    case 'compare':
      return <CompareFigure view={view} />;
    case 'medication':
      return <MedicationFigure view={view} />;
    case 'plan_saved':
      return (
        <Outcome icon="check_circle" tone="ok">
          <strong>
            {formatNumber(view.items)} {view.items === 1 ? 'item' : 'items'} written to the plan board
          </strong>
          {view.weekOf ? ` for the week of ${formatDay(view.weekOf)}` : ''}. The board updated through shared state, not through this message.
        </Outcome>
      );
    case 'goal':
      return <GoalFigure view={view} running={running} />;
    case 'reminder':
      return <ReminderFigure view={view} running={running} />;
    case 'focus':
      return (
        <div className="outcome-row">
          <Outcome icon="check_circle" tone="ok">
            <strong>{METRICS[view.metric].label}</strong>, {formatDayRange(view.start, view.end)}, is highlighted on the main chart. This tool ran in your browser.
          </Outcome>
          <ShowOnChartButton
            id={`focus-${view.metric}-${view.start}-show-button`}
            focus={{ metric: view.metric, start: view.start, end: view.end, label: '', source: 'user' }}
            onShowOnChart={onShowOnChart}
          />
        </div>
      );
    default:
      return null;
  }
}
