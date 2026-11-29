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

import { SEVERITY_LABEL, type HealthAlert } from '../agent/alerts';
import { latestReading, METRICS, metricSeries, usualLevel, VITAL_ROWS, type Day, type MetricKey, type SeriesPoint } from '../data/health';
import { extent, linePath, mean, scaleLinear } from '../lib/chart';
import { formatDayRange, formatNumber, formatSigned } from '../lib/format';
import { Icon } from './Icon';

const SPARK_WIDTH = 96;
const SPARK_HEIGHT = 28;
const SPARK_PAD = 3;

/** A tiny chart of the last 30 days. Decorative: the row's text carries the numbers. */
function Sparkline({ points, kind }: { points: SeriesPoint[]; kind: 'line' | 'bars' }) {
  const values = points.flatMap((point) => (point.value === null ? [] : [point.value]));
  if (values.length === 0) {
    return <svg className="spark" viewBox={`0 0 ${SPARK_WIDTH} ${SPARK_HEIGHT}`} aria-hidden="true" />;
  }
  const [lo, hi] = kind === 'bars' ? [0, Math.max(...values)] : extent(values, [], 0.1);
  const y = scaleLinear([lo, hi], [SPARK_HEIGHT - SPARK_PAD, SPARK_PAD]);
  const step = (SPARK_WIDTH - SPARK_PAD * 2) / points.length;
  const x = (index: number) => SPARK_PAD + step * (index + 0.5);
  const drawn = points.flatMap((point, index) => (point.value === null ? [] : [{ x: x(index), y: y(point.value) }]));
  const end = drawn[drawn.length - 1];
  return (
    <svg className="spark" viewBox={`0 0 ${SPARK_WIDTH} ${SPARK_HEIGHT}`} aria-hidden="true" focusable="false">
      {kind === 'bars' ? (
        drawn.map((point) => <rect key={point.x} className="spark__bar" x={point.x - step * 0.36} y={point.y} width={Math.max(1, step * 0.72)} height={Math.max(0, SPARK_HEIGHT - SPARK_PAD - point.y)} />)
      ) : (
        <>
          <path className="spark__line" d={linePath(drawn)} />
          <circle className="spark__end" cx={end.x} cy={end.y} r="2.2" />
        </>
      )}
    </svg>
  );
}

interface VitalsPanelProps {
  days: Day[];
  selected: MetricKey;
  alerts: HealthAlert[];
  onSelect: (metric: MetricKey) => void;
  onShowAlert: (alert: HealthAlert) => void;
}

/** The list of measures, and the alerts the agent has raised. */
export function VitalsPanel({ days, selected, alerts, onSelect, onShowAlert }: VitalsPanelProps) {
  const lastWeek = days.slice(-7);
  const lastMonth = days.slice(-30);

  return (
    <>
      <section className="card" aria-labelledby="vitals-title">
        <header className="card__head">
          <h2 id="vitals-title" className="card__title">
            Vitals
          </h2>
          <p className="card__meta">Last 7 days against your usual · 30-day trend · latest reading</p>
        </header>
        <ul className="vitals list-reset">
          {VITAL_ROWS.map((key) => {
            const info = METRICS[key];
            const latest = latestReading(days, key);
            const usual = usualLevel(days, key);
            const weekAverage = mean(lastWeek.flatMap((day) => (info.value(day) === null ? [] : [info.value(day) as number])));
            const difference = weekAverage !== null && usual !== null ? weekAverage - usual : null;
            // "About the same" means within 2% of the usual level.
            const trend = difference === null || usual === null || Math.abs(difference) < Math.abs(usual) * 0.02 ? 'flat' : difference > 0 ? 'up' : 'down';
            const alertCount = alerts.filter((alert) => alert.metric === key).length;
            return (
              <li key={key}>
                <button type="button" id={`vital-${key}-button`} className="vital" aria-pressed={selected === key} onClick={() => onSelect(key)}>
                  <span className="badge-icon">
                    <Icon name={info.icon} />
                  </span>
                  <span className="vital__text">
                    <span className="vital__label">{info.label}</span>
                    <span className="vital__trend">
                      <Icon name={trend === 'up' ? 'trending_up' : trend === 'down' ? 'trending_down' : 'trending_flat'} />
                      {difference === null ? 'No recent readings' : trend === 'flat' ? 'At your usual' : `${formatSigned(difference, info.decimals)} vs usual`}
                    </span>
                    {alertCount > 0 && (
                      <span className="chip chip--watch">
                        <Icon name="warning" />
                        {alertCount === 1 ? '1 alert' : `${formatNumber(alertCount)} alerts`}
                      </span>
                    )}
                  </span>
                  <Sparkline points={metricSeries(lastMonth, key)} kind={info.chart} />
                  <span className="vital__value">
                    {/* Blood pressure is charted by its upper number, but read as a pair. */}
                    <span className="vital__number">
                      {!latest ? '–' : key === 'bp_systolic' && latest.day.bp ? `${formatNumber(latest.day.bp.systolic)}/${formatNumber(latest.day.bp.diastolic)}` : formatNumber(latest.value, info.decimals)}
                    </span>
                    <span className="vital__unit">{info.unit}</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      <section className="card" aria-labelledby="alerts-title">
        <header className="card__head">
          <h2 id="alerts-title" className="card__title">
            Alerts
          </h2>
          <span className="ptag">CUSTOM</span>
        </header>
        {alerts.length === 0 ? (
          <p className="empty">
            Nothing yet. When the agent checks your data, what it finds arrives here as custom events, separate from the conversation.
          </p>
        ) : (
          <ul className="alerts list-reset">
            {alerts.map((alert) => (
              <li key={alert.id} className={`alert alert--${alert.severity}`}>
                <p className={`chip chip--${alert.severity}`}>
                  <Icon name={alert.severity === 'attention' ? 'error' : 'warning'} />
                  {SEVERITY_LABEL[alert.severity]}
                </p>
                <p className="alert__title">{alert.title}</p>
                <p className="alert__summary">
                  {formatDayRange(alert.start, alert.end)} · {alert.summary}
                </p>
                {alert.metric && (
                  <button type="button" id={`alert-${alert.id}-show-button`} className="btn btn--small" onClick={() => onShowAlert(alert)}>
                    <Icon name="visibility" />
                    Show on chart
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        <p className="card__foot">Alerts compare readings with your own usual level. They are not a diagnosis.</p>
      </section>
    </>
  );
}
