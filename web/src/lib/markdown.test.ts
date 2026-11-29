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

import { parseInline, parseMarkdown } from './markdown';

describe('parseInline', () => {
  it('finds bold, italic and code, and keeps the rest as text', () => {
    expect(parseInline('Sleep was **5.4 h** a night, *well under* your usual `7.3 h`.')).toEqual([
      { kind: 'text', text: 'Sleep was ' },
      { kind: 'strong', text: '5.4 h' },
      { kind: 'text', text: ' a night, ' },
      { kind: 'em', text: 'well under' },
      { kind: 'text', text: ' your usual ' },
      { kind: 'code', text: '7.3 h' },
      { kind: 'text', text: '.' },
    ]);
  });

  it('leaves unmatched markers and arithmetic alone', () => {
    expect(parseInline('3 * 4 = 12 and 2 * 3 = 6')).toEqual([{ kind: 'text', text: '3 * 4 = 12 and 2 * 3 = 6' }]);
    expect(parseInline('an **unclosed marker')).toEqual([{ kind: 'text', text: 'an **unclosed marker' }]);
    expect(parseInline('snake_case_name stays')).toEqual([{ kind: 'text', text: 'snake_case_name stays' }]);
  });

  it('never turns markup into anything but text', () => {
    const hostile = '<img src=x onerror=alert(1)> and [a link](javascript:alert(1))';
    expect(parseInline(hostile)).toEqual([{ kind: 'text', text: hostile }]);
  });
});

describe('parseMarkdown', () => {
  it('splits paragraphs on blank lines and keeps single line breaks', () => {
    expect(parseMarkdown('First line\nsecond line\n\nNew paragraph')).toEqual([
      { kind: 'paragraph', inlines: [{ kind: 'text', text: 'First line\nsecond line' }] },
      { kind: 'paragraph', inlines: [{ kind: 'text', text: 'New paragraph' }] },
    ]);
  });

  it('reads bullet lists, including an indented continuation line', () => {
    const blocks = parseMarkdown('Findings:\n- **Sleep**: nine short nights\n  from Nov 9 to 17\n* Steps down 32%\n\nDone.');
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph', 'list', 'paragraph']);
    const list = blocks[1];
    expect(list.kind === 'list' && list.ordered).toBe(false);
    expect(list.kind === 'list' && list.items).toEqual([
      [
        { kind: 'strong', text: 'Sleep' },
        { kind: 'text', text: ': nine short nights from Nov 9 to 17' },
      ],
      [{ kind: 'text', text: 'Steps down 32%' }],
    ]);
  });

  it('reads numbered lists and starts a new list when the type changes', () => {
    const blocks = parseMarkdown('1. One\n2) Two\n- Bullet');
    expect(blocks).toEqual([
      { kind: 'list', ordered: true, items: [[{ kind: 'text', text: 'One' }], [{ kind: 'text', text: 'Two' }]] },
      { kind: 'list', ordered: false, items: [[{ kind: 'text', text: 'Bullet' }]] },
    ]);
  });

  it('reads headings of any level as one kind', () => {
    expect(parseMarkdown('## What stands out\nText')).toEqual([
      { kind: 'heading', inlines: [{ kind: 'text', text: 'What stands out' }] },
      { kind: 'paragraph', inlines: [{ kind: 'text', text: 'Text' }] },
    ]);
  });

  it('handles empty input and Windows line endings', () => {
    expect(parseMarkdown('')).toEqual([]);
    expect(parseMarkdown('a\r\n\r\nb')).toHaveLength(2);
  });

  it('copes with text that is still streaming in', () => {
    expect(parseMarkdown('- Sleep was short **for ni')).toEqual([
      { kind: 'list', ordered: false, items: [[{ kind: 'text', text: 'Sleep was short **for ni' }]] },
    ]);
  });
});
