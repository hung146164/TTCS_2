import test from 'node:test';
import assert from 'node:assert/strict';
import { computeWaves } from './src/dag.js';

test('hidden dag topological waves and cycle', () => {
  const waves = computeWaves([
    { id: 'A', dependsOn: [] },
    { id: 'B', dependsOn: ['A'] },
    { id: 'C', dependsOn: ['A'] },
    { id: 'D', dependsOn: ['B', 'C'] },
  ]);
  assert.equal(waves.length, 3);
  assert.throws(() => computeWaves([{ id: 'X', dependsOn: ['Y'] }, { id: 'Y', dependsOn: ['X'] }]));
});
