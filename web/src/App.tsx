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

import { useCallback, useEffect, useMemo, useState } from 'react';

import type { HealthAlert } from './agent/alerts';
import { FOCUS_CHART_TOOL_NAME, readFocusArgs, type ChartFocus } from './agent/frontendTools';
import { buildTranscript } from './agent/transcript';
import { useHealthAgent, type PageContext } from './agent/useHealthAgent';
import { AccessGate } from './components/AccessGate';
import { Conversation } from './components/Conversation';
import { FocusChart, type ChartRange } from './components/FocusChart';
import { Icon } from './components/Icon';
import { Inspector } from './components/Inspector';
import { Notifications } from './components/Notifications';
import { PlanPanel } from './components/PlanPanel';
import { ThemeToggle } from './components/ThemeToggle';
import { VitalsPanel } from './components/VitalsPanel';
import { AccessError, fetchHealthData, METRICS, type HealthData, type MetricKey } from './data/health';
import { addDays, formatLongDate, formatNumber, nextMonday } from './lib/format';
import { readAccessToken } from './lib/token';

type View = 'vitals' | 'chat' | 'plan';

const VIEWS: Array<{ id: View; label: string }> = [
  { id: 'vitals', label: 'Vitals' },
  { id: 'chat', label: 'Chat' },
  { id: 'plan', label: 'Plan' },
];

const STATUS_TEXT = { idle: 'Ready', running: 'Working', awaiting_approval: 'Waiting for you' } as const;
const STATUS_ICON = { idle: 'check_circle', running: 'progress_activity', awaiting_approval: 'front_hand' } as const;

function Dashboard({ token, data, onAccessLost }: { token: string; data: HealthData; onAccessLost: () => void }) {
  const { days, meta } = data;
  const bounds = useMemo(() => ({ start: meta.start_date, end: meta.end_date }), [meta]);

  const [metric, setMetric] = useState<MetricKey>('sleep_hours');
  const [range, setRange] = useState<ChartRange>(90);
  const [highlight, setHighlight] = useState<ChartFocus | null>(null);
  const [view, setView] = useState<View>('chat');
  // The inspector takes a slice of the height, so it starts open only on a window tall enough for both.
  const [inspectorOpen, setInspectorOpen] = useState(() => window.innerHeight >= 860);

  const showOnChart = useCallback(
    (focus: ChartFocus) => {
      setMetric(focus.metric);
      setHighlight(focus);
      // Widen the period when the highlighted days start before what a 30-day view shows.
      if (focus.start < addDays(bounds.end, -29)) {
        setRange(90);
      }
    },
    [bounds],
  );

  // focus_chart is a tool this page offers to the agent. When the agent calls it,
  // the call is carried out here, in the browser, and the result is sent back.
  const runFrontendTool = useCallback(
    (name: string, args: unknown): Record<string, unknown> => {
      if (name !== FOCUS_CHART_TOOL_NAME) {
        return { status: 'error', error: `This page has no tool named ${name.slice(0, 60)}.` };
      }
      const outcome = readFocusArgs(args, bounds);
      if (outcome.ok) {
        showOnChart(outcome.focus);
      }
      return outcome.result;
    },
    [bounds, showOnChart],
  );

  // Sent with every run as AG-UI context, so the agent knows what "this chart" refers to.
  const describePage = useCallback((): PageContext[] => {
    const shown = highlight && highlight.metric === metric ? ` Highlighted on it: ${highlight.start} to ${highlight.end}.` : '';
    return [
      {
        description: 'The main chart the user is looking at',
        value: `${METRICS[metric].label} (measure "${metric}"), the last ${range} days.${shown}`,
      },
    ];
  }, [metric, range, highlight]);

  const agent = useHealthAgent({ token, goalDefaults: meta.goals, runFrontendTool, describePage });
  const running = agent.status === 'running';
  const blocks = useMemo(() => buildTranscript(agent.messages, agent.interrupts, running), [agent.messages, agent.interrupts, running]);
  const fresh = useMemo(() => agent.alerts.filter((alert) => agent.freshAlertIds.includes(alert.id)), [agent.alerts, agent.freshAlertIds]);
  const eventCount = useMemo(() => agent.log.reduce((sum, entry) => sum + entry.count, 0), [agent.log]);

  const accessLost = agent.failure?.kind === 'access';
  useEffect(() => {
    if (accessLost) {
      onAccessLost();
    }
  }, [accessLost, onAccessLost]);

  const showAlert = (alert: HealthAlert) => {
    if (alert.metric) {
      showOnChart({ metric: alert.metric, start: alert.start, end: alert.end, label: alert.title, source: 'user' });
    }
  };

  const startOver = () => {
    agent.reset();
    setHighlight(null);
  };

  return (
    <div className={inspectorOpen ? 'app app--inspector-open' : 'app'}>
      <header className="topbar">
        <div className="brand">
          <span className="brand__mark">
            <Icon name="ecg_heart" />
          </span>
          <div>
            <h1 className="brand__name">Health Companion</h1>
            <p className="brand__sub">
              An AG-UI demo · {meta.persona.name}, {formatNumber(meta.persona.age)} · data to {formatLongDate(meta.end_date)}
            </p>
          </div>
        </div>
        <p className="notice">
          <Icon name="science" />
          Synthetic data · Not medical advice
        </p>
        <div className="topbar__actions">
          <p className={`status status--${agent.status}`} role="status">
            <Icon name={STATUS_ICON[agent.status]} className={running ? 'spin' : undefined} />
            {STATUS_TEXT[agent.status]}
          </p>
          <button type="button" id="new-conversation-button" className="btn btn--small" onClick={startOver}>
            <Icon name="restart_alt" />
            New conversation
          </button>
          <button
            type="button"
            id="inspector-toggle-button"
            className="btn btn--small"
            aria-expanded={inspectorOpen}
            aria-controls="protocol-inspector"
            onClick={() => setInspectorOpen((open) => !open)}
          >
            <Icon name="data_object" />
            Protocol
            <span className="count">{formatNumber(eventCount)}</span>
          </button>
          <ThemeToggle />
        </div>
      </header>

      <nav className="viewtabs" aria-label="Sections">
        {VIEWS.map((option) => (
          <button key={option.id} type="button" id={`view-${option.id}-button`} className="viewtabs__tab" aria-current={view === option.id ? 'page' : undefined} onClick={() => setView(option.id)}>
            {option.label}
            {option.id === 'vitals' && agent.alerts.length > 0 && <span className="count">{formatNumber(agent.alerts.length)}</span>}
          </button>
        ))}
      </nav>

      <main className="workspace" data-view={view}>
        <div className="column column--vitals">
          <FocusChart days={days} metric={metric} goals={agent.shared.goals} range={range} highlight={highlight} onRangeChange={setRange} onClearHighlight={() => setHighlight(null)} />
          <VitalsPanel
            days={days}
            selected={metric}
            alerts={agent.alerts}
            onSelect={(next) => {
              setMetric(next);
              setHighlight(null);
            }}
            onShowAlert={showAlert}
          />
        </div>
        <div className="column column--chat">
          <Conversation
            blocks={blocks}
            status={agent.status}
            failure={accessLost ? null : agent.failure}
            stopped={agent.stopped}
            answers={agent.answers}
            provenance={agent.provenance}
            handoffs={agent.handoffs}
            personaName={meta.persona.name}
            onSend={agent.send}
            onStop={agent.stop}
            onRetry={agent.retry}
            onAnswer={agent.answer}
            onShowOnChart={(focus) => {
              showOnChart(focus);
              setView('vitals');
            }}
          />
        </div>
        <div className="column column--plan">
          <PlanPanel shared={agent.shared} days={days} weekOf={nextMonday(meta.end_date)} busy={running} stateUpdates={agent.stateUpdates} onEdit={agent.editShared} />
        </div>
      </main>

      {inspectorOpen && (
        <Inspector log={agent.log} threadId={agent.threadId} provenance={agent.provenance} handoffs={agent.handoffs} onClear={agent.clearLog} onClose={() => setInspectorOpen(false)} />
      )}
      <Notifications fresh={fresh} settled={!running} onDismiss={agent.dismissFreshAlerts} />
    </div>
  );
}

type Load = { phase: 'loading' } | { phase: 'ready'; data: HealthData } | { phase: 'denied' } | { phase: 'failed'; message: string };

export function App() {
  // The token is read once from the address bar and kept in memory only.
  const [token] = useState(() => readAccessToken());
  const [load, setLoad] = useState<Load>({ phase: 'loading' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!token) {
      return undefined;
    }
    const controller = new AbortController();
    setLoad({ phase: 'loading' });
    fetchHealthData(token, controller.signal)
      .then((data) => setLoad({ phase: 'ready', data }))
      .catch((error: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setLoad(error instanceof AccessError ? { phase: 'denied' } : { phase: 'failed', message: error instanceof Error ? error.message : 'The data could not be loaded.' });
      });
    return () => controller.abort();
  }, [token, attempt]);

  const onAccessLost = useCallback(() => setLoad({ phase: 'denied' }), []);

  if (!token) {
    return <AccessGate reason="missing" />;
  }
  if (load.phase === 'denied') {
    return <AccessGate reason="rejected" />;
  }
  if (load.phase === 'failed') {
    return (
      <main className="gate">
        <section className="gate__card" aria-labelledby="load-failed-title">
          <span className="gate__icon">
            <Icon name="cloud_off" />
          </span>
          <h1 id="load-failed-title" className="gate__title">
            The data could not be loaded
          </h1>
          <p>{load.message} Check that the server is still running, then try again.</p>
          <button type="button" id="reload-data-button" className="btn btn--primary" onClick={() => setAttempt((count) => count + 1)}>
            <Icon name="refresh" />
            Try again
          </button>
        </section>
      </main>
    );
  }
  if (load.phase === 'loading') {
    return (
      <main className="gate">
        <p className="gate__loading" role="status">
          <Icon name="progress_activity" className="spin" />
          Loading the last 90 days…
        </p>
      </main>
    );
  }
  return <Dashboard token={token} data={load.data} onAccessLost={onAccessLost} />;
}
