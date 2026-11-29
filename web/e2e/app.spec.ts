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
 * The page on its own: access, layout, charts, theme, keyboard and editing.
 * These tests talk to the real server but never start an agent run.
 */
import { expect, test } from '@playwright/test';

import { accessToken, conversation, inspector, messageBox, openApp, pageOverflow, runStatus, watchForProblems } from './helpers';

test.describe('access', () => {
  test('asks for the access link when the address has no token', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Open this demo from its access link' })).toBeVisible();
    await expect(messageBox(page)).toHaveCount(0);
  });

  test('says so when the token is not the one the server issued', async ({ page }) => {
    await page.goto(`/#token=${'x'.repeat(43)}`);
    await expect(page.getByRole('heading', { name: 'This access link is no longer valid' })).toBeVisible();
    await expect(messageBox(page)).toHaveCount(0);
  });

  test('sends the token only in headers, and stores it nowhere', async ({ page }) => {
    const token = accessToken();
    const addresses: string[] = [];
    const withBearer: string[] = [];
    const withOwnHeader: string[] = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      addresses.push(url.pathname + url.search);
      if (request.headers().authorization === `Bearer ${token}`) {
        withBearer.push(url.pathname);
      }
      if (request.headers()['x-health-demo-token'] === token) {
        withOwnHeader.push(url.pathname);
      }
    });
    await openApp(page);
    await expect(page.getByRole('heading', { name: 'Vitals' })).toBeVisible();

    expect(addresses.length).toBeGreaterThan(3);
    expect(addresses.filter((address) => address.includes(token))).toEqual([]);
    expect(withBearer).toEqual(['/api/health']);
    expect(withOwnHeader).toEqual(['/api/health']);
    const stored = await page.evaluate(() => JSON.stringify([{ ...window.localStorage }, { ...window.sessionStorage }, document.cookie]));
    expect(stored).not.toContain(token);
  });

  test('is served with a strict content security policy', async ({ page }) => {
    const response = await page.goto(`/#token=${accessToken()}`);
    const headers = response?.headers() ?? {};
    const policy = headers['content-security-policy'] ?? '';
    expect(policy).toContain("default-src 'self'");
    expect(policy).toContain("script-src 'self'");
    expect(policy).toContain("frame-ancestors 'none'");
    expect(policy).not.toContain('unsafe-inline');
    expect(policy).not.toContain('unsafe-eval');
    expect(headers['x-content-type-options']).toBe('nosniff');
  });
});

test.describe('the page before any conversation', () => {
  test('shows the data, the standing notice, and nothing invented', async ({ page }) => {
    const problems = watchForProblems(page);
    await openApp(page);

    await expect(page.getByRole('banner').getByText('Synthetic data · Not medical advice')).toBeVisible();
    await expect(runStatus(page)).toHaveText('Ready');
    for (const measure of ['Sleep', 'Resting heart rate', 'Heart rate variability', 'Steps', 'Blood pressure', 'Blood oxygen']) {
      await expect(page.getByRole('button', { name: new RegExp(`^${measure}\\b`) })).toBeVisible();
    }
    // The dataset's last day is Nov 27, 2026; its readings are what the list shows as latest.
    await expect(page.getByRole('button', { name: /^Sleep\b/ })).toContainText('7.4');
    await expect(page.getByRole('button', { name: /^Blood pressure\b/ })).toContainText(/\d{3}\/\d{2}/);

    await expect(page.getByRole('region', { name: 'Alerts' })).toContainText('Nothing yet');
    await expect(page.getByRole('region', { name: /^Plan for the week of/ })).toContainText('No plan yet');
    await expect(page.getByRole('region', { name: 'Reminders' })).toContainText('None yet');
    await expect(page.getByRole('region', { name: 'Goals' })).toContainText('8,000 a day');
    await expect(inspector(page)).toContainText('0 events');
    await expect(conversation(page).getByRole('button')).toHaveCount(6);
    expect(problems).toEqual([]);
  });

  test('lets the reader explore the chart with the pointer-free controls', async ({ page }) => {
    await openApp(page);
    const chart = page.getByRole('slider', { name: /^Sleep by day/ });
    await expect(chart).toHaveAttribute('aria-valuetext', /Nov 27: 7\.4 h/);
    await chart.focus();
    await chart.press('ArrowLeft');
    await expect(chart).toHaveAttribute('aria-valuetext', /Nov 26: /);
    await chart.press('Home');
    await expect(chart).toHaveAttribute('aria-valuetext', /Aug 30: /);

    await page.getByRole('button', { name: /^Steps\b/ }).click();
    await expect(page.getByRole('button', { name: /^Steps\b/ })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('slider', { name: /^Steps by day/ })).toHaveAttribute('aria-valuetext', /Nov 27: [\d,]+ steps/);

    const thirty = page.getByRole('button', { name: '30 days' });
    await thirty.click();
    await expect(thirty).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('slider', { name: /^Steps by day/ }).press('Home');
    await expect(page.getByRole('slider', { name: /^Steps by day/ })).toHaveAttribute('aria-valuetext', /Oct 29: /);
  });

  test('gives every control a name and every field a label', async ({ page }) => {
    await openApp(page);
    const unnamedButtons = await page.locator('button').evaluateAll((buttons) => buttons.filter((button) => (button.getAttribute('aria-label') ?? button.textContent ?? '').trim() === '').length);
    expect(unnamedButtons).toBe(0);
    const unlabelledFields = await page
      .locator('input, select, textarea')
      .evaluateAll((fields) => fields.filter((field) => (field as HTMLInputElement).labels?.length === 0 && !field.getAttribute('aria-label')).map((field) => field.id || field.tagName));
    expect(unlabelledFields).toEqual([]);
    const ids = await page.locator('[id]').evaluateAll((elements) => elements.map((element) => element.id));
    expect(new Set(ids).size).toBe(ids.length);
  });

  test('sends on Enter but not on Shift+Enter or while text is being composed', async ({ page }) => {
    await openApp(page);
    const box = messageBox(page);
    await box.click();
    await page.keyboard.type('line one');
    await page.keyboard.press('Shift+Enter');
    await page.keyboard.type('line two');
    await expect(box).toHaveValue('line one\nline two');

    // An input method editor (Japanese, Chinese, Korean) confirms a word with Enter. That Enter must not send.
    await box.dispatchEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true });
    await expect(box).toHaveValue('line one\nline two');
    await expect(conversation(page).getByRole('article')).toHaveCount(0);
    await expect(runStatus(page)).toHaveText('Ready');
  });

  test('lets the user keep a plan by hand', async ({ page }) => {
    await openApp(page);
    const plan = page.getByRole('region', { name: /^Plan for the week of/ });
    await plan.getByLabel('Day for the new item').selectOption({ label: 'Wednesday' });
    await plan.getByLabel('New plan item').fill('Walk to the market');
    await plan.getByRole('button', { name: 'Add' }).click();

    await expect(plan.getByRole('heading', { name: 'Wed, Dec 2' })).toBeVisible();
    const item = plan.getByRole('checkbox', { name: 'Walk to the market' });
    await expect(item).not.toBeChecked();
    await expect(plan).toContainText('Edited by you');
    await item.check();
    await expect(plan).toContainText('1 of 1 done');

    await plan.getByRole('button', { name: 'Edit “Walk to the market”' }).click();
    await plan.getByLabel('Title of this plan item').fill('Walk to the market and back');
    await plan.getByRole('button', { name: 'Save' }).click();
    await expect(plan.getByRole('checkbox', { name: 'Walk to the market and back' })).toBeChecked();

    await plan.getByRole('button', { name: 'Remove “Walk to the market and back”' }).click();
    await expect(plan.getByRole('checkbox')).toHaveCount(0);
  });

  test('keeps the page itself still when a column holds more than fits', async ({ page }) => {
    await openApp(page);
    const plan = page.getByRole('region', { name: /^Plan for the week of/ });
    for (let n = 1; n <= 8; n++) {
      await plan.getByLabel('New plan item').fill(`Item ${n}, with a title long enough to wrap onto a second line`);
      await plan.getByRole('button', { name: 'Add', exact: true }).click();
    }
    await expect(plan.getByRole('checkbox')).toHaveCount(8);

    // The right column now scrolls. Bring its last card to the top, as following a link or moving focus can.
    const reminders = page.getByRole('region', { name: 'Reminders' });
    await reminders.evaluate((element) => element.scrollIntoView({ block: 'start' }));
    await expect(reminders).toBeInViewport();

    // The page around the column has not moved, and cannot.
    expect(await pageOverflow(page)).toBeLessThanOrEqual(1);
    await expect(page.getByRole('banner')).toBeInViewport({ ratio: 1 });
  });

  test('hides and shows the protocol inspector', async ({ page }) => {
    await openApp(page);
    const toggle = page.getByRole('button', { name: /^Protocol/ });
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(inspector(page)).toBeVisible();
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(inspector(page)).toHaveCount(0);
    await toggle.click();
    await expect(inspector(page)).toBeVisible();
  });

  test('shows one section at a time on a narrow screen', async ({ page }) => {
    await page.setViewportSize({ width: 820, height: 1000 });
    await openApp(page);
    const sections = page.getByRole('navigation', { name: 'Sections' });
    await expect(sections.getByRole('button', { name: 'Chat' })).toHaveAttribute('aria-current', 'page');
    await expect(messageBox(page)).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Vitals' })).toBeHidden();

    await sections.getByRole('button', { name: 'Vitals' }).click();
    await expect(page.getByRole('heading', { name: 'Vitals' })).toBeVisible();
    await expect(messageBox(page)).toBeHidden();

    await sections.getByRole('button', { name: 'Plan' }).click();
    await expect(page.getByRole('heading', { name: 'Goals' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Vitals' })).toBeHidden();
  });
});

test.describe('theme', () => {
  const scheme = (page: import('@playwright/test').Page) => page.evaluate(() => document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]')?.content);
  const stored = (page: import('@playwright/test').Page) => page.evaluate(() => window.localStorage.getItem('color-scheme'));
  const paper = (page: import('@playwright/test').Page) => page.evaluate(() => getComputedStyle(document.body).backgroundColor);

  test('follows the system, and remembers only a choice that differs from it', async ({ page }) => {
    await openApp(page); // the system (emulated) is light
    expect(await scheme(page)).toBe('light dark');
    expect(await stored(page)).toBeNull();
    const lightPaper = await paper(page);

    await page.getByRole('button', { name: 'Switch to dark theme' }).click();
    expect(await scheme(page)).toBe('dark');
    expect(await stored(page)).toBe('dark');
    const darkPaper = await paper(page);
    expect(darkPaper).not.toBe(lightPaper);

    // The choice survives a reload, applied before the app starts.
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Health Companion', level: 1 })).toBeVisible();
    expect(await scheme(page)).toBe('dark');
    expect(await paper(page)).toBe(darkPaper);

    // Going back to what the system uses means "follow the system": nothing stays stored.
    await page.getByRole('button', { name: 'Switch to light theme' }).click();
    expect(await scheme(page)).toBe('light dark');
    expect(await stored(page)).toBeNull();
    expect(await paper(page)).toBe(lightPaper);
  });

  test.describe('when the system is dark', () => {
    test.use({ colorScheme: 'dark' });

    test('starts dark and can be pinned to light', async ({ page }) => {
      await openApp(page);
      expect(await scheme(page)).toBe('light dark');
      const darkPaper = await paper(page);
      await page.getByRole('button', { name: 'Switch to light theme' }).click();
      expect(await stored(page)).toBe('light');
      expect(await paper(page)).not.toBe(darkPaper);
      await page.getByRole('button', { name: 'Switch to dark theme' }).click();
      expect(await stored(page)).toBeNull();
      expect(await paper(page)).toBe(darkPaper);
    });
  });
});
