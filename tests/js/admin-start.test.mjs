// /tests/js/admin-start.test.mjs
import assert from 'node:assert/strict';
import test from './select-test.mjs';

test('admin module starts watching the page it is loaded into', async () => {
  const doc = {getElementById: id => ({job: {dataset: {running: 'true', jobUrl: '/admin/job'}}})[id], addEventListener() {}};
  const calls = [];
  globalThis.document = doc;
  const original = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms) => calls.push(ms);
  try {
    await import('../../admin_ui/assets/admin.mjs');
  } finally {
    globalThis.setTimeout = original;
    delete globalThis.document;
  }
  assert.deepEqual(calls, [5000]);
});
