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
 * The page's connection to the agent.
 *
 * It owns an AG-UI HttpAgent (one conversation thread) and turns what the
 * protocol delivers into React state:
 *
 *   messages           the conversation, kept current by the client library
 *   shared             the state the agent and the page both edit
 *   interrupts         approvals the agent is waiting for
 *   alerts             custom "health.alert" events
 *   log                every event received and every run input sent
 *
 * A "turn" can take several runs: when a run ends with calls to tools the page
 * offers, the page runs them and starts the next run with their results.
 */
import { HttpAgent, buildResumeArray, randomUUID, type AgentSubscriber, type Interrupt, type Message, type RunAgentParameters } from '@ag-ui/client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { parseJson, rec } from '../lib/read';
import { tokenHeaders } from '../lib/token';
import { readSharedState, type Goals, type Plan, type Reminder, type SharedState } from '../state/sharedState';
import { ALERT_EVENT, mergeAlert, readAlert, type HealthAlert } from './alerts';
import { appendEvent, appendRequest, type LogEntry } from './eventLog';
import { FRONTEND_TOOLS } from './frontendTools';
import { A2A_HANDOFF_EVENT, readHandoff, type A2AHandoff } from './handoffs';
import { MCP_PROVENANCE_EVENT, readProvenance, type ToolProvenance } from './provenance';

export type RunStatus = 'idle' | 'running' | 'awaiting_approval';

export interface AgentFailure {
  /** access: the token was refused. busy: rate limited. network: no answer. agent: the run itself failed. */
  kind: 'access' | 'busy' | 'network' | 'agent';
  message: string;
  detail?: string;
}

/** What the user decided about one approval request. `payload` carries any values they changed. */
export interface ApprovalAnswer {
  confirmed: boolean;
  payload?: Record<string, unknown>;
}

export interface PageContext {
  description: string;
  value: string;
}

export interface HealthAgentOptions {
  token: string;
  goalDefaults: Goals;
  /** Runs a tool the page offers to the agent and returns its result. */
  runFrontendTool: (name: string, args: unknown) => Record<string, unknown>;
  /** Asked at the start of every run: what the user is looking at, sent as AG-UI context. */
  describePage: () => PageContext[];
}

export interface HealthAgent {
  threadId: string;
  messages: Message[];
  shared: SharedState;
  status: RunStatus;
  interrupts: Interrupt[];
  /** Answers given so far when more than one approval is open; they are sent together. */
  answers: Record<string, ApprovalAnswer>;
  failure: AgentFailure | null;
  /** True when the user stopped the most recent run. */
  stopped: boolean;
  log: LogEntry[];
  alerts: HealthAlert[];
  /** MCP governance provenance keyed by tool call id, from custom `mcp.tool_provenance` events. */
  provenance: Record<string, ToolProvenance>;
  /** A2A specialist handoff traces keyed by tool call id (preserves pause -> resume sequences). */
  handoffs: Record<string, A2AHandoff[]>;
  /** Alerts that arrived since the notification was last dismissed. */
  freshAlertIds: string[];
  /** Counts STATE_DELTA events, so the page can show that the agent just changed shared state. */
  stateUpdates: number;
  send: (text: string) => void;
  stop: () => void;
  /** Runs the turn again after a failure, without adding a message. */
  retry: () => void;
  reset: () => void;
  answer: (interruptId: string, response: ApprovalAnswer) => void;
  editShared: (patch: { plan?: Plan; reminders?: Reminder[] }) => void;
  clearLog: () => void;
  dismissFreshAlerts: () => void;
}

type Outcome = { kind: 'success'; pendingToolCallIds: string[] } | { kind: 'interrupt' } | { kind: 'stopped' } | { kind: 'failed'; failure: AgentFailure };

const AGENT_URL = '/agent';

/** Most runs one turn may take. Each round of page-side tool calls adds a run. */
const MAX_RUNS_PER_TURN = 6;

function createAgent(token: string): HttpAgent {
  return new HttpAgent({ url: AGENT_URL, headers: tokenHeaders(token) });
}

function describeFailure(error: unknown): AgentFailure {
  const status = rec(error)?.status;
  const detail = error instanceof Error ? error.message : String(error);
  if (status === 401) {
    return { kind: 'access', message: 'The access token was not accepted.', detail };
  }
  if (status === 429) {
    return { kind: 'busy', message: 'Too many requests in a short time. Wait a minute, then try again.', detail };
  }
  if (status === 413) {
    return { kind: 'agent', message: 'This conversation has grown too large to send. Start a new conversation.', detail };
  }
  if (typeof status === 'number') {
    return { kind: 'agent', message: `The server answered ${status}.`, detail };
  }
  if (error instanceof TypeError) {
    return { kind: 'network', message: 'Could not reach the server. Check that it is still running.', detail };
  }
  return { kind: 'agent', message: 'The run could not be completed.', detail };
}

function snapshot(value: unknown): Record<string, unknown> {
  // The client keeps changing its message list; the log must show what was sent at the time.
  return structuredClone(value) as Record<string, unknown>;
}

export function useHealthAgent(options: HealthAgentOptions): HealthAgent {
  const optionsRef = useRef(options);
  useEffect(() => {
    optionsRef.current = options;
  });

  const [agent, setAgent] = useState(() => createAgent(options.token));
  /** The agent of the current conversation. Work started for an earlier one checks this and stands down. */
  const agentRef = useRef(agent);
  /** The agent that has a turn in progress, if any. */
  const busyRef = useRef<HttpAgent | null>(null);

  const [messages, setMessages] = useState<Message[]>([]);
  const [rawState, setRawState] = useState<unknown>(null);
  const [status, setStatus] = useState<RunStatus>('idle');
  const [interrupts, setInterrupts] = useState<Interrupt[]>([]);
  const [answers, setAnswers] = useState<Record<string, ApprovalAnswer>>({});
  const answersRef = useRef<Record<string, ApprovalAnswer>>({});
  const [failure, setFailure] = useState<AgentFailure | null>(null);
  const [stopped, setStopped] = useState(false);
  const [alerts, setAlerts] = useState<HealthAlert[]>([]);
  const alertsRef = useRef<HealthAlert[]>([]);
  const [provenance, setProvenance] = useState<Record<string, ToolProvenance>>({});
  const [handoffs, setHandoffs] = useState<Record<string, A2AHandoff[]>>({});
  const [freshAlertIds, setFreshAlertIds] = useState<string[]>([]);
  const [stateUpdates, setStateUpdates] = useState(0);

  // The event log can grow by dozens of entries a second while text streams, so
  // it is collected in a ref and published to React at most once per frame.
  const [log, setLog] = useState<LogEntry[]>([]);
  const logRef = useRef<LogEntry[]>([]);
  const frameRef = useRef<number | null>(null);
  const counters = useRef({ seq: 0, run: 0, startedAt: 0 });
  const publishLog = useCallback(() => {
    if (frameRef.current === null) {
      frameRef.current = requestAnimationFrame(() => {
        frameRef.current = null;
        setLog(logRef.current);
      });
    }
  }, []);
  useEffect(
    () => () => {
      if (frameRef.current !== null) {
        cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
    },
    [],
  );

  // The client library applies events to agent.messages and agent.state; mirror both into React.
  useEffect(() => {
    const subscription = agent.subscribe({
      onMessagesChanged: ({ messages: next }) => {
        setMessages([...next] as Message[]);
      },
      onStateChanged: ({ state }) => {
        setRawState(state);
      },
    });
    return () => subscription.unsubscribe();
  }, [agent]);

  const runOnce = useCallback(
    async (target: HttpAgent, parameters: RunAgentParameters): Promise<Outcome> => {
      const live = () => agentRef.current === target;
      const seen: { outcome: Outcome | null } = { outcome: null };
      const subscriber: AgentSubscriber = {
        onRunInitialized: ({ input }) => {
          if (!live()) return;
          const c = counters.current;
          c.run += 1;
          c.seq += 1;
          c.startedAt = performance.now();
          logRef.current = appendRequest(logRef.current, snapshot(input), { seq: c.seq, run: c.run });
          publishLog();
        },
        onEvent: ({ event }) => {
          if (!live()) return;
          const c = counters.current;
          c.seq += 1;
          logRef.current = appendEvent(logRef.current, event as unknown as Record<string, unknown>, {
            seq: c.seq,
            at: Math.round(performance.now() - c.startedAt),
            run: c.run,
          });
          publishLog();
        },
        onStateDeltaEvent: () => {
          if (live()) setStateUpdates((count) => count + 1);
        },
        onStateSnapshotEvent: ({ event }) => {
          if (!live()) return;
          const state = rec(event.snapshot);
          if (state && (state.plan !== undefined || state.goals !== undefined || state.reminders !== undefined)) {
            setStateUpdates((count) => count + 1);
          }
        },
        onCustomEvent: ({ event }) => {
          if (!live()) return;
          if (event.name === MCP_PROVENANCE_EVENT) {
            const prov = readProvenance(event.value);
            if (prov) {
              setProvenance((current) => ({ ...current, [prov.toolCallId]: prov }));
            }
            return;
          }
          if (event.name === A2A_HANDOFF_EVENT) {
            const handoff = readHandoff(event.value);
            if (handoff) {
              setHandoffs((current) => ({
                ...current,
                [handoff.toolCallId]: [...(current[handoff.toolCallId] ?? []), handoff],
              }));
            }
            return;
          }
          if (event.name !== ALERT_EVENT) return;
          const alert = readAlert(event.value);
          if (!alert) return;
          const merged = mergeAlert(alertsRef.current, alert);
          alertsRef.current = merged.alerts;
          setAlerts(merged.alerts);
          if (merged.added) {
            setFreshAlertIds((ids) => [...ids, alert.id]);
          }
        },
        onRunFinishedEvent: (finished) => {
          if (finished.outcome === 'success') {
            seen.outcome = { kind: 'success', pendingToolCallIds: finished.pendingToolCallIds };
          } else if (finished.outcome === 'interrupt') {
            seen.outcome = { kind: 'interrupt' };
          } else {
            seen.outcome = { kind: 'stopped' };
          }
        },
        onRunErrorEvent: ({ event }) => {
          // Stopping a run surfaces as a RUN_ERROR with code "abort", produced by the client itself.
          seen.outcome =
            event.code === 'abort'
              ? { kind: 'stopped' }
              : { kind: 'failed', failure: { kind: 'agent', message: 'The agent ran into a problem.', detail: [event.code, event.message].filter(Boolean).join(': ') } };
        },
      };
      try {
        await target.runAgent(parameters, subscriber);
      } catch (error) {
        seen.outcome = { kind: 'failed', failure: describeFailure(error) };
      }
      return seen.outcome ?? { kind: 'failed', failure: { kind: 'agent', message: 'The run ended without saying how it finished.' } };
    },
    [publishLog],
  );

  const runPageTool = useCallback((target: HttpAgent, toolCallId: string): Record<string, unknown> => {
    for (const message of target.messages) {
      const call = message.role === 'assistant' ? message.toolCalls?.find((candidate) => candidate.id === toolCallId) : undefined;
      if (call) {
        return optionsRef.current.runFrontendTool(call.function.name, parseJson(call.function.arguments));
      }
    }
    return { status: 'error', error: 'The page could not find that tool call.' };
  }, []);

  const runTurn = useCallback(
    async (first: RunAgentParameters) => {
      const target = agentRef.current;
      if (busyRef.current === target) {
        return;
      }
      busyRef.current = target;
      setStatus('running');
      setFailure(null);
      setStopped(false);
      try {
        let next: RunAgentParameters | null = first;
        for (let runs = 1; next; runs += 1) {
          const parameters: RunAgentParameters = { ...next, tools: FRONTEND_TOOLS, context: optionsRef.current.describePage() };
          next = null;
          const outcome = await runOnce(target, parameters);
          if (agentRef.current !== target) {
            return; // a new conversation was started while this run was in flight
          }
          if (outcome.kind === 'failed') {
            setFailure(outcome.failure);
          } else if (outcome.kind === 'stopped') {
            setStopped(true);
          } else if (outcome.kind === 'success' && outcome.pendingToolCallIds.length > 0) {
            // The run ended with calls to tools the page offers. Run them here and send the results back.
            if (runs >= MAX_RUNS_PER_TURN) {
              setFailure({ kind: 'agent', message: 'The agent kept asking the page to do things without answering, so the page stopped the turn.' });
            } else {
              for (const toolCallId of outcome.pendingToolCallIds) {
                target.addMessage({ id: randomUUID(), role: 'tool', toolCallId, content: JSON.stringify(runPageTool(target, toolCallId)) });
              }
              next = {};
            }
          }
        }
      } finally {
        if (busyRef.current === target) {
          busyRef.current = null;
        }
        if (agentRef.current === target) {
          // The client library is the authority on which approvals are still open.
          const open = [...target.pendingInterrupts];
          setInterrupts(open);
          setStatus(open.length > 0 ? 'awaiting_approval' : 'idle');
        }
      }
    },
    [runOnce, runPageTool],
  );

  const send = useCallback(
    (text: string) => {
      const clean = text.trim();
      const target = agentRef.current;
      if (clean === '' || busyRef.current === target || target.pendingInterrupts.length > 0) {
        return;
      }
      target.addMessage({ id: randomUUID(), role: 'user', content: clean });
      void runTurn({});
    },
    [runTurn],
  );

  const retry = useCallback(() => {
    const target = agentRef.current;
    if (busyRef.current !== target && target.pendingInterrupts.length === 0) {
      void runTurn({});
    }
  }, [runTurn]);

  const stop = useCallback(() => {
    const target = agentRef.current;
    if (busyRef.current === target) {
      target.abortRun();
    }
  }, []);

  const answer = useCallback(
    (interruptId: string, response: ApprovalAnswer) => {
      const target = agentRef.current;
      const open = target.pendingInterrupts;
      if (busyRef.current === target || !open.some((interrupt) => interrupt.id === interruptId)) {
        return;
      }
      const all = { ...answersRef.current, [interruptId]: response };
      answersRef.current = all;
      setAnswers(all);
      if (!open.every((interrupt) => all[interrupt.id])) {
        return; // every open request must be answered in the same resume
      }
      const resume = buildResumeArray(
        [...open],
        Object.fromEntries(open.map((interrupt) => [interrupt.id, { status: 'resolved' as const, payload: all[interrupt.id] }])),
      );
      answersRef.current = {};
      setAnswers({});
      setInterrupts([]);
      void runTurn({ resume });
    },
    [runTurn],
  );

  const editShared = useCallback((patch: { plan?: Plan; reminders?: Reminder[] }) => {
    const target = agentRef.current;
    if (busyRef.current === target) {
      return; // the state snapshot at the end of the run would overwrite the edit
    }
    // The edit lives in agent.state, which the next run sends to the agent as RunAgentInput.state.
    target.setState({ ...(rec(target.state) ?? {}), ...patch });
    setRawState(target.state);
  }, []);

  const reset = useCallback(() => {
    const previous = agentRef.current;
    if (busyRef.current === previous) {
      previous.abortRun();
    }
    const next = createAgent(optionsRef.current.token);
    agentRef.current = next;
    busyRef.current = null;
    answersRef.current = {};
    alertsRef.current = [];
    logRef.current = [];
    counters.current = { seq: 0, run: 0, startedAt: 0 };
    setAgent(next);
    setMessages([]);
    setRawState(null);
    setStatus('idle');
    setInterrupts([]);
    setAnswers({});
    setFailure(null);
    setStopped(false);
    setAlerts([]);
    setProvenance({});
    setHandoffs({});
    setFreshAlertIds([]);
    setStateUpdates(0);
    setLog([]);
  }, []);

  const clearLog = useCallback(() => {
    logRef.current = [];
    setLog([]);
  }, []);

  const dismissFreshAlerts = useCallback(() => {
    setFreshAlertIds([]);
  }, []);

  const goalDefaults = options.goalDefaults;
  const shared = useMemo(() => readSharedState(rawState, goalDefaults), [rawState, goalDefaults]);

  return useMemo(
    () => ({
      threadId: agent.threadId,
      messages,
      shared,
      status,
      interrupts,
      answers,
      failure,
      stopped,
      log,
      alerts,
      provenance,
      handoffs,
      freshAlertIds,
      stateUpdates,
      send,
      stop,
      retry,
      reset,
      answer,
      editShared,
      clearLog,
      dismissFreshAlerts,
    }),
    [agent, messages, shared, status, interrupts, answers, failure, stopped, log, alerts, provenance, handoffs, freshAlertIds, stateUpdates, send, stop, retry, reset, answer, editShared, clearLog, dismissFreshAlerts],
  );
}
