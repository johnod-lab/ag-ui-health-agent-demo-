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

import { expect, type Locator, type Page } from '@playwright/test';

export function accessToken(): string {
  const token = process.env.HEALTH_DEMO_TOKEN;
  if (!token) {
    throw new Error('HEALTH_DEMO_TOKEN is not set. Run the tests through playwright.config.ts.');
  }
  return token;
}

/** Collects what a healthy page should never produce: console errors, uncaught errors, failed requests. */
export function watchForProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') {
      problems.push(`console error: ${message.text()}`);
    }
  });
  page.on('pageerror', (error) => problems.push(`uncaught error: ${String(error)}`));
  page.on('requestfailed', (request) => problems.push(`request failed: ${new URL(request.url()).pathname} ${request.failure()?.errorText ?? ''}`));
  return problems;
}

export async function openApp(page: Page): Promise<void> {
  await page.goto(`/#token=${accessToken()}`);
  await expect(page.getByRole('heading', { name: 'Health Companion', level: 1 })).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

export const conversation = (page: Page): Locator => page.getByRole('log', { name: 'Conversation with Health Companion' });
export const replies = (page: Page): Locator => conversation(page).getByRole('article', { name: 'Health Companion said' });
export const toolCards = (page: Page): Locator => conversation(page).getByRole('article', { name: /^Tool call:/ });
export const inspector = (page: Page): Locator => page.getByRole('region', { name: 'Protocol inspector' });
export const messageBox = (page: Page): Locator => page.getByLabel('Message to Health Companion');
/** The run status in the top bar: "Ready", "Working" or "Waiting for you". */
export const runStatus = (page: Page): Locator => page.getByRole('banner').getByRole('status');

/** A row in the protocol inspector for an event of this type. */
export const eventRows = (page: Page, type: string): Locator => inspector(page).getByRole('button', { name: new RegExp(`\\b${type}\\b`) });

/**
 * How far the page itself could scroll, in CSS pixels. The app fills the window and scrolls
 * inside its columns, so this should be 0 however much the columns hold.
 */
export const pageOverflow = (page: Page): Promise<number> =>
  page.evaluate(() => {
    const root = document.scrollingElement ?? document.documentElement;
    return root.scrollHeight - root.clientHeight;
  });

/**
 * Waits for the current turn to finish, whether it ended normally or is waiting for an approval.
 *
 * Every turn of every test is also checked for two things that must never happen: a result that
 * arrived without its call (the page shows one under this title), and a page that has become
 * scrollable because of what the turn added.
 */
export async function turnFinished(page: Page, timeout = 150_000): Promise<void> {
  await expect(runStatus(page)).toHaveText(/^(Ready|Waiting for you)$/, { timeout });
  await expect(conversation(page).getByRole('article', { name: 'Tool call: A result without its call' })).toHaveCount(0);
  expect(await pageOverflow(page), 'the page itself must not scroll').toBeLessThanOrEqual(1);
}

/** Types a message, sends it with Enter, and waits for the turn to start. */
export async function send(page: Page, text: string): Promise<void> {
  await messageBox(page).fill(text);
  await messageBox(page).press('Enter');
  await expect(runStatus(page)).toHaveText('Working');
}

/** Sends a message and waits for the agent to finish its turn. */
export async function ask(page: Page, text: string, timeout = 150_000): Promise<void> {
  await send(page, text);
  await turnFinished(page, timeout);
}
