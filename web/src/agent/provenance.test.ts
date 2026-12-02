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

import { formatProvenanceLine, readProvenance } from './provenance';

describe('readProvenance', () => {
  it('reads a complete mcp.tool_provenance payload', () => {
    const parsed = readProvenance({
      toolCallId: 'call-1',
      tool: 'get_sleep_nights',
      server: 'health-fhir-mcp',
      transport: 'stdio',
      store: 'sqlite-fhir',
      patientScope: 'synthetic-alex-001',
      readOnly: true,
      syntheticOnly: true,
      fhirResources: ['Patient', 'Observation'],
      loincCodes: ['93832-4'],
      rowsRead: 98,
      queriesExecuted: 3,
      serverMs: 4.1,
      latencyMs: 11.6,
    });
    expect(parsed).toEqual({
      toolCallId: 'call-1',
      tool: 'get_sleep_nights',
      server: 'health-fhir-mcp',
      transport: 'stdio',
      store: 'sqlite-fhir',
      patientScope: 'synthetic-alex-001',
      readOnly: true,
      syntheticOnly: true,
      fhirResources: ['Patient', 'Observation'],
      loincCodes: ['93832-4'],
      rowsRead: 98,
      queriesExecuted: 3,
      serverMs: 4.1,
      latencyMs: 11.6,
    });
    expect(formatProvenanceLine(parsed!)).toBe('sqlite-fhir · get_sleep_nights · 98 rows · 12 ms · read-only');
  });

  it('returns null when required fields are missing', () => {
    expect(readProvenance(null)).toBeNull();
    expect(readProvenance({ tool: 'get_sleep_nights' })).toBeNull();
    expect(readProvenance({ toolCallId: 'c1', store: 'sqlite-fhir' })).toBeNull();
  });
});
