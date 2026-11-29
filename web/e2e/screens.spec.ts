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
 * Walks through the demo once, against the real server and model, and saves the
 * screenshots the documentation uses (docs/screens). Every image is a capture
 * of the running app; nothing is staged or edited.
 *
 *   npx playwright test --project=screens
 */
import path from 'node:path';

import { expect, test, type Locator } from '@playwright/test';

import { ask, conversation, eventRows, inspector, openApp, send, toolCards, turnFinished } from './helpers';

const OUT = path.resolve(import.meta.dirname, '../../docs/screens');

test.use({ deviceScaleFactor: 2 });

test('captures the walkthrough', async ({ page }) => {
  test.setTimeout(900_000);
  const ready = () => page.evaluate(() => document.fonts.ready);
  const shot = async (name: string) => {
    await ready();
    // Earlier close-ups scroll the side columns; a full-page capture starts from their top.
    await page.evaluate(() => document.querySelectorAll('.column').forEach((column) => column.scrollTo(0, 0)));
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  };
  // A close-up of one part of the page: its top is brought to the top of whatever scrolls it,
  // and the part that is on screen is captured. (A screenshot of the whole element would, for
  // one taller than its column, include whatever is drawn beyond the column's edge.)
  const detail = async (name: string, target: Locator) => {
    await ready();
    const clip = await target.evaluate((element) => {
      element.scrollIntoView({ block: 'start', inline: 'nearest' });
      const box = element.getBoundingClientRect();
      let [left, top, right, bottom] = [Math.max(box.left, 0), Math.max(box.top, 0), Math.min(box.right, window.innerWidth), Math.min(box.bottom, window.innerHeight)];
      for (let parent = element.parentElement; parent; parent = parent.parentElement) {
        const style = getComputedStyle(parent);
        if (style.overflowX !== 'visible' || style.overflowY !== 'visible') {
          const edge = parent.getBoundingClientRect();
          [left, top, right, bottom] = [Math.max(left, edge.left), Math.max(top, edge.top), Math.min(right, edge.right), Math.min(bottom, edge.bottom)];
        }
      }
      return { x: left, y: top, width: right - left, height: bottom - top };
    });
    expect(clip.width, `${name} has no visible width`).toBeGreaterThan(40);
    expect(clip.height, `${name} has no visible height`).toBeGreaterThan(40);
    await page.screenshot({ path: path.join(OUT, `${name}.png`), clip });
  };

  await openApp(page);
  await shot('01-start');

  // A question answered with a tool result drawn as a chart, and the agent pointing the main chart.
  await ask(page, 'How did I sleep this week?');
  // What the walkthrough says about this screen is checked before it is captured.
  const nights = toolCards(page).filter({ hasText: 'Sleep by night' });
  await expect(nights).toBeVisible();
  await expect(toolCards(page).filter({ hasText: 'Highlight on the chart' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Sleep' })).toContainText('shown by the agent');
  await expect(eventRows(page, 'RunAgentInput')).toHaveCount(2);
  await nights.evaluate((element) => element.scrollIntoView({ block: 'start' }));
  await shot('02-answer-with-chart');

  // A full check: progress arrives while the agent works, findings arrive as alerts.
  await send(page, 'Is anything unusual this month?');
  const progress = conversation(page).getByRole('article', { name: 'Health check progress' });
  await expect(progress.getByRole('listitem')).toHaveCount(2, { timeout: 90_000 });
  await shot('03-check-in-progress');
  await turnFinished(page, 200_000);
  await expect(progress.getByRole('listitem')).toHaveCount(4);
  await expect(page.locator('#alerts-toast')).toContainText('5 new alerts');
  await expect(page.getByRole('button', { name: /^Sleep\b.*1 alert/ })).toBeVisible();
  await shot('04-findings-and-alerts');
  await detail('04a-progress-card', progress);
  const sleepCheck = toolCards(page).filter({ hasText: 'Sleep check' });
  await sleepCheck.getByRole('heading', { name: /^Sleep check/ }).click();
  await detail('04c-check-card-open', sleepCheck);
  await sleepCheck.getByRole('heading', { name: /^Sleep check/ }).click();
  await detail('04b-alert-notification', page.locator('#alerts-toast'));
  await page.getByRole('button', { name: 'Close this notification' }).click();

  await eventRows(page, 'ACTIVITY_DELTA').last().click();
  await detail('05-inspector-activity-delta', inspector(page));
  await detail('05a-alerts-list', page.getByRole('region', { name: 'Alerts' }));

  // Shared state: the agent writes the plan, the user edits it.
  await ask(page, 'Plan my next week around what you found.', 200_000);
  const plan = page.getByRole('region', { name: /^Plan for the week of/ });
  await expect(plan).toContainText('Written by the agent');
  await expect(toolCards(page).filter({ hasText: 'written to the plan board' })).toBeVisible();
  await shot('06-plan-from-shared-state');
  await plan.getByRole('checkbox').first().check();
  await eventRows(page, 'STATE_DELTA').last().click();
  await detail('06a-plan-board', plan);
  await detail('06b-inspector-state-delta', inspector(page));

  // An approval: the run pauses, the user changes the number, the run resumes.
  await ask(page, 'Set my daily step goal to 9,000.');
  const request = toolCards(page).filter({ hasText: 'Needs your approval' });
  await expect(request).toContainText('from 8,000 to 9,000');
  await expect(page.getByRole('banner').getByRole('status')).toHaveText('Waiting for you');
  await shot('07-approval-request');
  await request.getByLabel('New target (steps)').fill('8500');
  await detail('07a-approval-card', request);
  await request.getByRole('button', { name: 'Approve 8,500' }).click();
  await turnFinished(page);
  await eventRows(page, 'RunAgentInput').last().click();
  await shot('08-approved-with-a-change');
  await detail('08a-goals', page.getByRole('region', { name: 'Goals' }));

  // The same state in the dark theme, and on a narrow screen.
  await page.getByRole('button', { name: 'Switch to dark theme' }).click();
  await shot('09-dark-theme');
  await page.setViewportSize({ width: 430, height: 900 });
  await shot('10-narrow-chat');
  await page.getByRole('navigation', { name: 'Sections' }).getByRole('button', { name: /^Vitals/ }).click();
  await shot('10a-narrow-vitals');
});
