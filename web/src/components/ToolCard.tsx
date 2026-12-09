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
import { FOCUS_CHART_TOOL_NAME } from '../agent/frontendTools';
import type { A2AHandoff } from '../agent/handoffs';
import type { ToolProvenance } from '../agent/provenance';
import { describeCall, readToolView } from '../agent/toolViews';
import { UNANNOUNCED_CALL, type ActivityBlock, type ToolBlock } from '../agent/transcript';
import type { ApprovalAnswer } from '../agent/useHealthAgent';
import type { IconName } from '../icons';
import { formatNumber } from '../lib/format';
import { list, num, rec, str } from '../lib/read';
import { ApprovalCard } from './ApprovalCard';
import { Icon } from './Icon';
import { ToolFigure } from './ToolFigures';

const TOOL_ICONS: Record<string, IconName> = {
  get_health_overview: 'fact_check',
  get_metric_series: 'show_chart',
  get_sleep_nights: 'bedtime',
  summarize_metric: 'query_stats',
  check_health_domain: 'health_and_safety',
  compare_metrics: 'compare_arrows',
  get_medication_log: 'pill',
  set_week_plan: 'checklist',
  update_goal: 'target',
  add_reminder: 'notifications',
  focus_chart: 'center_focus_strong',
};

const RAW_LIMIT = 6000;

function pretty(value: unknown, fallback: string | null): string {
  const text = value === undefined ? (fallback ?? '') : JSON.stringify(value, null, 2);
  return text.length > RAW_LIMIT ? `${text.slice(0, RAW_LIMIT)}\n… (${formatNumber(text.length - RAW_LIMIT)} more characters not shown)` : text;
}

interface ToolCardProps {
  block: ToolBlock;
  running: boolean;
  answers: Record<string, ApprovalAnswer>;
  provenance?: ToolProvenance;
  handoffs?: A2AHandoff[];
  onAnswer: (interruptId: string, response: ApprovalAnswer) => void;
  onShowOnChart: (focus: ChartFocus) => void;
}

/** One tool call: what was asked, how it went, and its result drawn in a way that suits the tool. */
export function ToolCard({ block, running, answers, provenance, handoffs, onAnswer, onShowOnChart }: ToolCardProps) {
  const title = describeCall(block.name, block.args);
  const runsInBrowser = block.name === FOCUS_CHART_TOOL_NAME;
  const view = readToolView(block.name, block.result, block.args);
  const figure = block.approval ? null : <ToolFigure view={view} running={running} onShowOnChart={onShowOnChart} />;
  const latestHandoff = handoffs && handoffs.length > 0 ? handoffs[handoffs.length - 1] : undefined;
  const a2aBadge = latestHandoff ? (
    <span
      className="ptag ptag--a2a"
      title={`A2A ${latestHandoff.protocol} · ${latestHandoff.agentId} · task ${latestHandoff.taskId} · ${latestHandoff.statusHistory.join(' -> ')}`}
    >
      A2A · {latestHandoff.agentName} · {latestHandoff.a2aState}
    </span>
  ) : null;
  const mcpBadge = provenance ? (
    <span className="ptag ptag--mcp" title={`MCP ${provenance.transport} · ${provenance.store} · ${provenance.rowsRead} rows · read-only`}>
      MCP · {provenance.store} · {formatNumber(Math.round(provenance.latencyMs))} ms
    </span>
  ) : null;
  const raw = (
    <details className="raw">
      <summary className="raw__summary">
        <code>{block.name}</code> · arguments and result
      </summary>
      {handoffs && handoffs.length > 0 && (
        <>
          <p className="raw__label">A2A handoff trace</p>
          <pre className="raw__code">{pretty(handoffs.length === 1 ? handoffs[0] : handoffs, null)}</pre>
        </>
      )}
      {provenance && (
        <>
          <p className="raw__label">MCP provenance</p>
          <pre className="raw__code">{pretty(provenance, null)}</pre>
        </>
      )}
      <p className="raw__label">Arguments</p>
      <pre className="raw__code">{pretty(block.args, block.argsText)}</pre>
      {block.resultText !== null && (
        <>
          <p className="raw__label">Result</p>
          <pre className="raw__code">{pretty(block.result, block.resultText)}</pre>
        </>
      )}
    </details>
  );

  // A full check makes four of these in a row. They start folded to one line each, so the
  // progress card above them stays in view; the findings are one click away, and are also
  // listed under Alerts.
  if (view.kind === 'check' && block.status === 'done') {
    const toReview = view.findings.filter((finding) => finding.severity !== 'info').length;
    return (
      <article className="tool tool--folded enter" aria-label={`Tool call: ${title}`}>
        <details className="tool__fold">
          <summary className="tool__head">
            <Icon name="chevron_right" className="tool__chevron" />
            <span className="badge-icon badge-icon--small">
              <Icon name={TOOL_ICONS.check_health_domain} />
            </span>
            <h3 className="tool__title">{title}</h3>
            <span className={toReview > 0 ? 'chip chip--watch' : 'chip chip--ok'}>{toReview > 0 ? `${formatNumber(toReview)} to review` : 'In range'}</span>
            {a2aBadge}
            {mcpBadge}
            <span className="ptag">tool call</span>
          </summary>
          <div className="tool__fold-body">
            {figure}
            {raw}
          </div>
        </details>
      </article>
    );
  }

  return (
    <article className={block.approval ? 'tool tool--approval enter' : 'tool enter'} aria-label={`Tool call: ${title}`}>
      <header className="tool__head">
        <span className="badge-icon badge-icon--small">
          <Icon name={Object.hasOwn(TOOL_ICONS, block.name) ? TOOL_ICONS[block.name] : 'data_object'} />
        </span>
        <h3 className="tool__title">{title}</h3>
        {block.status === 'running' && (
          <span className="chip chip--neutral">
            <Icon name="progress_activity" className="spin" />
            Running
          </span>
        )}
        {block.status === 'stopped' && (
          <span className="chip chip--neutral">
            <Icon name="block" />
            Stopped
          </span>
        )}
        {block.status === 'awaiting_approval' && (
          <span className="chip chip--watch">
            <Icon name="front_hand" />
            Needs your approval
          </span>
        )}
        {a2aBadge}
        {mcpBadge}
        <span className="ptag">{block.approval ? 'interrupt' : runsInBrowser ? 'frontend tool' : 'tool call'}</span>
      </header>

      {block.approval ? (
        <ApprovalCard request={block.approval} answered={answers[block.approval.interruptId]} onAnswer={onAnswer} />
      ) : block.status === 'running' ? (
        <p className="tool__pending">{runsInBrowser ? 'Running in your browser…' : 'Waiting for the result…'}</p>
      ) : block.status === 'stopped' ? (
        <p className="tool__pending">The run was stopped before this finished.</p>
      ) : block.name === UNANNOUNCED_CALL ? (
        <p className="tool__pending">This result arrived without the call that produced it, so the tool and its arguments are not known. The result is below.</p>
      ) : (
        figure
      )}

      {raw}
    </article>
  );
}

interface ScanRow {
  domain: string;
  label: string;
  running: boolean;
  needsAttention: number;
  headline: string;
  agentName: string | null;
  taskId: string | null;
}

function readScanRows(content: Record<string, unknown>): ScanRow[] {
  const rows: ScanRow[] = [];
  for (const item of list(content.checks)) {
    const row = rec(item);
    const label = str(row?.label);
    if (row && label) {
      rows.push({
        domain: str(row.domain) ?? label,
        label,
        running: row.status !== 'done',
        needsAttention: num(row.needs_attention) ?? 0,
        headline: str(row.headline) ?? '',
        agentName: str(row.agent_name),
        taskId: str(row.task_id),
      });
    }
  }
  return rows;
}

/**
 * Progress the agent reports while it works, outside the conversation text.
 *
 * It arrives as an ACTIVITY_SNAPSHOT (the card appears with its first row) and
 * then ACTIVITY_DELTA events (JSON Patches that add rows and fill them in).
 */
export function ActivityCard({ block, running }: { block: ActivityBlock; running: boolean }) {
  if (block.activityType !== 'health_scan') {
    return (
      <article className="tool enter" aria-label={`Activity: ${block.activityType}`}>
        <header className="tool__head">
          <h3 className="tool__title">{block.activityType}</h3>
          <span className="ptag">activity</span>
        </header>
        <pre className="raw__code">{pretty(block.content, null)}</pre>
      </article>
    );
  }
  const rows = readScanRows(block.content);
  const days = num(block.content.days);
  const title = str(block.content.title) ?? 'Health check';
  return (
    <article className="activity enter" aria-label={`${title} progress`}>
      <header className="tool__head">
        <span className="badge-icon badge-icon--small">
          <Icon name="health_and_safety" />
        </span>
        <h3 className="tool__title">
          {title}
          {days !== null && <span className="tool__subtitle"> · last {formatNumber(days)} days</span>}
        </h3>
        <span className="ptag">activity</span>
      </header>
      <ol className="scan list-reset">
        {rows.map((row) => {
          const working = row.running && running;
          return (
            <li key={row.domain} className="scan__row">
              {working ? <Icon name="progress_activity" className="spin scan__icon" /> : row.running ? <Icon name="block" className="scan__icon" /> : row.needsAttention > 0 ? <Icon name="warning" className="scan__icon scan__icon--watch" /> : <Icon name="check_circle" className="scan__icon scan__icon--ok" />}
              <span className="scan__label">{row.label}</span>
              <span className="scan__headline">
                {row.agentName && (
                  <span className="ptag ptag--a2a" title={row.taskId ? `A2A task ${row.taskId}` : `A2A specialist: ${row.agentName}`}>
                    A2A · {row.agentName}
                  </span>
                )}
                <span>{working ? 'Checking…' : row.running ? 'Stopped' : row.headline}</span>
              </span>
              {!row.running && (
                <span className={row.needsAttention > 0 ? 'chip chip--watch' : 'chip chip--ok'}>{row.needsAttention > 0 ? `${formatNumber(row.needsAttention)} to review` : 'In range'}</span>
              )}
            </li>
          );
        })}
      </ol>
    </article>
  );
}
