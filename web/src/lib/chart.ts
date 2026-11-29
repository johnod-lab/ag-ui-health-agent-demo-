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
 * Small, dependency-free chart maths. Kept pure so it can be unit tested.
 */

export interface Point {
  x: number;
  y: number;
}

/** Maps a value from one range onto another. A zero-width domain maps to the middle of the range. */
export function scaleLinear(domain: [number, number], range: [number, number]): (value: number) => number {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  if (d1 === d0) {
    return () => (r0 + r1) / 2;
  }
  return (value) => r0 + ((value - d0) / (d1 - d0)) * (r1 - r0);
}

/** A y-axis range that fits the values and any reference lines, with a little headroom. */
export function extent(values: number[], extras: Array<number | null | undefined> = [], pad = 0.08): [number, number] {
  const all = [...values, ...extras.filter((v): v is number => typeof v === 'number')];
  if (all.length === 0) {
    return [0, 1];
  }
  let lo = Math.min(...all);
  let hi = Math.max(...all);
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const margin = (hi - lo) * pad;
  return [lo - margin, hi + margin];
}

/** Round tick values between lo and hi: about `count` of them, on steps of 1, 2 or 5 times a power of ten. */
export function ticks(lo: number, hi: number, count = 4): number[] {
  if (!(hi > lo) || count < 1) {
    return [lo];
  }
  const rough = (hi - lo) / count;
  const power = Math.pow(10, Math.floor(Math.log10(rough)));
  const ratio = rough / power;
  // Snap to the nearest of 1, 2, 5 or 10 on a log scale, so the number of ticks stays close to `count`.
  const step = (ratio >= Math.sqrt(50) ? 10 : ratio >= Math.sqrt(10) ? 5 : ratio >= Math.SQRT2 ? 2 : 1) * power;
  const first = Math.ceil(lo / step) * step;
  const out: number[] = [];
  for (let value = first; value <= hi + step * 1e-9; value += step) {
    out.push(Number(value.toFixed(10)));
  }
  return out;
}

/**
 * SVG path through the points. A null starts a new segment, so days without a
 * reading leave a gap instead of a line drawn across them.
 */
export function linePath(points: Array<Point | null>): string {
  let path = '';
  let pen = false;
  for (const point of points) {
    if (point === null) {
      pen = false;
      continue;
    }
    path += `${pen ? 'L' : 'M'}${round(point.x)} ${round(point.y)}`;
    pen = true;
  }
  return path;
}

/** The middle value. Used as a person's "usual" level, which a few odd weeks barely move. */
export function median(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export function mean(values: number[]): number | null {
  return values.length === 0 ? null : values.reduce((sum, v) => sum + v, 0) / values.length;
}

function round(value: number): number {
  return Math.round(value * 100) / 100;
}
