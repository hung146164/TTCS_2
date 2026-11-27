import test from 'node:test';
import assert from 'node:assert/strict';
import { EventBus } from './src/bus.js';

test('hidden event bus once and wildcard', () => {
  const bus = new EventBus();
  const seen = [];
  bus.once('job.done', (x) => seen.push('once:' + x));
  bus.on('job.*', (x) => seen.push('wild:' + x));
  bus.emit('job.done', 1);
  bus.emit('job.done', 2);
  assert.deepEqual(seen, ['once:1', 'wild:1', 'wild:2']);
});
