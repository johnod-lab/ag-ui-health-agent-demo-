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

import { Icon } from './Icon';

/**
 * Shown instead of the app when there is no access token, or the server
 * refused the one in the address bar.
 */
export function AccessGate({ reason }: { reason: 'missing' | 'rejected' }) {
  return (
    <main className="gate">
      <section className="gate__card" aria-labelledby="gate-title">
        <span className="gate__icon">
          <Icon name="key" />
        </span>
        <h1 id="gate-title" className="gate__title">
          {reason === 'missing' ? 'Open this demo from its access link' : 'This access link is no longer valid'}
        </h1>
        <p>
          {reason === 'missing'
            ? 'The address needs to end with the access token the server printed when it started.'
            : 'The server makes a new access token each time it starts, so links from an earlier start stop working.'}
        </p>
        <p>Look in the terminal where the server is running for a line like this, and open that address:</p>
        <pre className="gate__code">
          <code>Open: http://127.0.0.1:5173/#token=…</code>
        </pre>
        <p className="gate__note">
          <Icon name="science" /> Health Companion is a demo. It uses synthetic data and does not give medical advice.
        </p>
      </section>
    </main>
  );
}
