// /tests/js/training-dom.test.mjs
// Train and Test in a real page: meters, every chart (drawn on a recording canvas), messages, stages, Stop, Pause and Continue,
// the memory meter, and the live updates that follow the job picked in Show.
import assert from 'node:assert/strict';
import test from './select-test.mjs';
import { page, fire, memoryStorage, tick } from './dom.mjs';

const METERS = ['progress', 'alpha', 'training', 'validation', 'best', 'stage', 'passing', 'lstm', 'home', 'rent', 'stock'];
const LAB = (id = 'lab', extra = '') => `<section id="${id}" data-url="/admin/training/data">
  <span id="labPill"></span><span id="labJob"></span><span id="testPill"></span><span id="testJob"></span>
  ${METERS.map((m) => `<figure data-meter="${m}"><svg><circle class="value"></circle></svg><strong></strong></figure>`).join('')}
  <select data-job-select id="pick"><option value="">Last training</option><optgroup label="Saved models" data-saved><option value="model:${'a'.repeat(32)}">A</option></optgroup></select>
  <div data-hold="pause_train"><button>Pause</button><span class="why"></span></div><div data-hold="continue_train"><button>Continue</button></div><div data-hold="none"></div>
  <div data-stop="train"><form><button>Stop</button></form></div><div data-stop="test"><form><button>Stop</button><p class="why" id="why-stop-test"></p></form></div><div data-stop="odd"></div>
  <div id="memoryMeter"><span id="memoryFill"></span><span id="memoryText"></span><span id="memorySlots"></span><ul id="memoryJobs"></ul></div>
  <div class="chart-pick" id="trainView"><button data-view="loss">Loss</button><button data-view="guess">Guess</button></div>
  <div class="chart-views"><article data-view="loss"><canvas id="lossChart" height="320"></canvas><canvas id="rangeChart"></canvas></article>
    <article data-view="guess"><div id="trainSeries"></div><p id="trainGuessNote"></p><canvas id="trainGuessChart" height="900"></canvas><canvas id="trainErrorChart"></canvas></article></div>
  <canvas id="accuracyChart"></canvas><div id="holdoutSeries"></div><p id="holdoutNote"></p><canvas id="holdoutChart"></canvas><p id="testProblem" hidden></p>
  <canvas id="downturnChart"></canvas><p id="downturnNote"></p><div id="architecture"></div><ul id="trainEvents"></ul><ul id="labEvents"></ul>
  <pre id="labLog"></pre><pre id="testLog" data-cleared="1"></pre>${extra}</section>`;

const epochs = [1, 2, 3, 4].map((e) => ({ epoch: e, training_loss: 1 / e, validation_loss: e === 3 ? null : 1.2 / e, alpha: e < 3 ? 0.001 : 0.0005 }));
const months = ['2020-01', '2020-02', '2020-03'];
const FULL = {
  epochs, maximum: 10, minimum: 6, best_epoch: 2, ranges: [{ first: 1, last: 2, average: 0.8 }, { first: 3, last: 4, average: 0.5 }],
  events: [{ kind: 'alpha', epoch: 3, text: 'alpha down' }, { kind: 'note', epoch: null, text: 'Model testing started: x' }, { kind: 'stage', epoch: null, text: 'Testing 1/5' }, { kind: 'note', epoch: 2, text: 'a <b> note' }],
  accuracy: [{ key: 'home', name: 'Home', lstm: 2, baseline: 3, limit: 5, allowance: 6, method: 'lstm', unit: '%' },
    { key: 'rent', name: 'Rent', lstm: 4, baseline: 2, limit: 3, method: 'statistical', unit: '%' },
    { key: 'stock', name: 'Stock', lstm: 9, baseline: 8, method: 'none', unit: 'pts' }, { key: 'home_lower', name: 'Lower', lstm: null, baseline: 1 }],
  test_chart: { home: { months, actual: [1, 2, 3], predicted: [1.5, 2, 2.5] }, rent: { months: ['2020-01'], actual: [2], predicted: [2] } },
  train_chart: { epoch: 4, months, series: { home: { actual: [1, 2, 3], predicted: [1, 1, 1] } } },
  train_errors: [{ epoch: 1, errors: { home: 3, rent: 2, stock: NaN, home_lower: 1 } }, { epoch: 4, errors: { home: 1, rent: 1, stock: 1, home_lower: 0.5 } }],
  downturn: [{ name: 'Home', lstm: 3, baseline: 2, limit: 4, covered: true }, { name: 'Old', covered: false }], downturn_period: ['2007-01', '2011-12'],
  architecture: { lookback: 12, features: 10, layers: 2, hidden: 32, dense: 'relu', optimizer: 'adamw', weights: 12000, biases: 300 },
  messages: ['Epoch 1/10', 'Epoch 2/10'], test_messages: ['Model testing started', 'Job failed: ValueError: no data'],
  live: { running: true, label: 'Model training (current settings)', stop: { train: true, test: false, test_reason: 'No test yet', pause_train: true },
    ram: { percent: 90, ceiling: 85, pause_at: 80, used_mb: 9000, total_mb: 10000, in_use: 1, slots: 1, }, jobs: [{ title: 'Training <x>', state: 'paused', mb: 900 }, { title: 'Tests', state: 'running' }],
    queue: [{ position: 1, label: 'Model tests', reason: 'waiting for memory' }], trainings: [{ id: '1', title: 'T1' }], job: '1' },
  tested: true, eligible: true,
};

function lab(html = LAB(), options = {}) {
  const p = page(html, options);
  return { ...p, canvas: (id) => p.document.getElementById(id).fake, text: (id) => p.document.getElementById(id).textContent };
}

const globalSet = (values) => {
  const old = {};
  for (const [k, v] of Object.entries(values)) { old[k] = Object.getOwnPropertyDescriptor(globalThis, k); Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true }); }
  return () => { for (const [k, d] of Object.entries(old)) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; } };
};

// The module starts by itself when a page is open: load it once with a page.
const first = lab();
const restore = globalSet({ document: first.document, addEventListener: () => {}, fetch: async () => ({ ok: false }), setTimeout: () => 0 });
const training = await import('../../admin_ui/assets/training.mjs');
await Promise.resolve();
restore();

test('render: a running training draws every chart, the meters, events, stages and messages', () => {
  const { document, canvas, text } = lab(LAB(), { theme: 'light' });
  document.getElementById('lossChart').closest('article').querySelector('canvas');
  training.render(document, FULL, 120);
  assert.equal(text('labPill'), 'Training');
  assert.equal(text('labJob'), 'Model training (current settings)');
  assert.equal(text('testPill'), 'Passed');
  assert.ok(canvas('lossChart').calls.some(([name, t]) => name === 'fillText' && /^Epoch/.test(t)), 'hover box');
  assert.ok(canvas('rangeChart').calls.length && canvas('accuracyChart').calls.length && canvas('downturnChart').calls.length);
  assert.match(text('holdoutNote'), /Home values \(middle\): 3 held-out months, 2020-01 to 2020-03\. Largest gap 0\.50 points in 2020-01\./);
  assert.match(text('testProblem'), /The last test stopped early: ValueError: no data/);
  assert.match(text('trainGuessNote'), /guesses at epoch 4 for 3 checking months/);
  assert.match(text('downturnNote'), /^2007-01 to 2011-12/);
  assert.match(document.getElementById('architecture').innerHTML, /2 layers × 32 units/);
  assert.match(document.getElementById('trainEvents').innerHTML, /a &lt;b&gt; note/);
  assert.doesNotMatch(document.getElementById('trainEvents').innerHTML, /Testing 1\/5/);
  assert.match(document.getElementById('labEvents').innerHTML, /Tested: can be approved/);
  assert.equal(text('labLog'), 'Epoch 1/10\nEpoch 2/10');
  assert.equal(document.querySelector('[data-meter="home"] strong').textContent, '2.00% (limit 6.00%)');
  assert.equal(document.querySelector('[data-meter="rent"] strong').textContent, '2.00% (limit 3.00%) · baseline');
  assert.equal(document.querySelector('[data-meter="stock"] strong').textContent, '9.00 pts');
  assert.equal(document.querySelector('[data-meter="passing"] strong').textContent, '2 / 4');
  assert.equal(document.querySelector('[data-stop="test"] button').getAttribute('aria-describedby'), 'why-stop-test');
  assert.equal(document.querySelector('[data-hold="pause_train"] button').disabled, false);
  assert.equal(document.querySelector('[data-hold="continue_train"] button').disabled, true);
});

test('render: testing after training, a saved model, an idle lab and empty charts', () => {
  const { document, canvas, text } = lab();
  training.render(document, { ...FULL, live: { running: true, label: 'Testing model abc · step 2 of 5', stop: {} }, stage: { number: 2 }, tested: false });
  assert.equal(text('labPill'), 'Testing (after training)');
  assert.equal(text('testPill'), 'Testing');
  assert.match(document.getElementById('labEvents').innerHTML, /stage-now/);
  training.render(document, { ...FULL, live: { running: true, label: 'Model tests', test_label: 'Model tests' }, tested: false });
  assert.equal(text('testJob'), 'Model tests');
  training.render(document, { mode: 'model', id: 'b'.repeat(32), state: 'candidate', stop_reason: 'stopped early', reason: 'Too few months', tested: false, epochs: [], accuracy: [] });
  assert.equal(text('labPill'), 'Saved model');
  assert.equal(text('labJob'), 'Model bbbbbbbb · candidate · stopped early');
  assert.equal(text('testPill'), 'Not tested');
  assert.equal(text('labLog'), 'Saved model. Too few months');
  assert.equal(text('testLog'), 'Cleared. New messages appear here.');
  training.render(document, { mode: 'model', id: 'c'.repeat(32), state: 'approved', tested: true, eligible: false, reason: 'Missed the limit', epochs: [], test_messages: ['old', 'new'] });
  assert.equal(text('testPill'), 'Not eligible');
  assert.match(document.getElementById('labEvents').innerHTML, /Missed the limit/);
  const cleared = lab();
  training.render(cleared.document, { epochs: [], test_messages: ['old', 'new'] });
  training.render(cleared.document, { epochs: [], test_messages: ['old', 'new', 'newest'] });
  assert.equal(cleared.text('testLog'), 'newest', 'after Clear only newer messages show');
  training.render(document, { epochs: [], latest_model: 'd'.repeat(32), accuracy: [], test_messages: ['other'] });
  assert.equal(text('testJob'), 'No test running. Last test: model dddddddd');
  assert.equal(text('labLog'), 'Waiting…');
  assert.ok(canvas('lossChart').calls.some(([name, t]) => name === 'fillText' && /No training recorded yet/.test(t)));
  training.render(document, { epochs: [{ epoch: 5, training_loss: 0.5, validation_loss: 0.5, alpha: 0.001 }], tested: false, accuracy: [{ key: 'home', lstm: 1, method: 'lstm' }] });
  assert.equal(text('testJob'), 'No test has run yet. Pick a model on New models and press Test.');
  assert.equal(document.querySelector('[data-meter="home"] strong').textContent, '1.00%');
  training.render(page('').document, FULL);
});

test('render: an empty test lab with hidden charts, and the test lab by its own name', () => {
  const html = LAB('testLab').replace('<article data-view="guess">', '<article data-view="guess" hidden>');
  const { document, canvas } = lab(html);
  training.render(document, { epochs: [], accuracy: [], test_chart: {}, downturn: [], downturn_period: [null, null], tested: false });
  assert.equal(document.getElementById('trainGuessChart').fake, undefined, 'a hidden chart is not drawn');
  assert.ok(canvas('holdoutChart').calls.some(([name, t]) => name === 'fillText' && /Actual and predicted values appear here/.test(t)));
  assert.equal(document.getElementById('testProblem').hidden, true);
  const shown = lab(LAB());
  training.render(shown.document, { epochs: [], accuracy: [], train_chart: null, train_errors: [{ epoch: 1, errors: { home: 1 } }] });
  assert.ok(shown.canvas('trainErrorChart').calls.some(([name, t]) => name === 'fillText' && /average miss/.test(t)));
});

test('charts by themselves: equal values, one month, flat ranges, missing bars and a long message on a phone', () => {
  const { document } = lab();
  const one = document.getElementById('holdoutChart');
  assert.equal(training.drawHoldout(one, { rent: { months: ['2020-01'], actual: [2], predicted: [2] } }, 'nothing'), true);
  assert.equal(training.drawErrors(document.getElementById('trainErrorChart'), [{ epoch: 3, errors: { home: 1, a: 1, b: 1, c: 1 } }, { epoch: 3, errors: { home: 1, a: 1, b: 1, c: 1 } }]), true);
  const narrow = document.getElementById('rangeChart');
  Object.defineProperty(narrow, 'clientWidth', { value: 0 });
  Object.defineProperty(narrow.parentElement, 'clientWidth', { value: 0 });
  globalThis.devicePixelRatio = 2;
  try {
    training.render(document, { epochs: [{ epoch: 1, training_loss: 1, validation_loss: 1, alpha: 0.001 }], ranges: [{ first: 1, last: 1, average: 1 }, { first: 2, last: 2, average: 1 }], accuracy: [] });
  } finally {
    delete globalThis.devicePixelRatio;
  }
  assert.equal(narrow.width, 1200);
  const tiny = lab().document.getElementById('lossChart');
  Object.defineProperty(tiny, 'clientWidth', { value: 100 });
  training.render(tiny.ownerDocument, { epochs: [], accuracy: [] });
  assert.ok(tiny.fake.calls.filter(([name]) => name === 'fillText').length > 1, 'the message wraps onto more lines');
  const plain = lab().document.getElementById('lossChart');
  plain.getContext = () => ({ ...plain.getContext.call ? {} : {}, setTransform() {}, clearRect() {}, fillText() {} });
  delete plain.getContext;
});

test('helpers: number format, colour scale, ranges on a log scale, chips, the layout drawing and the memory meter', () => {
  assert.equal(training.fmt(null), '—');
  assert.equal(training.fmt(0.00001), '1.00e-5');
  assert.equal(training.fmt(0), '0.0000');
  assert.equal(training.colorScale(-1), 'rgb(52,211,153)');
  assert.equal(training.colorScale(2), 'rgb(248,113,113)');
  assert.deepEqual(training.logRange([NaN, -1]), [1e-3, 1]);
  assert.equal(training.logRange([2, 2])[0] < 2, true);
  assert.match(training.architecture({}), /\? months × each series/);
  assert.match(training.architecture({ layers: 1, dense: 'linear' }), /1 layer ×.*none \(direct\)/s);
  const { window, document } = lab();
  assert.equal(training.holdoutChips(page('').document, {}), null);
  document.getElementById('holdoutSeries').dataset.chosen = 'rent';
  assert.equal(training.holdoutChips(document, FULL.test_chart), 'rent');
  assert.equal(training.holdoutChips(document, FULL.test_chart), 'rent', 'same outputs: the chips stay');
  assert.equal(training.holdoutChips(document, null), '');
  assert.equal(training.renderMemory(document, { ram: { percent: 82, ceiling: 85, pause_at: 80, slots: 1, in_use: 1 } }), true);
  assert.ok(document.getElementById('memoryMeter').classList.contains('warn'));
  assert.equal(document.getElementById('memorySlots').textContent, '1 of 1 job slot in use');
  training.renderMemory(document, { ram: { percent: 'x', ceiling: 85, pause_at: 80, slots: 2, in_use: 0 } });
  assert.ok(document.getElementById('memoryMeter').classList.contains('ok'));
  assert.equal(training.renderMemory(document, {}), false);
  const bare = page('<div id="memoryMeter"></div>');
  assert.equal(training.renderMemory(bare.document, { ram: { percent: 90, ceiling: 85, pause_at: 80 } }), true);
  void window;
});

test('live updates: follow the job picked, redraw on hover, chips, tabs, theme and resize; a finished test reloads in place', async () => {
  const { window, document } = lab();
  const queries = [], waits = [], redraws = [];
  const answers = [{ ok: true, json: async () => FULL }, { ok: false }];
  const fetcher = async (url) => { queries.push(url); if (!answers.length) throw new Error('offline'); return answers.shift(); };
  let next = null;
  const restoreGlobals = globalSet({ addEventListener: (name, fn) => redraws.push(fn), location: { search: '?job=7' } });
  try {
    assert.equal(training.start(document, fetcher, (fn, ms) => { waits.push(ms); next = fn; return 1; }), true);
    await tick(); await tick();
    assert.deepEqual(queries, ['/admin/training/data?job=7']);
    assert.equal(waits.at(-1), 2000);
    const canvas = document.getElementById('lossChart');
    fire(window, canvas, 'mousemove', { offsetX: 90 });
    fire(window, canvas, 'mouseleave');
    fire(window, document.querySelector('#holdoutSeries button[data-key="rent"]'), 'click');
    assert.equal(document.getElementById('holdoutSeries').dataset.chosen, 'rent');
    fire(window, document.getElementById('holdoutSeries'), 'click');
    fire(window, document.querySelector('[data-view="guess"]'), 'click');
    redraws[0]();
    document.body.insertAdjacentHTML('beforeend', '<button role="tab" id="t">Tab</button>');
    fire(window, document.getElementById('t'), 'click');
    fire(window, document.body, 'click');
    fire(window, document, 'themechange');
    await new Promise((r) => setTimeout(r, 5));
    const pick = document.getElementById('pick');
    pick.value = 'model:' + 'a'.repeat(32);
    fire(window, pick, 'change');
    await tick();
    assert.equal(queries.at(-1), '/admin/training/data?model=' + 'a'.repeat(32));
    await next(); await tick();
    assert.equal(waits.at(-1), 2000, 'still the last picture after a failed reply');
  } finally {
    restoreGlobals();
  }
  // Test page: a test that finishes reloads the page where it was scrolled.
  const testPage = lab(LAB('testLab') + '<div id="main"></div>');
  const store = memoryStorage();
  const reloads = [];
  const answersT = [{ ok: true, json: async () => ({ ...FULL, live: { running: true, tests: [{ id: '9', title: 'Model tests' }], test: '9' } }) },
    { ok: true, json: async () => ({ ...FULL, live: { running: false, tests: [] } }) }];
  let nextT = null;
  const restoreT = globalSet({ location: { pathname: '/admin/testing', search: '?test=9', reload: () => reloads.push(1) }, sessionStorage: store });
  try {
    training.start(testPage.document, async (url) => { queries.push(url); return answersT.shift(); }, (fn) => { nextT = fn; });
    await tick(); await tick();
    assert.equal(queries.at(-1), '/admin/training/data?test=9');
    await nextT(); await tick();
    assert.deepEqual(reloads, [1]);
    assert.equal(JSON.parse(store.data['mm-admin-place']).path, '/admin/testing?test=9');
  } finally {
    restoreT();
  }
  // Inside the Pages admin page, the screen it names is read and reloaded, not the Pages address.
  const shownReloads = [];
  const answersP = [{ ok: true, json: async () => ({ ...FULL, live: { running: true, tests: [{ id: '9', title: 'Model tests' }], test: '9' } }) },
    { ok: true, json: async () => ({ ...FULL, live: { running: false, tests: [] } }) }];
  let nextP = null;
  const restoreP = globalSet({ location: { pathname: '/MarketMirror/admin.html', search: '?p=x', reload: () => shownReloads.push('pages') },
    mmAdminPage: { pathname: '/admin/testing', search: '?test=9', reload: () => shownReloads.push('screen') }, sessionStorage: store });
  try {
    training.start(lab(LAB('testLab') + '<div id="main"></div>').document, async (url) => { queries.push(url); return answersP.shift(); }, (fn) => { nextP = fn; });
    await tick(); await tick();
    assert.equal(queries.at(-1), '/admin/training/data?test=9');
    await nextP(); await tick();
    assert.deepEqual(shownReloads, ['screen']);
  } finally {
    restoreP();
  }
  // A reply that arrives after a newer request is ignored.
  const racing = lab();
  let release = null;
  const slow = new Promise((r) => { release = r; });
  const answersR = [slow, { ok: true, json: async () => ({ epochs: [], accuracy: [], live: { running: false } }) }];
  training.start(racing.document, () => answersR.shift(), () => 1);
  fire(racing.window, racing.document.getElementById('pick'), 'change');
  await tick();
  release({ ok: true, json: async () => FULL });
  await tick(); await tick();
  assert.equal(racing.document.getElementById('labPill').textContent, 'Idle');
  assert.equal(training.start(page('').document), false);
  const noUrl = lab(LAB().replace(' data-url="/admin/training/data"', ''));
  const seen = [];
  training.start(noUrl.document, async (url) => { seen.push(url); return { ok: false }; }, () => 1);
  await tick();
  assert.deepEqual(seen, ['/admin/training/data']);
});

test('the rarer ways through each chart, meter, message list and live update', async () => {
  // Pickers: no pickers, a picker with no charts after it, no storage, blocked storage, and no redraw given.
  assert.equal(training.initPickers({}), true);
  const lone = page('<div class="chart-pick" id="p"><button data-view="a"></button></div>');
  training.initPickers(lone.document, undefined, null);
  const kept = page('<div class="chart-pick" id="p"><button data-view="a"></button></div><div><section data-view="a"></section></div>');
  training.initPickers(kept.document, undefined, { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } });
  fire(kept.window, kept.document.querySelector('button'), 'click');
  assert.equal(kept.document.querySelector('section').hidden, false);
  // A lab with only some parts, odd numbers and outputs with no friendly name.
  const odd = lab(LAB().replace('height="320"', 'height="tall"').replace('<pre id="labLog"></pre>', '').replace('<figure data-meter="stage">', '<figure data-meter="gone">'));
  const data = {
    epochs: [{ epoch: 0, training_loss: 1, validation_loss: 1, alpha: 0.001 }, { epoch: 5, training_loss: Infinity, validation_loss: 1, alpha: 0.001 }], maximum: 10,
    events: [{ kind: 'note', text: 'no epoch' }], test_chart: { odd: { months, actual: [1, 2, 3], predicted: [1, 2, 3] } },
    train_chart: { epoch: 2, months, series: { odd: { actual: [1, 2, 3], predicted: [1, 2, 3] } } }, architecture: { dense: 'relu' },
    live: { running: true }, tested: true, eligible: false,
  };
  training.render(odd.document, data, 0);
  training.render(odd.document, data, 100000);
  assert.match(odd.text('holdoutNote'), /^odd: 3 held-out months/);
  assert.match(odd.text('trainGuessNote'), /^odd: the model's guesses/);
  assert.match(odd.document.querySelector('#holdoutSeries button').textContent, /^odd$/);
  assert.match(odd.document.getElementById('labEvents').innerHTML, /Not eligible\./);
  assert.match(odd.document.getElementById('trainEvents').innerHTML, /testing<\/span><span>no epoch/);
  assert.match(odd.document.getElementById('architecture').innerHTML, /\? units · relu/);
  const log = odd.document.getElementById('testLog');
  log.removeAttribute('data-cleared'); delete log.dataset.clearedAfter;
  training.render(odd.document, { mode: 'model', id: 'e'.repeat(32), state: 'retired', tested: true });
  assert.equal(odd.text('testLog'), 'Tested. ');
  const saved = lab();
  training.render(saved.document, { epochs: [{ epoch: 0 }], maximum: 10 });
  assert.equal(saved.document.querySelector('[data-meter="progress"] strong').textContent, '—');
  training.render(saved.document, { live: { running: true, label: 'Model tests for abcd1234' } });
  assert.equal(saved.text('testPill'), 'Testing');
  training.render(saved.document, { mode: 'model', id: 'e'.repeat(32), state: 'retired' });
  assert.equal(saved.text('labLog'), 'Saved model. ');
  // Job lists with names missing, and the test count with no list.
  training.renderMemory(saved.document, { ram: { percent: 1, ceiling: 85, pause_at: 80 }, jobs: [{ state: 'running' }], queue: [{ position: 1 }] });
  assert.match(saved.document.getElementById('memoryJobs').innerHTML, /<li><\/li><li>Waiting #1:  · <\/li>/);
  training.renderJobPick(saved.document, { trainings: [{ id: '1' }, { id: '2' }] }, 'train');
  assert.equal(training.testFinished({ tests: [{}] }, {}), true);
  // A finished test with storage that cannot be written, and an address with no search part.
  const testPage = lab(LAB('testLab'));
  const reloads = [];
  const restoreA = globalSet({ location: { pathname: '/admin/testing', reload: () => reloads.push(1) }, sessionStorage: { setItem() { throw new Error('blocked'); } } });
  const answers = [{ ok: true, json: async () => ({ live: { running: true, tests: [{ id: '1', title: 'T' }] } }) }, { ok: true, json: async () => ({ live: { running: false } }) }];
  let next = null;
  try {
    training.start(testPage.document, async () => answers.shift(), (fn) => { next = fn; });
    await tick(); await tick();
    await next(); await tick();
  } finally {
    restoreA();
  }
  assert.deepEqual(reloads, [1]);
  // No page address at all, and an older request that fails after a newer one was sent.
  const restoreB = globalSet({ location: undefined });
  const racing = lab();
  let fail = null;
  const slow = new Promise((resolve, reject) => { fail = reject; });
  const queue = [slow, { ok: true, json: async () => ({ live: { running: false } }) }];
  const waits = [];
  try {
    training.start(racing.document, () => queue.shift(), (fn, ms) => { waits.push(ms); return 1; });
    fire(racing.window, racing.document.getElementById('pick'), 'change');
    await tick();
    fail(new Error('offline'));
    await tick(); await tick();
  } finally {
    restoreB();
  }
  assert.deepEqual(waits, [10000], 'only the newer request schedules the next look');
});


test('render: many test stage lines do not push the alpha changes out of What happened', () => {
  const { document } = lab();
  const stages = Array.from({ length: 120 }, (_, n) => ({ kind: 'stage', epoch: null, text: `Testing 3/5: downturn refit epoch ${n}` }));
  training.render(document, { ...FULL, events: [{ kind: 'alpha', epoch: 164, text: 'alpha 0.0003 → 0.00021' }, ...stages] }, 120);
  assert.match(document.getElementById('trainEvents').innerHTML, /alpha 0.0003/);
  assert.doesNotMatch(document.getElementById('trainEvents').innerHTML, /downturn refit/);
});

test('testing step 3: the retrained copy draws its loss, and each earlier period shows as soon as it is scored', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page('<canvas id="refit" height="200"></canvas>');
  const canvas = document.getElementById('refit');
  t.drawRefit(canvas, []);
  assert.ok(canvas.getContext().calls.some((c) => c[0] === 'fillText' && /step 3/.test(c[1])), 'an empty chart says when it will fill');
  t.drawRefit(canvas, [{ label: 'Downturn copy', total: 1000, points: [[20, 0.9, 1.1], [40, 0.7, 0.95]] }]);
  assert.ok(canvas.getContext().calls.filter((c) => c[0] === 'lineTo').length >= 2, 'two loss lines');
  const wide = page('<canvas id="refit" height="200"></canvas>').document.getElementById('refit');
  t.drawRefit(wide, [{ label: 'Earlier period 1', total: 1000, points: [[20, 64, 5.5e6], [40, 60, 5.4e6]] }]);
  const labels = wide.getContext().calls.filter((c) => c[0] === 'fillText' && c[2] === 52).map((c) => Number(String(c[1]).replace(/,/g, ''))).filter(Number.isFinite);
  assert.ok(Math.min(...labels) <= 64 && Math.max(...labels) >= 5.4e6, 'the scale covers both the training loss and the checking loss');
  assert.match(t.periodTable([]), /No earlier periods scored yet/);
  const one = t.periodTable([{ number: 1, of: 4, first: '2016-12', last: '2018-11', series: [{ key: 'home', name: 'Home values (middle)', lstm: 2.5, baseline: 6.36, better: true, unit: '%' },
    { key: 'stock', name: 'Stock returns', lstm: 2.2, baseline: 2.17, better: false, unit: 'pts' }] }]);
  assert.match(one, /1 of 4 periods scored/);
  assert.match(one, /2\.50% vs 6\.36%/);
  assert.match(one, /2\.20 pts vs 2\.17 pts <span class="tag warn">Baseline/);
  assert.match(one, /LSTM passed in<\/strong><\/td><td>1 of 1<\/td><td>0 of 1 \(must be all\)/);
  const limited = t.periodTable([{ number: 1, of: 1, first: "2016-12", last: "2018-11", series: [
    { key: "home", name: "Home values (middle)", lstm: 6.5, baseline: 7.0, better: true, limit: 5.0, unit: "%" },
    { key: "rent", name: "Rent", lstm: 7.0, baseline: 6.5, better: false, limit: 6.0, unit: "%" }] }]);
  assert.match(limited, /6\.50% vs 7\.00% \(limit 5\.0%\) <span class="tag bad">Neither passes<\/span>/, "beating the baseline is not enough over the limit");
  assert.match(limited, /7\.00% vs 6\.50% \(limit 6\.0%\) <span class="tag bad">Neither passes<\/span>/);
  assert.match(limited, /LSTM passed in<\/strong><\/td><td>0 of 1 \(must be all\)/);
});

test('Stop, Pause and Continue act on the job shown in the Show list', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page(`<div data-stop="test"><form data-hold="pause_test"><input type="hidden" name="job" value="kind:test"><button>Pause</button></form>
    <form><input type="hidden" name="job" value="kind:test"><button class="btn btn-danger">Stop</button></form></div>`);
  t.syncStop(document, { stop: { test: true, pause_test: true }, test: 'abc123' });
  assert.deepEqual([...document.querySelectorAll('input[name=job]')].map((i) => i.value), ['abc123', 'abc123']);
  t.syncStop(document, { stop: { test: false } });
  assert.deepEqual([...document.querySelectorAll('input[name=job]')].map((i) => i.value), ['kind:test', 'kind:test'], 'with no test shown, the newest test');
});

test('every admin chart has a written summary and its lines differ by pattern, not color alone (NFR-PLT-04)', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page('<canvas id="refit" height="200"></canvas><canvas id="errs" height="200"></canvas>');
  const refit = document.getElementById('refit');
  t.drawRefit(refit, [{ label: 'Downturn copy', total: 1000, points: [[20, 0.9, 1.1], [40, 0.7, 0.95]] }]);
  assert.equal(refit.getAttribute('role'), 'img');
  assert.match(refit.getAttribute('aria-label'), /Downturn copy: epoch 40 of 1,000\. Training loss 0\.7.* \(solid\), checking loss 0\.95.* \(dashed\)/);
  assert.ok(refit.getContext().calls.some((c) => c[0] === 'setLineDash' && Array.isArray(c[1]) && c[1].length), 'checking loss is dashed');
  const errs = document.getElementById('errs');
  t.drawErrors(errs, [{ epoch: 10, errors: { home: 2, rent: 3 } }, { epoch: 20, errors: { home: 1.5, rent: 2.5 } }]);
  assert.match(errs.getAttribute('aria-label'), /Now: Home values \(middle\) 1\.5.*, Rent 2\.5/);
  const dashes = errs.getContext().calls.filter((c) => c[0] === 'setLineDash').map((c) => JSON.stringify(c[1]));
  assert.ok(new Set(dashes).size >= 2, 'each output has its own line pattern');
});

test('the hybrid twin: its training loss for each forecast, and its scores beside the model\'s', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page('<canvas id="twin" height="300"></canvas>');
  const canvas = document.getElementById('twin');
  t.drawTwin(canvas, {});
  assert.ok(canvas.getContext().calls.some((c) => c[0] === 'fillText' && /at the same time as the model/.test(c[1])), 'an empty chart says when the twin trains');
  const training = { home: [[1, 'neighbors and San Diego', 0.9, 1.0], [2, 'neighbors and San Diego', 0.7, 0.8], [3, 'fine-tuned on San Diego', 0.6, 0.75]], rent: [[1, 'San Diego', 0.5, null], [2, 'San Diego', 0.4, 0.6]] };
  assert.equal(t.drawTwin(canvas, training), true);
  const calls = canvas.getContext().calls;
  assert.ok(calls.some((c) => c[0] === 'fillText' && c[1] === 'Home values (middle)') && calls.some((c) => c[0] === 'fillText' && c[1] === 'Rent'));
  assert.ok(calls.filter((c) => c[0] === 'setLineDash' && JSON.stringify(c[1]) === '[2,3]').length >= 1, 'the switch to fine-tuning is marked');
  assert.match(canvas.getAttribute('aria-label') || canvas.textContent || '', /Last checking loss: Home values \(middle\) 0\.75/);
  assert.match(t.twinTable([], null), /tested at the same time as the model/);
  const html = t.twinTable([{ key: 'home', name: 'Home <values>', periods: 6, model_passed: 4, twin_passed: 6, model_mean: 3.1, twin_mean: 2.2, unit: '%' },
    { key: 'stock', name: 'Stock returns', periods: 6, model_passed: 0, twin_passed: 0, model_mean: null, twin_mean: 4.4, unit: 'pts' }], 'a'.repeat(32));
  assert.match(html, /Home &lt;values&gt;/);
  assert.match(html, /4 of 6<\/td><td>6 of 6/);
  assert.match(html, /3\.10%<\/td><td>2\.20%<\/td><td><span class="tag ok">Hybrid twin/);
  assert.match(html, /—<\/td><td>4\.40 pts<\/td><td>—/);
  assert.match(html, new RegExp(`/admin/models/${'a'.repeat(32)}/evidence#twin`));
  assert.doesNotMatch(t.twinTable([{ key: 'home', name: 'H', periods: 1 }], '../x'), /evidence/);
});

test('the loss chart runs to the fewest epochs or as far as training went, not to the most allowed', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page('<section id="lab"><canvas id="lossChart" height="300"></canvas></section>');
  t.render(document, { epochs: [{ epoch: 10, training_loss: 1, validation_loss: 1, alpha: 0.001 }, { epoch: 999, training_loss: 0.5, validation_loss: 0.6, alpha: 0.001 }], minimum: 1000, maximum: 3000 });
  const labels = document.getElementById('lossChart').getContext().calls.filter((c) => c[0] === 'fillText').map((c) => String(c[1]));
  assert.ok(labels.includes('1,000') && !labels.includes('3,000'), labels.join('|'));
});

test('every chart names its lines and bars, and both models show together', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page('<section id="lab"><canvas id="lossChart" height="340"></canvas><canvas id="accuracyChart" height="320"></canvas><div id="periodTable"></div><div id="twinTable"></div></section>');
  t.render(document, {
    epochs: [{ epoch: 1, training_loss: 1, validation_loss: 1, alpha: 0.001 }, { epoch: 2, training_loss: 0.5, validation_loss: 0.6, alpha: 0.001 }], minimum: 10,
    accuracy: [{ key: 'home', name: 'Home', lstm: 3, baseline: 4, limit: 5, method: 'lstm', unit: '%' }],
    periods: [{ number: 1, of: 1, first: '2016-12', last: '2018-11', series: [{ key: 'home', name: 'Home', lstm: 3, baseline: 4, better: true, limit: 5, unit: '%' }] }],
    twin_periods: [{ kind: 'holdout', first: '2024-11', last: '2026-10', series: { home: { twin: 2.5, passed: true } } }, { kind: 'earlier', first: '2016-12', last: '2018-11', series: { home: { twin: 6, passed: false } } }],
    twin: [{ key: 'home', name: 'Home', periods: 2, model_passed: 2, twin_passed: 1, model_mean: 3, twin_mean: 4.2, unit: '%' }], twin_model: 'a'.repeat(32),
  });
  const words = (id) => document.getElementById(id).getContext().calls.filter((c) => c[0] === 'fillText').map((c) => String(c[1]));
  for (const w of ['Training loss', 'Checking loss', 'Alpha (right scale)', 'Best range', 'Fewest epochs', 'Epoch', 'Loss (log scale)']) assert.ok(words('lossChart').includes(w), w);
  for (const w of ['This model (LSTM)', 'Hybrid twin', 'Baseline', 'Limit', '3.00 · 2.50 vs 4.00 %']) assert.ok(words('accuracyChart').includes(w), w);
  const table = document.getElementById('periodTable').innerHTML;
  assert.match(table, /Hybrid twin 6\.00% <span class="tag bad">Fails/);
  assert.match(table, /Hybrid twin passed in<\/strong><\/td><td>0 of 1/);
  assert.match(document.getElementById('twinTable').innerHTML, /1 of 2/);
});

test('the arrows under the header move through what the charts show, and a training that starts testing opens its test', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const admin = await import('../../admin_ui/assets/admin.mjs');
  const { window, document } = page(`<div id="jobBar" data-url="/admin/job" hidden><span id="jobBarTitle"></span><span id="jobBarDetail"></span><span id="jobBarFill"></span>
    <a id="jobBarLink"></a><span id="jobBarStep" hidden><button id="jobBarPrev"></button><span id="jobBarCount"></span><button id="jobBarNext"></button></span></div>
    <section id="lab" data-url="/admin/training/data"><span class="job-step"><span data-job-name>Last training</span>
    <select id="pick" data-job-select hidden><option value="">Last training</option><optgroup label="Saved models" data-saved><option value="model:${'a'.repeat(32)}">A</option><option value="model:${'b'.repeat(32)}">B</option></optgroup></select></span>
    <span id="labPill"></span><span id="labJob"></span><canvas id="lossChart"></canvas></section>`);
  const asked = [];
  const fetcher = async (url) => { asked.push(url); return { ok: true, json: async () => (url === '/admin/job' ? { running: false } : { epochs: [], live: { running: false, trainings: [] } }) }; };
  t.start(document, fetcher, () => 0);
  admin.watchJobBar(document, fetcher, () => 0, 100);
  await tick(); await tick();
  const pick = document.getElementById('pick');
  const bar = document.getElementById('jobBar');
  assert.equal(bar.hidden, false, 'on Train the bar under the header stays, even with nothing running');
  assert.equal(document.getElementById('jobBarStep').hidden, false);
  assert.equal(document.getElementById('jobBarTitle').textContent, 'Showing');
  assert.equal(document.getElementById('jobBarCount').textContent, 'view 1 of 3');
  fire(window, document.getElementById('jobBarNext'), 'click');
  assert.equal(pick.value, `model:${'a'.repeat(32)}`);
  assert.equal(document.getElementById('jobBarDetail').textContent, 'A');
  fire(window, document.getElementById('jobBarPrev'), 'click');
  fire(window, document.getElementById('jobBarPrev'), 'click');
  assert.equal(pick.value, `model:${'b'.repeat(32)}`, 'the arrows wrap around');
  assert.equal(document.getElementById('jobBarCount').textContent, 'view 3 of 3');
  await tick();
  assert.ok(asked.some((u) => u.includes(`model=${'b'.repeat(32)}`)), 'the charts follow the arrows');
  assert.equal(document.querySelector('[data-job-name]').textContent, 'B', 'the name beside the status follows too');
  delete document.mmPageSteps;

  const solo = page(`<select data-job-select><option value="">Last training</option><optgroup label="Saved models" data-saved><option value="model:${'a'.repeat(32)}">A</option><option value="model:${'b'.repeat(32)}">B</option></optgroup></select>`).document;
  t.renderJobPick(solo, { trainings: [{ id: '9', title: 'Testing model aaaaaaaa', model: 'a'.repeat(32) }] }, 'train');
  const shownNow = [...solo.querySelector('select').options].map((o) => o.textContent);
  assert.deepEqual(shownNow, ['Testing model aaaaaaaa', 'B'], 'the model a running job works on is listed once, as the running job');
  const only = page(`<select data-job-select><option value="">Last test</option><optgroup label="Saved models" data-saved><option value="model:${'a'.repeat(32)}">A</option></optgroup></select>`).document;
  t.renderJobPick(only, { tests: [{ id: '4', title: 'Testing model aaaaaaaa', model: 'a'.repeat(32) }] }, 'test');
  assert.equal(only.querySelector('select').options.length, 1, 'one test running and nothing else: nothing to step through');

  const clicked = [];
  const doc = page('<div></div>').document;
  doc.defaultView.HTMLAnchorElement.prototype.click = function () { clicked.push(this.getAttribute('href')); };
  globalThis.sessionStorage = memoryStorage();
  assert.equal(t.followTest(doc, { shown_testing: null }, null), false);
  assert.equal(t.followTest(doc, { shown_testing: '7' }, { value: `model:${'a'.repeat(32)}` }), false, 'a saved model on screen stays');
  assert.equal(t.followTest(doc, { shown_testing: '7' }, { value: '' }), true);
  assert.deepEqual(clicked, ['/admin/testing?test=7#test-model']);
  assert.equal(t.followTest(doc, { shown_testing: '7' }, { value: '' }), false, 'only once per test');
});

test('the scorecard draws one row per test, with a tick or cross for each model, and fits a phone', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page('<canvas id="score" height="300"></canvas>');
  const canvas = document.getElementById('score');
  t.drawScorecard(canvas, { rows: [], unit: '%' }, 'Rent');
  assert.match(canvas.getAttribute('aria-label'), /no test scores yet/);
  const card = { unit: '%', rows: [
    { label: 'Newest held-out months', lstm: 3, baseline: 2, limit: 6, twin: 1.5, lstmPass: false, twinPass: true },
    { label: 'Housing downturn 2022-07 to 2023-06', lstm: 40, baseline: 5, limit: 6, twin: null, lstmPass: false, twinPass: null }] };
  assert.equal(t.drawScorecard(canvas, card, 'Rent'), true);
  const texts = canvas.getContext().calls.filter((c) => c[0] === 'fillText').map((c) => c[1]);
  assert.ok(texts.includes('LSTM') && texts.includes('Twin') && texts.includes('✗') && texts.includes('✓') && texts.includes('–'));
  assert.ok(texts.some((x) => /40\.0 →/.test(x)), 'a miss past the scale is written at the edge instead of running off it');
  assert.match(canvas.getAttribute('aria-label'), /this model passed 0 of 2 tests, the hybrid twin 1 of 2/);
});

test('the Train rings show the start in use, the losses and the time left with its finishing time', async () => {
  const t = await import('../../admin_ui/assets/training.mjs');
  const { document } = page(`<section id="lab">${['progress', 'training', 'validation'].map((m) => `<figure data-meter="${m}"><svg><circle class="value"></circle></svg><strong></strong></figure>`).join('')}
    <figure data-meter="eta"><svg><circle class="value"></circle></svg><figcaption><strong></strong><span>Time left<span class="visually-hidden"> (estimate)</span></span></figcaption></figure></section>`);
  t.render(document, { epochs: [{ epoch: 1, training_loss: 2, validation_loss: 2 }, { epoch: 300, training_loss: 1, validation_loss: 1.5 }], maximum: 3000,
    messages: ['Start 1 of 5: seed 1', 'Start 2 of 5: seed 2'], live: { running: true, label: 'Model training (x)', job: 'j1', jobs: [{ id: 'j1', seconds: 3600, eta_seconds: 7200 }] } });
  assert.equal(document.querySelector('[data-meter="progress"] strong').textContent, '300 / 3,000 · start 2 of 5');
  assert.equal(document.querySelector('[data-meter="eta"] strong').textContent, '2 h');
  assert.match(document.querySelector('[data-meter="eta"] figcaption span').textContent, /^Time left · done .+ \(estimate\)$/);
  assert.equal(document.querySelector('[data-meter="training"] strong').textContent, '1.00000');
});
