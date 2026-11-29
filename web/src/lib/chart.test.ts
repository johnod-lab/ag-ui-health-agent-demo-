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

import { describe, expect, it } from 'vitest';

import { extent, linePath, mean, median, scaleLinear, ticks } from './chart';

describe('scaleLinear', () => {
  it('maps a domain onto a range, including a reversed one for the y axis', () => {
    const x = scaleLinear([0, 10], [0, 200]);
    expect(x(0)).toBe(0);
    expect(x(5)).toBe(100);
    expect(x(10)).toBe(200);
    const y = scaleLinear([50, 70], [100, 0]);
    expect(y(50)).toBe(100);
    expect(y(70)).toBe(0);
  });

  it('puts every value in the middle when the domain has no width', () => {
    expect(scaleLinear([5, 5], [0, 100])(5)).toBe(50);
  });
});

describe('extent', () => {
  it('covers the values and reference lines, with headroom', () => {
    const [lo, hi] = extent([60, 64, 68], [72, null, undefined], 0.1);
    expect(lo).toBeCloseTo(58.8);
    expect(hi).toBeCloseTo(73.2);
  });

  it('copes with a single value and with none', () => {
    const [lo, hi] = extent([97]);
    expect(lo).toBeLessThan(97);
    expect(hi).toBeGreaterThan(97);
    expect(extent([])).toEqual([0, 1]);
  });
});

describe('ticks', () => {
  it('picks round steps', () => {
    expect(ticks(0, 10, 5)).toEqual([0, 2, 4, 6, 8, 10]);
    expect(ticks(4.9, 8.6, 4)).toEqual([5, 6, 7, 8]);
    expect(ticks(2800, 12600, 4)).toEqual([4000, 6000, 8000, 10000, 12000]);
    expect(ticks(0.1, 0.9, 4)).toEqual([0.2, 0.4, 0.6, 0.8]);
  });

  it('returns one tick for an empty range', () => {
    expect(ticks(3, 3)).toEqual([3]);
  });
});

describe('linePath', () => {
  it('draws one line through consecutive points', () => {
    expect(linePath([{ x: 0, y: 10 }, { x: 5, y: 12.345 }, { x: 10, y: 9 }])).toBe('M0 10L5 12.35L10 9');
  });

  it('leaves a gap where a day has no reading', () => {
    expect(linePath([{ x: 0, y: 1 }, { x: 1, y: 2 }, null, { x: 3, y: 4 }, { x: 4, y: 5 }])).toBe('M0 1L1 2M3 4L4 5');
  });

  it('is empty for no points', () => {
    expect(linePath([])).toBe('');
    expect(linePath([null, null])).toBe('');
  });
});

describe('median and mean', () => {
  it('finds the middle value for odd and even counts', () => {
    expect(median([3, 1, 2])).toBe(2);
    expect(median([4, 1, 3, 2])).toBe(2.5);
    expect(median([])).toBeNull();
  });

  it('is barely moved by a few unusual values, unlike the mean', () => {
    const usual = [61, 60, 61, 62, 60, 61, 61];
    const withBadWeek = [...usual, 68, 69, 70];
    expect(median(withBadWeek)).toBe(61);
    expect(mean(withBadWeek)).toBeGreaterThan(63);
  });
});
