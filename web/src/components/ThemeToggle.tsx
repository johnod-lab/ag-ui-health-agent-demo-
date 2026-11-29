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

import { useEffect } from 'react';

import { Icon } from './Icon';

const STORAGE_KEY = 'color-scheme';

function applyScheme(value: string | null): void {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
  if (meta) {
    // "light dark" means: follow the system setting.
    meta.content = value === 'light' || value === 'dark' ? value : 'light dark';
  }
}

/**
 * Switches between the light and dark theme.
 *
 * The page follows the system setting until the user picks the other theme.
 * The choice is applied by changing <meta name="color-scheme">; the CSS maps
 * that back to the color-scheme property, and it also decides which of the two
 * labels below is shown, so this component keeps no state of its own.
 */
export function ThemeToggle() {
  useEffect(() => {
    // The override can be changed in another tab. Follow it.
    const onStorage = (event: StorageEvent) => {
      if (event.key === STORAGE_KEY) {
        applyScheme(event.newValue);
      } else if (event.key === null) {
        applyScheme(null); // storage was cleared
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const toggle = () => {
    const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
    const system = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    const pinned = meta?.content === 'light' || meta?.content === 'dark' ? meta.content : null;
    // The target is the opposite of what is on screen now, not the opposite of the system setting.
    const target = (pinned ?? system) === 'dark' ? 'light' : 'dark';
    // Picking what the system already uses means "follow the system again", so nothing is
    // stored. Storing it would silently pin the theme against later system changes.
    const stored = target === system ? null : target;
    try {
      if (stored) {
        window.localStorage.setItem(STORAGE_KEY, stored);
      } else {
        window.localStorage.removeItem(STORAGE_KEY);
      }
    } catch {
      // Storage is blocked. The choice still applies to this page.
    }
    applyScheme(stored);
  };

  return (
    <button type="button" id="theme-toggle-button" className="btn btn--quiet btn--icon theme-toggle" onClick={toggle}>
      <span className="theme-toggle__option theme-toggle__option--to-dark">
        <Icon name="dark_mode" />
        <span className="visually-hidden">Switch to dark theme</span>
      </span>
      <span className="theme-toggle__option theme-toggle__option--to-light">
        <Icon name="light_mode" />
        <span className="visually-hidden">Switch to light theme</span>
      </span>
    </button>
  );
}
