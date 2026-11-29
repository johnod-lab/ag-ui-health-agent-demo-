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

import { useState, type KeyboardEvent, type PointerEvent } from 'react';

import { extent, linePath, scaleLinear, ticks, type Point } from '../lib/chart';
import { formatDay, formatDayRange, formatDayWithWeekday, formatNumber, formatWithUnit } from '../lib/format';

export interface ChartPoint {
  date: string;
  value: number | null;
}

export interface ChartBand {
  start: string;
  end: string;
  label: string;
}

interface TimeChartProps {
  points: ChartPoint[];
  kind: 'line' | 'bars';
  /** Names the measure, for the text alternative. */
  label: string;
  unit: string;
  decimals: number;
  /** The person's usual level, drawn as a dashed line. */
  usual?: number | null;
  goal?: number | null;
  /** A date range to highlight. */
  band?: ChartBand | null;
  /** Lets the reader step through the days with a pointer or the arrow keys. */
  interactive?: boolean;
  compact?: boolean;
}

const WIDTH = 400;
const MARGIN = { top: 12, right: 10, bottom: 20, left: 38 };
/** Extra room above the plot for the name of a highlighted range. */
const BAND_LABEL_ROOM = 14;

function clamp(value: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, value));
}

/** A small time series chart: one value per day, as a line or as bars. */
export function TimeChart({ points, kind, label, unit, decimals, usual = null, goal = null, band = null, interactive = false, compact = false }: TimeChartProps) {
  const [cursor, setCursor] = useState<number | null>(null);
  const count = points.length;
  const values = points.flatMap((point) => (point.value === null ? [] : [point.value]));
  if (count === 0 || values.length === 0) {
    return <p className="chart__empty">No readings in this period.</p>;
  }
  const last = count - 1;

  // Which days the highlighted range covers, if any of it is in view.
  let bandRange: { from: number; to: number } | null = null;
  if (band) {
    const from = points.findIndex((point) => point.date >= band.start);
    let to = -1;
    for (let index = last; index >= 0; index -= 1) {
      if (points[index].date <= band.end) {
        to = index;
        break;
      }
    }
    if (from !== -1 && to >= from) {
      bandRange = { from, to };
    }
  }
  const bandLabel = bandRange ? (band?.label ?? '') : '';
  const inBand = (index: number) => bandRange !== null && index >= bandRange.from && index <= bandRange.to;

  const top = MARGIN.top + (bandLabel === '' ? 0 : BAND_LABEL_ROOM);
  const height = (compact ? 124 : 190) + (top - MARGIN.top);
  const plotWidth = WIDTH - MARGIN.left - MARGIN.right;
  const baseline = height - MARGIN.bottom;
  // Bars measure an amount, so their axis starts at zero. Lines show a level, so the axis fits the data.
  const [lo, hi] = kind === 'bars' ? [0, extent(values, [usual, goal], 0.08)[1]] : extent(values, [usual, goal], 0.12);
  const y = scaleLinear([lo, hi], [baseline, top]);
  const step = plotWidth / count;
  const x = (index: number) => MARGIN.left + step * (index + 0.5);

  const yTicks = ticks(lo, hi, compact ? 3 : 4).filter((tick) => tick >= lo && tick <= hi);
  const tickDecimals = yTicks.some((tick) => !Number.isInteger(tick)) ? 1 : 0;
  const xTicks = count < 8 ? [...new Set([0, last])] : [0, Math.round(last / 3), Math.round((last * 2) / 3), last];

  // A measure that is not taken every day (blood pressure) is drawn as dots joined across the gaps.
  const sparse = values.length < count;
  const linePoints: Array<Point | null> = points.flatMap((point, index) => (point.value === null ? [] : [{ x: x(index), y: y(point.value) }]));

  let latest = last;
  while (latest > 0 && points[latest].value === null) {
    latest -= 1;
  }
  const shown = cursor ?? latest;
  const shownPoint = points[shown];
  const valueText = (value: number | null) => (value === null ? 'no reading' : formatWithUnit(value, decimals, unit));

  const onPointerMove = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    if (box.width === 0) return;
    const position = ((event.clientX - box.left) / box.width) * WIDTH;
    setCursor(clamp(Math.floor((position - MARGIN.left) / step), 0, last));
  };
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const moves: Record<string, number> = { ArrowLeft: shown - 1, ArrowRight: shown + 1, PageDown: shown - 7, PageUp: shown + 7, Home: 0, End: last };
    if (Object.hasOwn(moves, event.key)) {
      event.preventDefault();
      setCursor(clamp(moves[event.key], 0, last));
    }
  };

  const bandWidth = bandRange ? step * (bandRange.to - bandRange.from + 1) : 0;
  const bandX = bandRange ? MARGIN.left + step * bandRange.from : 0;
  // SVG text does not wrap or clip, so keep the label inside the plot using a rough width per character.
  const bandLabelHalf = Math.min(plotWidth / 2, (bandLabel.length * 6.2) / 2 + 2);
  const bandLabelX = clamp(bandX + bandWidth / 2, MARGIN.left + bandLabelHalf, WIDTH - MARGIN.right - bandLabelHalf);

  const summary = `${label}, ${formatDayRange(points[0].date, points[last].date)}. Lowest ${valueText(Math.min(...values))}, highest ${valueText(Math.max(...values))}.`;

  const drawing = (
    <svg
      className="chart__svg"
      viewBox={`0 0 ${WIDTH} ${height}`}
      role={interactive ? undefined : 'img'}
      aria-label={interactive ? undefined : summary}
      aria-hidden={interactive ? true : undefined}
      onPointerMove={interactive ? onPointerMove : undefined}
      onPointerLeave={interactive ? () => setCursor(null) : undefined}
    >
      {bandRange && <rect className="chart__band" x={bandX} y={top} width={bandWidth} height={baseline - top} rx="3" />}
      {yTicks.map((tick) => (
        <g key={tick}>
          <line className="chart__grid" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(tick)} y2={y(tick)} />
          <text className="chart__tick" x={MARGIN.left - 6} y={y(tick)} dy="0.32em" textAnchor="end">
            {formatNumber(tick, tickDecimals)}
          </text>
        </g>
      ))}
      {xTicks.map((index, position) => (
        <text key={index} className="chart__tick" x={x(index)} y={height - 5} textAnchor={position === 0 ? 'start' : position === xTicks.length - 1 ? 'end' : 'middle'}>
          {formatDay(points[index].date)}
        </text>
      ))}
      {kind === 'bars' &&
        points.map((point, index) => {
          if (point.value === null) return null;
          const barWidth = Math.max(1, step * 0.72);
          const barTop = y(point.value);
          return (
            <rect
              key={point.date}
              className={inBand(index) ? 'chart__bar chart__bar--in-band' : 'chart__bar'}
              x={x(index) - barWidth / 2}
              y={barTop}
              width={barWidth}
              height={Math.max(0, baseline - barTop)}
              rx={Math.min(2, barWidth / 2)}
            />
          );
        })}
      {kind === 'line' && <path className="chart__line" d={linePath(linePoints)} />}
      {kind === 'line' &&
        sparse &&
        points.map((point, index) => (point.value === null ? null : <circle key={point.date} className="chart__dot" cx={x(index)} cy={y(point.value)} r="2.2" />))}
      {usual !== null && <line className="chart__usual" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(usual)} y2={y(usual)} />}
      {goal !== null && <line className="chart__goal" x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(goal)} y2={y(goal)} />}
      {bandLabel !== '' && (
        <text className="chart__band-label" x={bandLabelX} y={top - 5} textAnchor="middle">
          {bandLabel}
        </text>
      )}
      {interactive && cursor !== null && (
        <g>
          <line className="chart__cursor" x1={x(cursor)} x2={x(cursor)} y1={top} y2={baseline} />
          {shownPoint.value !== null && <circle className="chart__cursor-dot" cx={x(cursor)} cy={y(shownPoint.value)} r="3.5" />}
        </g>
      )}
    </svg>
  );

  if (!interactive) {
    return <div className={compact ? 'chart chart--compact' : 'chart'}>{drawing}</div>;
  }
  return (
    <div className="chart">
      <div
        className="chart__scrubber"
        role="slider"
        tabIndex={0}
        aria-label={`${label} by day. Use the arrow keys to move through the days.`}
        aria-orientation="horizontal"
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={shown}
        aria-valuetext={`${formatDayWithWeekday(shownPoint.date)}: ${valueText(shownPoint.value)}`}
        onKeyDown={onKeyDown}
        onBlur={() => setCursor(null)}
      >
        {drawing}
      </div>
      <p className="chart__readout">
        <span className="chart__readout-date">{formatDayWithWeekday(shownPoint.date)}</span>
        <span className="chart__readout-value">{valueText(shownPoint.value)}</span>
        {cursor === null && <span className="chart__readout-note">latest reading</span>}
      </p>
    </div>
  );
}

/** The key for the reference lines a chart can carry. */
export function ChartLegend({ usual, goal, unit, decimals }: { usual: number | null; goal: number | null; unit: string; decimals: number }) {
  if (usual === null && goal === null) {
    return null;
  }
  return (
    <ul className="legend list-reset">
      {usual !== null && (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--usual" aria-hidden="true" />
          Your usual {formatWithUnit(usual, decimals, unit)}
        </li>
      )}
      {goal !== null && (
        <li className="legend__item">
          <span className="legend__swatch legend__swatch--goal" aria-hidden="true" />
          Goal {formatWithUnit(goal, decimals, unit)}
        </li>
      )}
    </ul>
  );
}
