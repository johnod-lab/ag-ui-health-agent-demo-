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
 * Turns the AG-UI message list into the blocks the conversation renders.
 *
 * The client library keeps `agent.messages` up to date as events arrive: user,
 * assistant (text and tool calls), tool (results), activity and reasoning
 * messages. This module only decides how to show them:
 *
 *  - a tool call and its result become one block;
 *  - a tool call that is waiting for the user's approval carries the request;
 *  - the bookkeeping call the server adds for an approval is hidden;
 *  - reasoning the model repeats within one turn is shown once;
 *  - a progress card sits above the tool call that started it;
 *  - a result whose call never arrived is still shown, as it is.
 */
import type { Interrupt, Message } from '@ag-ui/client';

import { parseJson, rec, str, type Rec } from '../lib/read';

/** Calls the server adds for its own bookkeeping. They are not shown as tool cards. */
export const HIDDEN_TOOL_CALLS: ReadonlySet<string> = new Set(['adk_request_confirmation']);

/** The name a block gets when a result arrived for a call the page was never told about. */
export const UNANNOUNCED_CALL = 'unannounced_call';

export type ToolStatus = 'running' | 'done' | 'awaiting_approval' | 'stopped';

export interface ApprovalRequest {
  interruptId: string;
  message: string;
  /** What the tool asked to have confirmed, for building a form. */
  payload: Rec | null;
}

export interface UserBlock {
  kind: 'user';
  id: string;
  text: string;
}

export interface AssistantBlock {
  kind: 'assistant';
  id: string;
  text: string;
  streaming: boolean;
}

export interface ReasoningBlock {
  kind: 'reasoning';
  id: string;
  text: string;
  streaming: boolean;
}

export interface ToolBlock {
  kind: 'tool';
  /** The tool call id. */
  id: string;
  name: string;
  /** Parsed arguments, or undefined while they are still streaming in. */
  args: unknown;
  argsText: string;
  /** Parsed result, or undefined when there is none yet. */
  result: unknown;
  resultText: string | null;
  status: ToolStatus;
  approval: ApprovalRequest | null;
}

export interface ActivityBlock {
  kind: 'activity';
  id: string;
  activityType: string;
  content: Rec;
}

export type Block = UserBlock | AssistantBlock | ReasoningBlock | ToolBlock | ActivityBlock;

function textOf(content: unknown): string {
  if (typeof content === 'string') {
    return content;
  }
  if (Array.isArray(content)) {
    return content.map((part) => (rec(part)?.type === 'text' ? (str(rec(part)?.text) ?? '') : '')).join('');
  }
  return '';
}

/**
 * Finds the tool call an interrupt is about, and what it asks.
 *
 * The ADK bridge puts the original call and proposal under `metadata.adk`
 * (the interrupt's own id belongs to its bookkeeping call). The Antigravity
 * backend sets `toolCallId` directly and puts the proposal under
 * `metadata.proposal`. Anything else falls back to a plain approval card.
 */
export function readInterrupt(interrupt: Interrupt): { toolCallId: string | null; name: string | null; args: unknown; request: ApprovalRequest } {
  const metadata = rec(interrupt.metadata);
  const adk = rec(metadata?.adk);
  const original = rec(adk?.originalFunctionCall);
  const confirmation = rec(adk?.toolConfirmation);
  return {
    toolCallId: str(original?.id) ?? interrupt.toolCallId ?? null,
    name: str(original?.name),
    args: original?.args,
    request: {
      interruptId: interrupt.id,
      message: interrupt.message ?? str(confirmation?.hint) ?? 'The agent is asking for your approval.',
      payload: rec(confirmation?.payload) ?? rec(metadata?.proposal),
    },
  };
}

export function buildTranscript(messages: readonly Message[], interrupts: readonly Interrupt[], running: boolean): Block[] {
  // A call can have two results: "waiting for approval" from the run that asked,
  // then the real one from the run that resumed. The later one wins.
  const results = new Map<string, string>();
  const announced = new Set<string>();
  let lastUserIndex = -1;
  messages.forEach((message, index) => {
    if (message.role === 'tool') {
      results.set(message.toolCallId, textOf(message.content));
    } else if (message.role === 'user') {
      lastUserIndex = index;
    } else if (message.role === 'assistant') {
      for (const call of message.toolCalls ?? []) {
        announced.add(call.id);
      }
    }
  });

  const open = interrupts.map(readInterrupt);
  const approvals = new Map<string, ApprovalRequest>();
  for (const item of open) {
    if (item.toolCallId) {
      approvals.set(item.toolCallId, item.request);
    }
  }

  const blocks: Block[] = [];
  const shownCalls = new Set<string>();
  let turnReasoning: ReasoningBlock[] = [];

  messages.forEach((message, index) => {
    switch (message.role) {
      case 'user':
        turnReasoning = [];
        blocks.push({ kind: 'user', id: message.id, text: textOf(message.content) });
        break;

      case 'assistant': {
        const text = textOf(message.content);
        if (text.trim() !== '') {
          blocks.push({ kind: 'assistant', id: message.id, text, streaming: false });
        }
        for (const call of message.toolCalls ?? []) {
          if (HIDDEN_TOOL_CALLS.has(call.function.name)) {
            continue;
          }
          const resultText = results.get(call.id) ?? null;
          const approval = approvals.get(call.id) ?? null;
          let status: ToolStatus;
          if (approval) {
            status = 'awaiting_approval';
          } else if (resultText !== null) {
            status = 'done';
          } else {
            // Only a call from the current turn can still be running. One left
            // without a result by an earlier turn was cut short by Stop.
            status = running && index > lastUserIndex ? 'running' : 'stopped';
          }
          shownCalls.add(call.id);
          blocks.push({
            kind: 'tool',
            id: call.id,
            name: call.function.name,
            args: parseJson(call.function.arguments),
            argsText: call.function.arguments,
            result: resultText === null ? undefined : parseJson(resultText),
            resultText,
            status,
            approval,
          });
        }
        break;
      }

      case 'reasoning': {
        const text = message.content.trim();
        if (text === '') {
          break;
        }
        // The model's thought summary for the final answer repeats the tail of
        // the summary it gave while calling tools. Show each thought once.
        const containing = turnReasoning.find((block) => block.text.includes(text));
        if (containing) {
          break;
        }
        const contained = turnReasoning.find((block) => text.includes(block.text));
        if (contained) {
          contained.text = text;
          break;
        }
        const block: ReasoningBlock = { kind: 'reasoning', id: message.id, text, streaming: false };
        turnReasoning.push(block);
        blocks.push(block);
        break;
      }

      case 'activity': {
        const block: ActivityBlock = { kind: 'activity', id: message.id, activityType: message.activityType, content: rec(message.content) ?? {} };
        // The client library files an activity message right after the tool call that
        // started it. Progress reads better above that call's result than below it.
        const previous = blocks[blocks.length - 1];
        if (previous?.kind === 'tool') {
          blocks.splice(blocks.length - 1, 0, block);
        } else {
          blocks.push(block);
        }
        break;
      }

      case 'tool': {
        // A result is normally attached to its call, above. The demo's server announces every
        // call before its result (app/agui/bridge.py), so a result with no call should not reach
        // the page. If one does, it is shown as it is rather than dropped: nothing the agent did
        // should be hidden.
        const id = message.toolCallId;
        if (!announced.has(id) && !approvals.has(id) && !shownCalls.has(id)) {
          const resultText = results.get(id) ?? textOf(message.content);
          shownCalls.add(id);
          blocks.push({ kind: 'tool', id, name: UNANNOUNCED_CALL, args: undefined, argsText: '', result: parseJson(resultText), resultText, status: 'done', approval: null });
        }
        break;
      }

      default:
        // System and developer messages are not shown.
        break;
    }
  });

  // An approval whose call is not in the message list still has to be answerable.
  for (const item of open) {
    if (!item.toolCallId || !shownCalls.has(item.toolCallId)) {
      blocks.push({
        kind: 'tool',
        id: item.toolCallId ?? item.request.interruptId,
        name: item.name ?? 'approval',
        args: item.args,
        argsText: item.args === undefined ? '' : JSON.stringify(item.args),
        result: undefined,
        resultText: null,
        status: 'awaiting_approval',
        approval: item.request,
      });
    }
  }

  const last = blocks[blocks.length - 1];
  if (running && last && (last.kind === 'assistant' || last.kind === 'reasoning')) {
    last.streaming = true;
  }
  return blocks;
}
