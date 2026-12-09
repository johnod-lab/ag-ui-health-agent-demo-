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

import { useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';

import type { ChartFocus } from '../agent/frontendTools';
import type { A2AHandoff } from '../agent/handoffs';
import type { ToolProvenance } from '../agent/provenance';
import type { Block } from '../agent/transcript';
import type { AgentFailure, ApprovalAnswer, RunStatus } from '../agent/useHealthAgent';
import { Icon } from './Icon';
import { Markdown } from './Markdown';
import { ActivityCard, ToolCard } from './ToolCard';

export interface Suggestion {
  id: string;
  prompt: string;
  /** What the prompt shows off, in the protocol's own terms. */
  shows: string;
}

export const SUGGESTIONS: Suggestion[] = [
  { id: 'sleep', prompt: 'How did I sleep this week?', shows: 'Streaming text, a tool call, and the agent pointing the chart' },
  { id: 'scan', prompt: 'Is anything unusual this month?', shows: 'Live progress, steps, reasoning and alerts' },
  { id: 'plan', prompt: 'Plan my next week around what you found.', shows: 'Shared state: the plan board fills in' },
  { id: 'goal', prompt: 'Set my daily step goal to 9,000.', shows: 'An approval you can adjust before saying yes' },
  { id: 'reminder', prompt: 'Remind me to take my pill at 8 in the morning.', shows: 'An approval with editable fields' },
  { id: 'context', prompt: 'What am I looking at on the chart right now?', shows: 'Context the page sends with each message' },
];

interface ConversationProps {
  blocks: Block[];
  status: RunStatus;
  failure: AgentFailure | null;
  stopped: boolean;
  answers: Record<string, ApprovalAnswer>;
  provenance: Record<string, ToolProvenance>;
  handoffs: Record<string, A2AHandoff[]>;
  personaName: string;
  onSend: (text: string) => void;
  onStop: () => void;
  onRetry: () => void;
  onAnswer: (interruptId: string, response: ApprovalAnswer) => void;
  onShowOnChart: (focus: ChartFocus) => void;
}

function BlockView({
  block,
  running,
  answers,
  provenance,
  handoffs,
  onAnswer,
  onShowOnChart,
}: { block: Block; running: boolean } & Pick<ConversationProps, 'answers' | 'provenance' | 'handoffs' | 'onAnswer' | 'onShowOnChart'>) {
  switch (block.kind) {
    case 'user':
      return (
        <article className="msg msg--user enter" aria-label="You said">
          <p>{block.text}</p>
        </article>
      );
    case 'assistant':
      return (
        <article className={block.streaming ? 'msg msg--agent msg--streaming enter' : 'msg msg--agent enter'} aria-label="Health Companion said">
          <Markdown text={block.text} />
        </article>
      );
    case 'reasoning':
      return (
        <details className="thinking enter">
          <summary className="thinking__summary">
            <Icon name="psychology" />
            {block.streaming ? 'Thinking…' : 'Thought summary'}
            <span className="ptag">reasoning</span>
          </summary>
          <Markdown text={block.text} />
        </details>
      );
    case 'tool':
      return <ToolCard block={block} running={running} answers={answers} provenance={provenance[block.id]} handoffs={handoffs[block.id]} onAnswer={onAnswer} onShowOnChart={onShowOnChart} />;
    case 'activity':
      return <ActivityCard block={block} running={running} />;
  }
}

/** The conversation: what was said, what the agent did, and the box for the next message. */
export function Conversation({ blocks, status, failure, stopped, answers, provenance, handoffs, personaName, onSend, onStop, onRetry, onAnswer, onShowOnChart }: ConversationProps) {
  const [draft, setDraft] = useState('');
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const input = useRef<HTMLTextAreaElement>(null);
  const running = status === 'running';
  const waiting = status === 'awaiting_approval';
  const last = blocks[blocks.length - 1];
  // Between the user's message (or a finished tool call) and the next thing the agent says, show that it is working.
  const working = running && (!last || last.kind === 'user' || last.kind === 'activity' || (last.kind === 'tool' && last.status !== 'running'));

  // Keep the newest content in view while it streams in, unless the reader has scrolled up.
  // Only new content moves the view: a click on a card that changes something else on the
  // page must leave the conversation where it is.
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && pinned.current) {
      element.scrollTop = element.scrollHeight;
    }
  }, [blocks, working, status, failure, stopped, answers]);

  const send = (text: string) => {
    if (running || waiting || text.trim() === '') {
      return;
    }
    pinned.current = true;
    onSend(text);
    setDraft('');
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    send(draft);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      // Enter sends, Shift+Enter adds a line. While an input method editor is composing text
      // (Japanese, Chinese, Korean), Enter confirms the composition and must not send.
      event.preventDefault();
      if (event.nativeEvent.isComposing || event.keyCode === 229) {
        return;
      }
      event.currentTarget.form?.requestSubmit();
    }
  };

  return (
    <section className="panel chat" aria-labelledby="chat-title">
      <header className="panel__head">
        <h2 id="chat-title" className="panel__title">
          Conversation
        </h2>
        <p className="panel__meta">Gemini Flash · Agent Development Kit · AG-UI</p>
      </header>

      <div
        ref={scroller}
        className="chat__scroll"
        role="log"
        aria-label="Conversation with Health Companion"
        aria-busy={running}
        tabIndex={0}
        onScroll={(event) => {
          const element = event.currentTarget;
          pinned.current = element.scrollHeight - element.scrollTop - element.clientHeight < 80;
        }}
      >
        {blocks.length === 0 ? (
          <div className="welcome">
            <h3 className="welcome__title">Ask about the last 90 days</h3>
            <p className="welcome__text">
              You are trying this as {personaName}, a fictional person with a wearable and a home blood pressure cuff. Each suggestion shows a different part of the AG-UI protocol. Open the
              protocol inspector to watch the events as they arrive.
            </p>
            <ul className="welcome__grid list-reset">
              {SUGGESTIONS.map((suggestion) => (
                <li key={suggestion.id}>
                  <button type="button" id={`suggestion-${suggestion.id}-button`} className="suggestion" onClick={() => send(suggestion.prompt)}>
                    <span className="suggestion__prompt">{suggestion.prompt}</span>
                    <span className="suggestion__shows">{suggestion.shows}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <div className="chat__blocks">
            {blocks.map((block) => (
              <BlockView key={`${block.kind}:${block.id}`} block={block} running={running} answers={answers} provenance={provenance} handoffs={handoffs} onAnswer={onAnswer} onShowOnChart={onShowOnChart} />
            ))}
            {working && (
              <p className="working">
                <Icon name="progress_activity" className="spin" />
                Health Companion is working…
              </p>
            )}
            {stopped && !running && (
              <p className="note note--neutral">
                <Icon name="block" />
                You stopped this reply.
              </p>
            )}
            {failure && !running && (
              <div className="note note--attention" role="alert">
                <Icon name={failure.kind === 'network' ? 'cloud_off' : 'error'} />
                <div className="note__body">
                  <p className="note__title">{failure.message}</p>
                  {failure.detail && (
                    <details className="raw">
                      <summary className="raw__summary">Details</summary>
                      <pre className="raw__code">{failure.detail}</pre>
                    </details>
                  )}
                </div>
                {!waiting && (
                  <button type="button" id="retry-button" className="btn btn--small" onClick={onRetry}>
                    <Icon name="refresh" />
                    Try again
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {blocks.length > 0 && (
        <ul className="chips list-reset" aria-label="Things to try">
          {SUGGESTIONS.map((suggestion) => (
            <li key={suggestion.id}>
              <button type="button" id={`suggestion-${suggestion.id}-chip`} className="chip-button" disabled={running || waiting} onClick={() => send(suggestion.prompt)}>
                {suggestion.prompt}
              </button>
            </li>
          ))}
        </ul>
      )}

      <form className="composer" onSubmit={onSubmit}>
        <label htmlFor="message-input" className="visually-hidden">
          Message to Health Companion
        </label>
        <textarea
          ref={input}
          id="message-input"
          className="composer__input"
          value={draft}
          rows={1}
          maxLength={2000}
          placeholder={waiting ? 'Answer the request above to continue' : 'Ask about your sleep, heart, activity or blood pressure'}
          disabled={waiting}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKeyDown}
        />
        {running ? (
          <button type="button" id="stop-button" className="btn" onClick={onStop}>
            <Icon name="stop_circle" />
            Stop
          </button>
        ) : (
          <button type="submit" id="send-button" className="btn btn--primary" disabled={waiting || draft.trim() === ''}>
            <Icon name="send" />
            Send
          </button>
        )}
      </form>
      <p className="composer__hint">Enter sends · Shift+Enter adds a line · Synthetic data, not medical advice</p>
    </section>
  );
}
