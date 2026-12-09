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

import { useLayoutEffect, useMemo, useRef, useState } from 'react';

import { countByFamily, FAMILIES, type Family, type LogEntry } from '../agent/eventLog';
import type { A2AHandoff } from '../agent/handoffs';
import type { ToolProvenance } from '../agent/provenance';
import { formatNumber } from '../lib/format';
import { Icon } from './Icon';

const DETAIL_LIMIT = 60000;

function formatOffset(milliseconds: number): string {
  return milliseconds < 1000 ? `+${formatNumber(milliseconds)} ms` : `+${formatNumber(milliseconds / 1000, 2)} s`;
}

function prettyPayload(payload: unknown): string {
  const text = JSON.stringify(payload, null, 2) ?? '';
  return text.length > DETAIL_LIMIT ? `${text.slice(0, DETAIL_LIMIT)}\n… (${formatNumber(text.length - DETAIL_LIMIT)} more characters not shown)` : text;
}

interface InspectorProps {
  log: LogEntry[];
  threadId: string;
  provenance: Record<string, ToolProvenance>;
  handoffs: Record<string, A2AHandoff[]>;
  onClear: () => void;
  onClose: () => void;
}

/**
 * A live view of the protocol: every AG-UI event the page receives and every
 * run input it sends, in order. Streaming deltas for the same message or tool
 * call are folded into one row with a count.
 */
export function Inspector({ log, threadId, provenance, handoffs, onClear, onClose }: InspectorProps) {
  const [hidden, setHidden] = useState<ReadonlySet<Family>>(new Set());
  const [selectedSeq, setSelectedSeq] = useState<number | null>(null);
  const scroller = useRef<HTMLOListElement>(null);
  const pinned = useRef(true);

  const totals = useMemo(() => countByFamily(log), [log]);
  const visible = useMemo(() => log.filter((entry) => !hidden.has(entry.family)), [log, hidden]);
  const selected = selectedSeq === null ? null : (log.find((entry) => entry.seq === selectedSeq) ?? null);
  const total = Object.values(totals).reduce((sum, count) => sum + count, 0);
  const mcpCalls = useMemo(() => Object.values(provenance), [provenance]);
  const a2aHandoffs = useMemo(() => Object.values(handoffs).flat(), [handoffs]);

  // Follow new events, unless the reader has scrolled up to look at earlier ones.
  // Only a change in the rows moves the list: selecting a row must leave it where it is.
  const rowCount = visible.length;
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && pinned.current) {
      element.scrollTop = element.scrollHeight;
    }
  }, [rowCount]);

  const toggleFamily = (family: Family) => {
    setHidden((current) => {
      const next = new Set(current);
      if (next.has(family)) {
        next.delete(family);
      } else {
        next.add(family);
      }
      return next;
    });
  };

  return (
    <section id="protocol-inspector" className="inspector" aria-labelledby="inspector-title">
      <header className="inspector__head">
        <Icon name="data_object" />
        <h2 id="inspector-title" className="inspector__title">
          Protocol inspector
        </h2>
        <p className="inspector__meta">
          {formatNumber(total)} {total === 1 ? 'event' : 'events'} · thread <code>{threadId.slice(0, 8)}</code>
        </p>
        {a2aHandoffs.length > 0 && (
          <span className="ptag ptag--a2a">
            A2A · {formatNumber(a2aHandoffs.length)} {a2aHandoffs.length === 1 ? 'handoff' : 'handoffs'}
          </span>
        )}
        {mcpCalls.length > 0 && (
          <span className="ptag ptag--mcp">
            MCP · {mcpCalls[mcpCalls.length - 1].store} · {formatNumber(mcpCalls.length)} {mcpCalls.length === 1 ? 'call' : 'calls'}
          </span>
        )}
        <div className="inspector__filters" role="group" aria-label="Event families shown">
          {FAMILIES.map((family) => (
            <button
              key={family.id}
              type="button"
              id={`inspector-filter-${family.id}-button`}
              className={`filter filter--${family.id}`}
              aria-pressed={!hidden.has(family.id)}
              onClick={() => toggleFamily(family.id)}
            >
              <span className="filter__dot" aria-hidden="true" />
              {family.label}
              <span className="filter__count">{formatNumber(totals[family.id])}</span>
            </button>
          ))}
        </div>
        <button type="button" id="inspector-clear-button" className="btn btn--quiet btn--small" onClick={onClear} disabled={log.length === 0}>
          <Icon name="delete_sweep" />
          Clear
        </button>
        <button type="button" id="inspector-close-button" className="btn btn--quiet btn--icon btn--small" onClick={onClose}>
          <Icon name="keyboard_arrow_down" />
          <span className="visually-hidden">Hide the protocol inspector</span>
        </button>
      </header>

      <div className="inspector__body">
        {log.length === 0 ? (
          <p className="inspector__empty">
            Nothing yet. Send a message: the page posts one <code>RunAgentInput</code> to <code>/agent</code>, and the reply comes back as a stream of typed events (text, tool calls, state,
            activity, reasoning, custom), listed here as they arrive.
          </p>
        ) : (
          <ol
            ref={scroller}
            className="events list-reset"
            aria-label="Events, oldest first"
            tabIndex={0}
            onScroll={(event) => {
              const element = event.currentTarget;
              pinned.current = element.scrollHeight - element.scrollTop - element.clientHeight < 40;
            }}
          >
            {visible.map((entry, index) => (
              <li key={entry.seq} className={index > 0 && visible[index - 1].run !== entry.run ? 'events__item events__item--new-run' : 'events__item'}>
                <button
                  type="button"
                  id={`event-${entry.seq}-button`}
                  className={`event event--${entry.family}`}
                  aria-pressed={selectedSeq === entry.seq}
                  onClick={() => setSelectedSeq(selectedSeq === entry.seq ? null : entry.seq)}
                >
                  <span className="event__time">{entry.direction === 'out' ? `run ${formatNumber(entry.run)}` : formatOffset(entry.at)}</span>
                  <span className="event__direction">
                    <Icon name={entry.direction === 'out' ? 'arrow_upward' : 'arrow_downward'} />
                    <span className="visually-hidden">{entry.direction === 'out' ? 'Sent' : 'Received'}</span>
                  </span>
                  <span className="event__type">{entry.type}</span>
                  <span className="event__count">{entry.count > 1 ? `×${formatNumber(entry.count)}` : ''}</span>
                  <span className="event__summary">{entry.summary}</span>
                </button>
              </li>
            ))}
          </ol>
        )}
        <div className="inspector__detail" aria-live="off">
          {selected ? (
            <>
              <p className="inspector__detail-head">
                <strong>{selected.type}</strong>
                {selected.direction === 'out' ? ' · sent by the page' : ` · received ${formatOffset(selected.at)} into run ${formatNumber(selected.run)}`}
                {selected.count > 1 && ` · ${formatNumber(selected.count)} events folded into one row`}
              </p>
              <pre className="inspector__json" tabIndex={0} aria-label={`Payload of ${selected.type}`}>
                {prettyPayload(selected.payload)}
              </pre>
            </>
          ) : (
            <p className="inspector__hint">Select an event to see its payload.</p>
          )}
        </div>
      </div>
    </section>
  );
}
