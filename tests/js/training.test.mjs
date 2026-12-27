// /tests/js/training.test.mjs
// Train and Test pages: the dropdown lists what is running now, and the graph follows the one picked.
import assert from 'node:assert/strict';
import test from './select-test.mjs';

globalThis.document = undefined;
const { renderJobPick } = await import('../../admin_ui/assets/training.mjs');

const pick = () => ({ innerHTML: '', disabled: false });
const doc = (box) => ({ querySelector: () => box });

test('nothing running: one disabled choice that says the last one is shown', () => {
  const box = pick();
  assert.equal(renderJobPick(doc(box), { trainings: [] }, 'train'), 0);
  assert.equal(box.disabled, true);
  assert.match(box.innerHTML, /No training running: showing the last one/);
  assert.equal(renderJobPick({ querySelector: () => null }, {}, 'train'), false);
});

test('two trainings: one choice each, numbered, the shown one selected, names escaped', () => {
  const box = pick();
  const live = { trainings: [{ id: '1', title: 'Model training <a>' }, { id: '2', title: 'Model training' }], job: '2' };
  assert.equal(renderJobPick(doc(box), live, 'train'), 2);
  assert.equal(box.disabled, false);
  assert.match(box.innerHTML, /<option value="1">1\. Model training &lt;a&gt;<\/option>/);
  assert.match(box.innerHTML, /<option value="2" selected>2\. Model training<\/option>/);
});

test('the Test page lists running tests, not trainings', () => {
  const box = pick();
  const live = { trainings: [{ id: '1', title: 'Training' }], tests: [{ id: '7', title: 'Model tests for abcd1234' }, { id: '8', title: 'Model tests for ef567890' }], test: '7' };
  assert.equal(renderJobPick(doc(box), live, 'test'), 2);
  assert.match(box.innerHTML, /value="7" selected>1\. Model tests for abcd1234/);
  assert.doesNotMatch(box.innerHTML, /Training/);
  assert.match(renderJobPick(doc(pick()), { tests: [] }, 'test') === 0 ? 'ok' : '', /ok/);
});
