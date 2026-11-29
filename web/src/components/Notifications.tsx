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

import { useEffect, useRef, useState } from 'react';

import type { HealthAlert } from '../agent/alerts';
import { formatNumber } from '../lib/format';
import { Icon } from './Icon';

const TOAST_ID = 'alerts-toast';
const LISTED = 3;

interface NotificationsProps {
  /** Alerts that arrived since the notification was last closed. */
  fresh: HealthAlert[];
  /** False while a run is still delivering alerts; the announcement waits until they are all in. */
  settled: boolean;
  onDismiss: () => void;
}

/**
 * Tells the user that new alerts arrived.
 *
 * The same alerts stay listed under Alerts in the vitals panel, so nothing is
 * lost when this is closed. It does not close by itself, and it never takes
 * the keyboard focus.
 */
export function Notifications({ fresh, settled, onDismiss }: NotificationsProps) {
  const toast = useRef<HTMLDivElement>(null);
  const focusBefore = useRef<Element | null>(null);
  const announced = useRef('');
  const [liveText, setLiveText] = useState('');
  const open = fresh.length > 0;

  const title = fresh.length === 1 ? 'New alert' : `${formatNumber(fresh.length)} new alerts`;
  const more = fresh.length - LISTED;
  // Only what the notification shows as text is announced, not the names of its controls.
  const spoken = open ? `${title}: ${fresh.slice(0, LISTED).map((alert) => alert.title).join('; ')}${more > 0 ? `; and ${formatNumber(more)} more` : ''}.` : '';

  // A manual popover stays open until it is closed, and sits above the page without trapping focus.
  useEffect(() => {
    const element = toast.current;
    if (!open || !element) {
      return undefined;
    }
    if (!element.matches(':popover-open')) {
      element.showPopover();
    }
    const onToggle = (event: Event) => {
      if ((event as ToggleEvent).newState !== 'closed') {
        return;
      }
      // If the keyboard focus was on the Close button, put it back where it was before.
      const back = focusBefore.current;
      if (back instanceof HTMLElement && back.isConnected) {
        back.focus();
      }
      focusBefore.current = null;
      onDismiss();
    };
    const onFocusIn = (event: FocusEvent) => {
      if (!(event.relatedTarget instanceof Node) || !element.contains(event.relatedTarget)) {
        focusBefore.current = event.relatedTarget instanceof Element ? event.relatedTarget : null;
      }
    };
    element.addEventListener('toggle', onToggle);
    element.addEventListener('focusin', onFocusIn);
    return () => {
      element.removeEventListener('toggle', onToggle);
      element.removeEventListener('focusin', onFocusIn);
    };
  }, [open, onDismiss]);

  // Announce once the run has finished, so a scan that raises several alerts is read out once.
  useEffect(() => {
    if (!settled || spoken === '' || spoken === announced.current) {
      return;
    }
    announced.current = spoken;
    const page = document as Document & { ariaNotify?: (message: string) => void };
    if (typeof page.ariaNotify === 'function') {
      page.ariaNotify(spoken);
    } else {
      setLiveText(spoken); // older browsers: a live region that was already in the page
    }
  }, [settled, spoken]);

  return (
    <div className="notifications" role="region" aria-label="Notifications">
      {liveText !== '' && <p className="visually-hidden">Screen reader announcements</p>}
      <div className="visually-hidden" aria-live="polite">
        {liveText}
      </div>
      {open && (
        <div ref={toast} id={TOAST_ID} className="toast" popover="manual">
          <Icon name="warning" className="toast__icon" />
          <div className="toast__body">
            <p className="toast__title">
              {title} <span className="ptag">CUSTOM</span>
            </p>
            <ul className="toast__list">
              {fresh.slice(0, LISTED).map((alert) => (
                <li key={alert.id}>{alert.title}</li>
              ))}
            </ul>
            {more > 0 && <p className="toast__more">and {formatNumber(more)} more</p>}
            <p className="toast__hint">All of them are listed under Alerts.</p>
          </div>
          <button type="button" id="alerts-toast-close-button" className="btn btn--quiet btn--icon btn--small" popoverTarget={TOAST_ID} popoverTargetAction="hide">
            <Icon name="close" />
            <span className="visually-hidden">Close this notification</span>
          </button>
        </div>
      )}
    </div>
  );
}
