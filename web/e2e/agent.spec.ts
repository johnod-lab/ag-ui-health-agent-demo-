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
 * The app with the agent in the loop: the real server, the real model.
 *
 * What the model writes varies from run to run, so these tests check structure:
 * which cards appear, what state changes, which protocol events arrive. Where a
 * number is fixed by the synthetic dataset or by what the user typed, they check
 * that too.
 */
import { expect, test } from '@playwright/test';

import { ask, conversation, eventRows, inspector, messageBox, openApp, replies, runStatus, send, toolCards, turnFinished, watchForProblems } from './helpers';

const STATE_WRITE_EVENT = process.env.HEALTH_DEMO_BACKEND === 'antigravity' ? 'STATE_SNAPSHOT' : 'STATE_DELTA';

test('streams an answer and draws the tool result', async ({ page }) => {
  const problems = watchForProblems(page);
  await openApp(page);

  await send(page, 'How did I sleep over the last 7 nights?');
  // While a run is active, Stop takes the place of Send.
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Send' })).toHaveCount(0);
  await turnFinished(page);

  await expect(conversation(page).getByRole('article', { name: 'You said' })).toHaveText('How did I sleep over the last 7 nights?');
  await expect(toolCards(page)).not.toHaveCount(0);
  await expect(conversation(page).getByText('The tool reported a problem')).toHaveCount(0);
  await expect(conversation(page).getByText('Waiting for the result')).toHaveCount(0);
  // The answer quotes numbers, and they come from the tool: the 7-night average in the dataset is 7.3 h.
  await expect(replies(page).last()).toContainText('7.3');
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible();

  for (const type of ['RunAgentInput', 'RUN_STARTED', 'TOOL_CALL_START', 'TOOL_CALL_ARGS', 'TOOL_CALL_END', 'TOOL_CALL_RESULT', 'TEXT_MESSAGE_START', 'TEXT_MESSAGE_CONTENT', 'TEXT_MESSAGE_END', 'RUN_FINISHED']) {
    await expect(eventRows(page, type), `${type} should appear in the inspector`).not.toHaveCount(0);
  }
  await expect(eventRows(page, 'RUN_ERROR')).toHaveCount(0);

  // Everything the agent called is on the page: one card for each call, and no result without its call.
  // (This holds even when the agent asks for the chart highlight in the same step as the data.)
  const started = await eventRows(page, 'TOOL_CALL_START').count();
  await expect(toolCards(page)).toHaveCount(started);
  expect(await eventRows(page, 'TOOL_CALL_RESULT').count()).toBeLessThanOrEqual(started);

  // Selecting an earlier event shows its payload and keeps the row in view: the list only follows new events.
  const firstEvent = eventRows(page, 'RUN_STARTED').first();
  await firstEvent.click();
  await expect(firstEvent).toHaveAttribute('aria-pressed', 'true');
  await expect(inspector(page).getByLabel('Payload of RUN_STARTED')).toContainText('"threadId"');
  await expect(firstEvent).toBeInViewport();
  expect(problems).toEqual([]);
});

test('lets the agent point the main chart at a date range', async ({ page }) => {
  await openApp(page);
  await ask(page, 'Highlight my steps from November 3 to November 23 on the chart.');

  // The tool ran in the browser: the chart switched to steps and shows the range.
  await expect(page.getByRole('heading', { name: 'Steps', level: 2 })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Steps' })).toContainText('Nov 3 – 23');
  await expect(page.getByRole('region', { name: 'Steps' })).toContainText('shown by the agent');
  const card = toolCards(page).filter({ hasText: 'frontend tool' });
  await expect(card).toContainText('is highlighted on the main chart');

  // A frontend tool takes two runs: one that ends with the call, one that carries the result back.
  await expect(eventRows(page, 'RunAgentInput')).toHaveCount(2);
  await eventRows(page, 'RunAgentInput').nth(1).click();
  const payload = inspector(page).getByLabel('Payload of RunAgentInput');
  await expect(payload).toContainText('"role": "tool"');
  await expect(payload).toContainText('"name": "focus_chart"');

  await page.getByRole('region', { name: 'Steps' }).getByRole('button', { name: 'Clear' }).click();
  await expect(page.getByRole('region', { name: 'Steps' })).not.toContainText('shown by the agent');
});

test('stops a reply and carries on afterwards', async ({ page }) => {
  await openApp(page);
  await send(page, 'Explain what heart rate variability is, in about 250 words.');
  await expect(replies(page).first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: 'Stop' }).click();

  await expect(conversation(page).getByText('You stopped this reply.')).toBeVisible();
  await expect(runStatus(page)).toHaveText('Ready');
  // textContent, because that is what toHaveText compares: innerText would put a line break between paragraphs.
  const cutShort = (await replies(page).first().textContent()) ?? '';
  expect(cutShort.trim().length).toBeGreaterThan(0);

  await ask(page, 'In one sentence: how many steps did I take yesterday?');
  await expect(conversation(page).getByText('You stopped this reply.')).toHaveCount(0);
  await expect(conversation(page).getByRole('alert')).toHaveCount(0);
  // The stopped text stays as it was, and the new question gets its own answer with a number in it.
  await expect(replies(page).first()).toHaveText(cutShort);
  await expect(replies(page).last()).toContainText(/\d/);
});

test('shows live progress, raises alerts and sums up a full check', async ({ page }) => {
  const problems = watchForProblems(page);
  await openApp(page);
  await ask(page, 'Is anything unusual in my data this month?', 200_000);

  // Progress arrived as activity events: one row per area, all finished.
  const progress = conversation(page).getByRole('article', { name: 'Health check progress' });
  await expect(progress.getByRole('listitem')).toHaveCount(4);
  for (const area of ['Sleep', 'Heart', 'Activity', 'Blood pressure']) {
    await expect(progress.getByRole('listitem').filter({ hasText: new RegExp(`^${area}`) })).toContainText(/to review|In range/);
  }
  await expect(progress).not.toContainText('Checking…');

  // Each check also has its own card, folded to one line until it is opened.
  const sleepCheck = toolCards(page).filter({ hasText: 'Sleep check' });
  await expect(sleepCheck).toContainText('1 to review');
  // Matched exactly, because the raw JSON on the same card holds the same words.
  const finding = sleepCheck.getByText('9 short nights in a row', { exact: true });
  await expect(finding).toBeHidden();
  await sleepCheck.getByRole('heading', { name: /^Sleep check/ }).click();
  await expect(finding).toBeVisible();
  await expect(sleepCheck).toContainText('Nov 9 – 17');

  // Findings arrived as custom events, outside the conversation: a list, badges, and one notification.
  const alerts = page.getByRole('region', { name: 'Alerts' });
  await expect(alerts.getByRole('listitem').filter({ hasText: /short nights in a row/ })).toBeVisible();
  expect(await alerts.getByRole('listitem').count()).toBeGreaterThanOrEqual(3);
  await expect(page.getByRole('button', { name: /^Sleep\b.*1 alert/ })).toBeVisible();
  const notifications = page.getByRole('region', { name: 'Notifications' });
  await expect(notifications).toContainText(/new alerts?/);
  await notifications.getByRole('button', { name: 'Close this notification' }).click();
  await expect(notifications.getByText(/new alerts?/)).toHaveCount(0);
  expect(await alerts.getByRole('listitem').count()).toBeGreaterThanOrEqual(3);

  // An alert can point the chart at its dates.
  await alerts.getByRole('listitem').filter({ hasText: /short nights in a row/ }).getByRole('button', { name: 'Show on chart' }).click();
  await expect(page.getByRole('region', { name: 'Sleep' })).toContainText('Nov 9 – 17');

  await expect(replies(page).last()).toContainText(/Nov(ember)? 9/);
  for (const type of ['ACTIVITY_SNAPSHOT', 'ACTIVITY_DELTA', 'STEP_STARTED', 'STEP_FINISHED', 'CUSTOM']) {
    await expect(eventRows(page, type), `${type} should appear in the inspector`).not.toHaveCount(0);
  }
  await expect(eventRows(page, 'ACTIVITY_SNAPSHOT')).toHaveCount(1);
  await expect(eventRows(page, 'STEP_STARTED')).toHaveCount(4);
  await expect(eventRows(page, 'STEP_FINISHED')).toHaveCount(4);
  expect(problems).toEqual([]);
});

test('fills the plan board through shared state and sends the user’s edits back', async ({ page }) => {
  await openApp(page);
  await ask(page, 'Plan my next week. Keep it to five small items.', 200_000);

  const plan = page.getByRole('region', { name: /^Plan for the week of/ });
  const boxes = plan.getByRole('checkbox');
  expect(await boxes.count()).toBeGreaterThanOrEqual(4);
  await expect(plan).toContainText('Written by the agent');
  await expect(eventRows(page, STATE_WRITE_EVENT)).not.toHaveCount(0);
  await expect(toolCards(page).filter({ hasText: 'written to the plan board' })).toBeVisible();

  // The user edits the board: tick the first item, rename the second.
  const tickedTitle = ((await boxes.first().evaluate((box: HTMLInputElement) => box.labels?.[0]?.textContent)) ?? '').trim();
  expect(tickedTitle).not.toBe('');
  await boxes.first().check();
  await expect(plan).toContainText('Edited by you');
  await plan.getByRole('button', { name: /^Edit “/ }).nth(1).click();
  await plan.getByLabel('Title of this plan item').fill('Walk the dog twice');
  await plan.getByRole('button', { name: 'Save' }).click();
  await expect(plan.getByRole('checkbox', { name: 'Walk the dog twice' })).toBeVisible();

  await ask(page, 'Look at my plan as it is now. Which item did I rename? Quote its title exactly.');

  // The edit travelled in the state of the run input the page sent.
  await eventRows(page, 'RunAgentInput').last().click();
  const payload = inspector(page).getByLabel('Payload of RunAgentInput');
  await expect(payload).toContainText('"updated_by": "user"');
  await expect(payload).toContainText('"title": "Walk the dog twice"');
  await expect(payload).toContainText('"done": true');
  // And the agent read it.
  await expect(replies(page).last()).toContainText('Walk the dog twice');
  // A model sometimes saves the plan again to answer a question about it. Say whether this run did:
  // it is the first thing to know if the checks below fail.
  const saves = await toolCards(page).filter({ hasText: 'written to the plan board' }).count();
  console.log(`[e2e] plan board: the agent saved the plan ${saves === 1 ? 'once, when asked for it' : `${saves} times, the later ones unasked`}`);
  // The agent's run did not undo what the user did, whether or not the agent saved the plan again
  // on the way (it sometimes does): the renamed item is still there, and the ticked item is still ticked.
  await expect(plan.getByRole('checkbox', { name: 'Walk the dog twice' })).toBeVisible();
  await expect(plan.getByRole('checkbox', { name: tickedTitle, exact: true })).toBeChecked();
});

test('asks before changing a goal, and saves the number the user approves', async ({ page }) => {
  await openApp(page);
  const goals = page.getByRole('region', { name: 'Goals' });
  await expect(goals.getByRole('listitem').filter({ hasText: 'Steps' })).toContainText('8,000 a day');

  await ask(page, 'Set my daily step goal to 9,000.');
  await expect(runStatus(page)).toHaveText('Waiting for you');
  const card = toolCards(page).filter({ hasText: 'Needs your approval' });
  await expect(card).toContainText('Change your daily step goal from 8,000 to 9,000 steps?');
  // Nothing has changed yet, and the conversation waits for the answer.
  await expect(goals.getByRole('listitem').filter({ hasText: 'Steps' })).toContainText('8,000 a day');
  await expect(messageBox(page)).toBeDisabled();

  const target = card.getByLabel('New target (steps)');
  await expect(target).toHaveValue('9000');
  await target.fill('50000');
  await expect(card.getByRole('button', { name: /^Approve/ })).toBeDisabled();
  await target.fill('8500');
  await card.getByRole('button', { name: 'Approve 8,500' }).click();
  await turnFinished(page);

  await expect(runStatus(page)).toHaveText('Ready');
  await expect(goals.getByRole('listitem').filter({ hasText: 'Steps' })).toContainText('8,500 a day');
  const done = toolCards(page).filter({ hasText: 'Goal updated' });
  await expect(done).toContainText('from 8,000 to 8,500 steps a day');
  await expect(done).toContainText('You changed the number the agent proposed');
  await expect(messageBox(page)).toBeEnabled();

  // In protocol terms: the first run ended with an interrupt, and the answer went back as a resume.
  await expect(eventRows(page, 'RUN_FINISHED').filter({ hasText: 'outcome: interrupt' })).toHaveCount(1);
  await expect(eventRows(page, 'RunAgentInput').filter({ hasText: 'resume: 1 answer' })).toHaveCount(1);
  await expect(eventRows(page, STATE_WRITE_EVENT)).not.toHaveCount(0);

  // The chart's goal line follows the shared state.
  await page.getByRole('button', { name: /^Steps\b/ }).click();
  await expect(page.getByRole('region', { name: 'Steps' })).toContainText('Goal 8,500 steps');
});

test('adds nothing when the user declines, and the edited reminder when they approve', async ({ page }) => {
  await openApp(page);
  const reminders = page.getByRole('region', { name: 'Reminders' });

  await ask(page, 'Remind me to take my blood pressure pill at 8 in the morning, every day.');
  let card = toolCards(page).filter({ hasText: 'Needs your approval' });
  await expect(card.getByLabel('Time')).toHaveValue('08:00');
  await expect(card.getByLabel('Repeats')).toHaveValue('daily');
  await card.getByRole('button', { name: 'Decline' }).click();
  await turnFinished(page);
  await expect(toolCards(page).filter({ hasText: 'You declined' })).toContainText('No reminder was added');
  await expect(reminders).toContainText('None yet');

  await ask(page, 'I changed my mind. Please add that reminder after all.');
  card = toolCards(page).filter({ hasText: 'Needs your approval' });
  await card.getByLabel('Time').fill('07:30');
  await card.getByLabel('Repeats').selectOption('weekdays');
  await card.getByRole('button', { name: 'Approve with changes' }).click();
  await turnFinished(page);

  await expect(reminders.getByRole('listitem')).toHaveCount(1);
  await expect(reminders.getByRole('listitem')).toContainText('7:30 AM');
  await expect(reminders.getByRole('listitem')).toContainText('Weekdays');
  await expect(toolCards(page).filter({ hasText: 'Reminder added' })).toContainText('no notification is scheduled');
});

test('tells the agent what the user is looking at', async ({ page }) => {
  await openApp(page);
  await page.getByRole('button', { name: /^Resting heart rate\b/ }).click();
  await ask(page, 'What am I looking at on the chart right now? Answer in one sentence.');

  await eventRows(page, 'RunAgentInput').first().click();
  const payload = inspector(page).getByLabel('Payload of RunAgentInput');
  await expect(payload).toContainText('The main chart the user is looking at');
  await expect(payload).toContainText('Resting heart rate (measure \\"resting_hr\\"), the last 90 days.');
  await expect(replies(page).last()).toContainText(/resting heart rate/i);
});

test('starts over with a new thread', async ({ page }) => {
  await openApp(page);
  const before = await inspector(page).getByText(/thread/).innerText();
  await ask(page, 'In one sentence, what can you help me with?');
  await expect(replies(page)).not.toHaveCount(0);

  await page.getByRole('button', { name: 'New conversation' }).click();
  await expect(conversation(page).getByRole('heading', { name: 'Ask about the last 90 days' })).toBeVisible();
  await expect(inspector(page)).toContainText('0 events');
  expect(await inspector(page).getByText(/thread/).innerText()).not.toBe(before);
});
