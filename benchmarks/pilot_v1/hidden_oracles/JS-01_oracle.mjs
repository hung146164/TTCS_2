import test from 'node:test';
import assert from 'node:assert/strict';
import { calculateTotal } from './src/cart.js';

test('hidden cart voucher math', () => {
  const items = [{ price: 100, qty: 2 }, { price: 50, qty: 1 }];
  assert.equal(calculateTotal(items, { type: 'percent', value: 20, minSpend: 200 }), 200);
  assert.equal(calculateTotal(items, { type: 'fixed', value: 500, minSpend: 0 }), 0);
  assert.equal(calculateTotal(items, { type: 'fixed', value: 50, minSpend: 300 }), 250);
});
