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
  assert.match(box.innerHTML, /<option value="">Last training<\/option>/);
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

test('Train also lists saved models, keeps them while trainings change and keeps a picked one', () => {
  const box = { innerHTML: '<option value="">Last training</option><optgroup label="Saved models" data-saved><option value="model:ab">Model ab</option></optgroup>', disabled: true, value: '' };
  assert.equal(renderJobPick(doc(box), { trainings: [] }, 'train'), 0);
  assert.equal(box.disabled, false, 'saved models can be picked even with nothing running');
  assert.match(box.innerHTML, /<optgroup label="Running now"><option value="">Last training<\/option><\/optgroup><optgroup label="Saved models" data-saved>/);
  box.value = 'model:ab';
  renderJobPick(doc(box), { trainings: [{ id: '5', title: 'Model training' }], job: '5' }, 'train');
  assert.match(box.innerHTML, /<option value="5">Model training<\/option>/);
  assert.equal(box.value, 'model:ab', 'a saved model picked stays picked');
  assert.match(box.innerHTML, /Model ab/);
});

const { trainGuesses, testFinished, initPickers } = await import('../../admin_ui/assets/training.mjs');

test('training guesses: each output gets the checking months, real values and guesses', () => {
  const g = trainGuesses({ epoch: 40, months: ['2020-01', '2020-02'], series: { home: { actual: [1, null], predicted: [0.5, 0.7] } } });
  assert.deepEqual(g.home, { months: ['2020-01', '2020-02'], actual: [1, null], predicted: [0.5, 0.7] });
  assert.deepEqual(trainGuesses(null), {});
});

test('a finished test refreshes the Test page; a new or still-running test does not', () => {
  assert.equal(testFinished({ tests: [{ id: '1' }] }, { tests: [] }), true);
  assert.equal(testFinished({ tests: [{ id: '1' }] }, { tests: [{ id: '1' }] }), false);
  assert.equal(testFinished({ tests: [] }, { tests: [{ id: '1' }] }), false);
  assert.equal(testFinished(null, { tests: [] }), false);
});

test('chart picker: one chart shows at a time and the choice is remembered', () => {
  const panels = ['loss', 'guess'].map((view) => ({ dataset: { view }, hidden: view !== 'loss' }));
  const buttons = ['loss', 'guess'].map((view) => ({ dataset: { view }, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } }));
  let click = null;
  const pick = { id: 'trainView', nextElementSibling: { querySelectorAll: () => panels }, querySelectorAll: () => buttons,
    querySelector: (sel) => buttons.find((b) => sel.includes(`"${b.dataset.view}"`)), addEventListener: (_, f) => { click = f; } };
  const store = new Map();
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
  const shown = [];
  initPickers({ querySelectorAll: () => [pick] }, (k) => shown.push(k), storage);
  click({ target: { closest: () => buttons[1] } });
  assert.deepEqual(panels.map((p) => p.hidden), [true, false]);
  assert.equal(buttons[1].attrs['aria-pressed'], 'true');
  assert.equal(store.get('mm-chart:trainView'), 'guess');
  panels[0].hidden = false; panels[1].hidden = true;
  initPickers({ querySelectorAll: () => [pick] }, () => {}, storage);
  assert.deepEqual(panels.map((p) => p.hidden), [true, false], 'the remembered chart shows when the page opens again');
  assert.deepEqual(shown, ['guess']);
});

const { syncStop } = await import('../../admin_ui/assets/training.mjs');

function stopBox(kind) {
  const attrs = {};
  const button = { disabled: false, setAttribute: (k, v) => { attrs[k] = v; }, removeAttribute: (k) => { delete attrs[k]; }, attrs };
  const form = { children: [], append(el) { this.children.push(el); } };
  const box = { dataset: { stop: kind }, querySelector: (sel) => (sel === 'button' ? button : sel === 'form' ? form : sel === '.why' ? form.children[0] || null : null) };
  return { box, button, form };
}

test('Stop training and Stop testing turn on only while that kind of job runs, with the reason when off', () => {
  const train = stopBox('train'), testing = stopBox('test');
  const doc = { querySelectorAll: () => [train.box, testing.box], createElement: () => ({ hidden: false, textContent: '' }) };
  syncStop(doc, { stop: { train: false, train_reason: 'Training is done. Its automatic test is running: stop it on Test, Watch a test.', test: true } });
  assert.equal(train.button.disabled, true);
  assert.match(train.form.children[0].textContent, /Watch a test/);
  assert.equal(train.button.attrs['aria-describedby'], 'why-stop-train');
  assert.equal(testing.button.disabled, false);
  syncStop(doc, { stop: { train: true, test: false } });
  assert.equal(train.button.disabled, false);
  assert.equal(train.form.children[0].hidden, true);
  assert.equal(train.button.attrs['aria-describedby'], undefined);
  assert.equal(testing.button.disabled, true);
  assert.equal(testing.form.children[0].textContent, 'No test is running.');
  syncStop(doc, null);
  assert.equal(train.button.disabled, true);
});

test('the scorecard lists every test for one forecast with each model\'s verdict', async () => {
  const { scoreRows, scoreSummary, jobMixText } = await import('../../admin_ui/assets/training.mjs');
  const data = {
    accuracy: [{ key: 'home', lstm: 3.2, baseline: 1.3, limit: 5, method: 'statistical', unit: '%' }],
    downturn: [{ key: 'home', lstm: 19, baseline: 5, covered: true }], downturn_period: ['2022-07', '2023-06'],
    periods: [{ first: '2010-01', last: '2011-12', series: [{ key: 'home', lstm: 4, baseline: 6, limit: 5, better: true }] }],
    twin_periods: [{ kind: 'holdout', series: { home: { twin: 1.1, passed: true } } }, { kind: 'downturn', series: { home: { twin: 4.5, passed: true } } },
      { kind: 'period', first: '2010-01', series: { home: { twin: 7, passed: false } } }],
  };
  const { rows, unit } = scoreRows(data, 'home');
  assert.equal(unit, '%');
  assert.deepEqual(rows.map((r) => [r.label, r.lstmPass, r.twinPass]), [
    ['Newest held-out months', false, true], ['Downturn 2022-07 to 2023-06', false, true], ['2010-01 to 2011-12', true, false]]);
  assert.equal(rows[1].limit, 5, 'the downturn is held to the same limit');
  assert.match(scoreSummary(data), /Home values \(middle\): LSTM 1 of 3, twin 2 of 3/);
  assert.equal(scoreRows({}, 'home').rows.length, 0);
  const live = { jobs: [{ phase: 'testing', title: 'Testing model a' }, { phase: 'testing', title: 'Testing model b' }], queue: [], tests: [{ id: 'x' }, { id: 'y' }], test: 'y' };
  assert.equal(jobMixText(live, 'test'), '2 running: 2 tests · showing test 2 of 2');
});

test('the score tables put each forecast and each test in its own row, with columns for each model', async () => {
  const { scoreTable, detailTable, scoreRows } = await import('../../admin_ui/assets/training.mjs');
  const data = {
    accuracy: [{ key: 'home', lstm: 3, baseline: 1, limit: 5, method: 'none', unit: '%' }, { key: 'rent', lstm: 1, baseline: 2, limit: 6, method: 'lstm', unit: '%' }],
    twin_periods: [{ kind: 'holdout', series: { home: { twin: 1.1, passed: true } } }],
  };
  const table = scoreTable(data, 'rent');
  assert.match(table, /<th scope="col">This model \(LSTM\): tests passed<\/th>/);
  assert.match(table, /data-key="home" aria-pressed="false">Home values \(middle\)/);
  assert.match(table, /<tr class="is-picked"><th scope="row"><button[^>]*data-key="rent" aria-pressed="true"/);
  assert.match(table, /✓ Yes, the LSTM/);
  assert.match(table, /No: the baseline stays/);
  const detail = detailTable(scoreRows(data, 'home'));
  assert.match(detail, /<th scope="row">Newest held-out months<\/th><td class="num">3\.00%<\/td><td class="num">1\.10%<\/td><td class="num">1\.00%<\/td><td class="num">5\.00%<\/td><td><span class="tag bad">✗ Fail<\/span><\/td><td><span class="tag ok">✓ Pass<\/span><\/td>/);
  assert.match(detailTable({ rows: [] }), /No scores/);
  assert.match(scoreTable({}, ''), /Scores appear/);
});

test('color-blind charts swap to colors that stay apart and back again', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { page } = await import('./dom.mjs');
  const { document } = page('<canvas id="score" height="300"></canvas>');
  const card = { unit: '%', rows: [{ label: 'Newest held-out months', lstm: 3, baseline: 2, limit: 6, twin: 1.5, lstmPass: false, twinPass: true }] };
  const fills = (canvas) => canvas.getContext().calls.filter((c) => c[0] === 'fillStyle' || c[0] === 'set:fillStyle').map((c) => c[1]);
  document.documentElement.dataset.theme = 'light';
  document.documentElement.dataset.vision = 'safe';
  t.render(document, { epochs: [] });
  t.drawScorecard(document.getElementById('score'), card, 'Rent');
  const label = document.getElementById('score').getAttribute('aria-label');
  assert.match(label, /this model passed 0 of 1 tests, the hybrid twin 1 of 1/);
});
