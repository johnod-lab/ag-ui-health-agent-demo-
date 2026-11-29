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

import { randomBytes } from 'node:crypto';
import path from 'node:path';

import { defineConfig } from '@playwright/test';

/**
 * End-to-end tests drive the real app: the built web client, the real server and
 * the real model. Nothing is stubbed, so they need Google Cloud credentials (see
 * the README) and each run makes a few dozen model calls.
 *
 * The server is started here, on loopback, with an access token made for this
 * run. The token is put in the environment so the test workers can read it.
 */
const PORT = Number(process.env.HEALTH_DEMO_E2E_PORT ?? 5198);
process.env.HEALTH_DEMO_TOKEN ??= randomBytes(32).toString('base64url');

const light = { channel: 'chrome', colorScheme: 'light' } as const;

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  // One worker, in order: the tests share one server, and the model is the slow part anyway.
  workers: 1,
  fullyParallel: false,
  // No retries: a failure against the real model should be seen, not smoothed over.
  retries: 0,
  forbidOnly: true,
  timeout: 240_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['json', { outputFile: 'test-results/results.json' }]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    headless: true,
    locale: 'en-US',
    timezoneId: 'America/New_York',
    viewport: { width: 1440, height: 1000 },
    trace: 'off',
    video: 'off',
    screenshot: 'off',
  },
  projects: [
    { name: 'app', testMatch: /app\.spec\.ts/, use: light },
    { name: 'agent', testMatch: /agent\.spec\.ts/, use: light },
    { name: 'screens', testMatch: /screens\.spec\.ts/, use: light },
  ],
  webServer: {
    command: `uv run python -m app.server --port ${PORT}`,
    cwd: path.resolve(import.meta.dirname, '..'),
    url: `http://127.0.0.1:${PORT}/`,
    reuseExistingServer: false,
    timeout: 90_000,
    // The server prints the access link, token included, so its output is not echoed.
    stdout: 'ignore',
    stderr: 'pipe',
  },
});
