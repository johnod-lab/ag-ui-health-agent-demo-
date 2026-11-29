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
 * The per-launch access token.
 *
 * The server prints a link that carries the token in the URL fragment
 * (#token=...). A fragment is never sent to a server, so the token does not end
 * up in request logs. The page reads it once and keeps it in memory; it is not
 * written to localStorage or sessionStorage. It stays in the address bar so that
 * reloading the page keeps working.
 */
/**
 * The request headers that carry the token. It is sent twice: as a bearer token, and in a
 * header of its own, because a proxy that signs people in may keep Authorization for itself.
 * The server accepts either.
 */
export function tokenHeaders(token: string): Record<string, string> {
  return { Authorization: `Bearer ${token}`, 'X-Health-Demo-Token': token };
}

export function readAccessToken(hash: string = window.location.hash): string | null {
  const match = /(?:^#|&)token=([^&]+)/.exec(hash);
  if (!match) {
    return null;
  }
  try {
    const token = decodeURIComponent(match[1]);
    return token.length >= 32 ? token : null;
  } catch {
    return null;
  }
}
