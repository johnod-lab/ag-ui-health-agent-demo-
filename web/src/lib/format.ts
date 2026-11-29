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
 * Dates and numbers for display. Everything goes through Intl so it follows the
 * reader's locale. The dataset's dates are calendar days with no time zone, so
 * they are formatted in UTC to stop them shifting by a day.
 */

const dayMonth = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' });
const weekdayDayMonth = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });
const longDate = new Intl.DateTimeFormat(undefined, { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
const clock = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', timeZone: 'UTC' });

/** Parses a YYYY-MM-DD calendar day as midnight UTC. */
export function parseDay(iso: string): Date {
  return new Date(`${iso}T00:00:00Z`);
}

export function isIsoDay(value: unknown): value is string {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(parseDay(value).getTime());
}

export function formatDay(iso: string): string {
  return dayMonth.format(parseDay(iso));
}

export function formatDayWithWeekday(iso: string): string {
  return weekdayDayMonth.format(parseDay(iso));
}

export function formatLongDate(iso: string): string {
  return longDate.format(parseDay(iso));
}

/** "Nov 9 – 17", or a single day when both ends are the same. */
export function formatDayRange(startIso: string, endIso: string): string {
  if (startIso === endIso) {
    return formatDay(startIso);
  }
  return dayMonth.formatRange(parseDay(startIso), parseDay(endIso));
}

/** Formats a 24-hour "HH:MM" time of day the way the reader's locale writes it. */
export function formatTimeOfDay(hhmm: string): string {
  const match = /^(\d{2}):(\d{2})$/.exec(hhmm);
  if (!match) {
    return hhmm;
  }
  return clock.format(new Date(Date.UTC(2000, 0, 1, Number(match[1]), Number(match[2]))));
}

export function formatNumber(value: number, decimals = 0): string {
  return new Intl.NumberFormat(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(value);
}

/** A signed difference, such as "+6" or "−1.9". Uses a real minus sign. */
export function formatSigned(value: number, decimals = 0): string {
  return new Intl.NumberFormat(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals, signDisplay: 'exceptZero' }).format(value);
}

/** Number of calendar days from start to end, inclusive. */
export function daysInclusive(startIso: string, endIso: string): number {
  return Math.round((parseDay(endIso).getTime() - parseDay(startIso).getTime()) / 86_400_000) + 1;
}

/** Shifts a calendar day by a number of days. */
export function addDays(iso: string, days: number): string {
  const date = parseDay(iso);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** A value with its unit: "8,141 steps", "7.3 h", "97%". */
export function formatWithUnit(value: number, decimals: number, unit: string): string {
  const text = formatNumber(value, decimals);
  if (unit === '') {
    return text;
  }
  return unit === '%' ? `${text}%` : `${text} ${unit}`;
}

const weekdayLong = new Intl.DateTimeFormat(undefined, { weekday: 'long', timeZone: 'UTC' });

/** The reader's name for the weekday a calendar day falls on, such as "Monday". */
export function formatWeekday(iso: string): string {
  return weekdayLong.format(parseDay(iso));
}

/** The Monday after a calendar day (the day itself counts as "this week"). */
export function nextMonday(iso: string): string {
  const mondayBased = (parseDay(iso).getUTCDay() + 6) % 7;
  return addDays(iso, 7 - mondayBased);
}
