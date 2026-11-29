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

// Applies a saved light/dark override before the first paint, so the page does not
// flash in the wrong scheme. Loaded as a plain script file (the page's Content
// Security Policy allows no inline script). With no saved value, or if storage is
// blocked, the page follows the system setting.
(function () {
  try {
    var saved = window.localStorage.getItem('color-scheme');
    if (saved === 'light' || saved === 'dark') {
      document.querySelector('meta[name="color-scheme"]').content = saved;
    }
  } catch (error) {
    /* storage unavailable: keep following the system */
  }
})();
