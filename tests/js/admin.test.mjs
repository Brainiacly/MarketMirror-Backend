// /tests/js/admin.test.mjs
import assert from 'node:assert/strict';
import test from './select-test.mjs';

function page(running = 'true') {
  const nodes = {
    job: {dataset: {running, jobUrl: '/admin/job'}},
    'job-label': {textContent: ''},
    'job-log': {textContent: '', scrollTop: 0, scrollHeight: 90},
  };
  return {nodes, getElementById: id => nodes[id]};
}

function queue() {
  const waiting = [];
  const schedule = (fn, ms) => waiting.push([fn, ms]);
  const next = async () => { const [fn] = waiting.shift(); await fn(); };
  return {waiting, schedule, next};
}

test('job panel stays idle when nothing is running', async () => {
  assert.equal((await import('../../admin_ui/assets/admin.mjs')).watchJob(page('false')), false);
  const empty = {getElementById: () => null};
  assert.equal((await import('../../admin_ui/assets/admin.mjs')).watchJob(empty), false);
});

test('job panel polls until the job finishes', async () => {
  const {watchJob} = await import('../../admin_ui/assets/admin.mjs');
  const doc = page();
  const q = queue();
  const replies = [
    {ok: false},
    {ok: true, json: async () => ({running: true, label: 'Data update is running', log: 'one'})},
    {ok: true, json: async () => ({running: false, label: 'Data update finished', log: 'two'})},
  ];
  const urls = [];
  const fetcher = async (url, options) => { urls.push([url, options.cache]); return replies.shift(); };
  let reloads = 0;
  const reload = () => { reloads += 1; };
  assert.equal(watchJob(doc, fetcher, q.schedule, 10, 'job', reload), true);
  assert.equal(q.waiting[0][1], 10);
  await q.next();
  assert.equal(q.waiting.length, 0);
  q.schedule(async () => {}, 0); q.waiting.shift();
  watchJob(doc, fetcher, q.schedule, 10, 'job', reload);
  await q.next();
  assert.equal(doc.nodes['job-label'].textContent, 'Data update is running');
  assert.equal(doc.nodes['job-log'].scrollTop, 90);
  await q.next();
  assert.equal(doc.nodes['job-label'].textContent, 'Data update finished');
  assert.equal(doc.nodes.job.dataset.running, 'false');
  assert.equal(q.waiting.length, 0);
  assert.equal(reloads, 1, 'the page reloads once so its statuses show the result');
  assert.deepEqual(urls[0], ['/admin/job', 'no-store']);
});

test('system tests panel uses its own label and output', async () => {
  const {watchJob} = await import('../../admin_ui/assets/admin.mjs');
  const nodes = {'tests-run': {dataset: {running: 'true', jobUrl: '/admin/tests/status', label: 'test-label', log: 'test-output'}},
                 'test-label': {textContent: ''}, 'test-output': {textContent: '', scrollTop: 0, scrollHeight: 5}};
  const q = queue();
  let reloads = 0;
  watchJob({getElementById: id => nodes[id]}, async () => ({ok: true, json: async () => ({running: false, label: 'Tests passed', log: 'done'})}),
           q.schedule, 5, 'tests-run', () => { reloads += 1; });
  await q.next();
  assert.equal(nodes['test-label'].textContent, 'Tests passed');
  assert.equal(nodes['test-output'].textContent, 'done');
  assert.equal(reloads, 1);
});

test('job panel keeps the last status when the connection drops', async () => {
  const {watchJob} = await import('../../admin_ui/assets/admin.mjs');
  const doc = page();
  const q = queue();
  watchJob(doc, async () => { throw new Error('offline'); }, q.schedule, 5);
  await q.next();
  assert.equal(q.waiting.length, 1);
  assert.equal(doc.nodes['job-label'].textContent, '');
});

function element(extra = {}) {
  const listeners = {}, classes = new Set(), attrs = {};
  return {listeners, attrs, dataset: {}, textContent: '', className: '',
    classList: {toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: c => classes.has(c)},
    setAttribute: (k, v) => { attrs[k] = String(v); }, getAttribute: k => attrs[k] ?? null,
    addEventListener: (n, fn, capture) => { listeners[n] = fn; }, ...extra};
}

test('sidebar collapses and remembers the choice; the menu opens it on small screens', async () => {
  const {initSidebar} = await import('../../admin_ui/assets/admin.mjs');
  const label = {textContent: ''}, icon = {textContent: ''};
  const toggle = element({querySelector: sel => sel === '.label' ? label : icon});
  const menu = element(), side = element(), body = element();
  const doc = {body, getElementById: id => ({sidebarToggle: toggle, menuButton: menu, sidebar: side})[id]};
  const store = new Map();
  const storage = {getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v)};
  assert.equal(initSidebar({getElementById: () => null}, storage), false);
  store.set('mm-admin-sidebar', 'collapsed');
  assert.equal(initSidebar(doc, storage), true);
  assert.equal(body.classList.contains('collapsed'), true);
  assert.equal(label.textContent, 'Expand sidebar');
  toggle.listeners.click();
  assert.equal(body.classList.contains('collapsed'), false);
  assert.equal(toggle.attrs['aria-expanded'], 'true');
  assert.equal(store.get('mm-admin-sidebar'), 'open');
  menu.listeners.click();
  assert.equal(side.classList.contains('open'), true);
  const broken = {getItem() { throw new Error('x'); }, setItem() { throw new Error('x'); }};
  assert.equal(initSidebar(doc, broken), true);
  assert.equal(initSidebar({...doc, getElementById: id => ({sidebarToggle: toggle, sidebar: side})[id]}), true);
});

test('forms that need confirmation ask first; Cancel keeps everything', async () => {
  const {initConfirm} = await import('../../admin_ui/assets/admin.mjs');
  assert.equal(initConfirm({getElementById: () => null}), false);
  const dialog = element({showModal() { this.open = true; }, close() { this.open = false; }});
  const ok = element(), cancel = element(), title = element(), text = element();
  const docListeners = {};
  const doc = {getElementById: id => ({confirmDialog: dialog, confirmOk: ok, confirmCancel: cancel, confirmTitle: title, confirmText: text})[id],
    addEventListener: (n, fn) => { docListeners[n] = fn; }};
  assert.equal(initConfirm(doc), true);
  let submitted = 0;
  const form = {dataset: {confirm: 'Every table is replaced.', confirmTitle: 'Restore?', confirmAction: 'Confirm restore', danger: ''},
    checkValidity: () => true, requestSubmit: () => { submitted++; }};
  let prevented = false;
  docListeners.submit({target: form, preventDefault: () => { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(dialog.open, true);
  assert.equal(title.textContent, 'Restore?');
  assert.equal(ok.className, 'btn btn-danger');
  cancel.listeners.click();
  assert.equal(dialog.open, false);
  assert.equal(submitted, 0);
  docListeners.submit({target: form, preventDefault() {}});
  ok.listeners.click();
  assert.equal(submitted, 1);
  assert.equal(form.dataset.confirmed, 'yes');
  ok.listeners.click();
  assert.equal(submitted, 1);
  let plainPrevented = false;
  docListeners.submit({target: {dataset: {}}, preventDefault: () => { plainPrevented = true; }});
  docListeners.submit({target: form, preventDefault: () => { plainPrevented = true; }});
  docListeners.submit({target: {dataset: {confirm: 'x'}, checkValidity: () => false}, preventDefault: () => { plainPrevented = true; }});
  assert.equal(plainPrevented, false);
  const fallback = {dataset: {confirm: 'x'}, checkValidity: () => true, submit: () => { submitted++; }};
  docListeners.submit({target: fallback, preventDefault() {}});
  assert.equal(title.textContent, 'Are you sure?');
  assert.equal(ok.textContent, 'Continue');
  assert.equal(ok.className, 'btn btn-primary');
  ok.listeners.click();
  assert.equal(submitted, 2);
});

test('Copy output copies the output text', async () => {
  const {initCopy} = await import('../../admin_ui/assets/admin.mjs');
  const listeners = {};
  const source = {textContent: 'log text'};
  const doc = {addEventListener: (n, fn) => { listeners[n] = fn; }, getElementById: () => source};
  const copied = [];
  initCopy(doc, {writeText: async t => { copied.push(t); }});
  const button = {dataset: {copy: 'log'}, textContent: 'Copy output'};
  await listeners.click({target: {closest: () => button}});
  assert.deepEqual(copied, ['log text']);
  assert.equal(button.textContent, 'Copied');
  await listeners.click({target: {closest: () => null}});
  initCopy(doc, {writeText: async () => { throw new Error('denied'); }});
  await listeners.click({target: {closest: () => button}});
  assert.equal(button.textContent, 'Select the text to copy');
});

test('a button that names a place lands there after the page reloads; others keep the scroll spot', async () => {
  const { initKeepPlace } = await import('../../admin_ui/assets/admin.mjs');
  const store = new Map();
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) };
  const main = { scrollTop: 300 };
  let submit = null;
  let landed = null;
  const target = { scrollIntoView: () => { landed = 'test-model'; } };
  const page = { addEventListener: (k, f) => { if (k === 'submit') submit = f; }, getElementById: (id) => (id === 'main' ? main : id === 'test-model' ? target : null), scrollingElement: null };
  const win = { location: { pathname: '/admin/model-library', search: '', hash: '' }, requestAnimationFrame: (f) => f() };
  initKeepPlace(page, storage, win);
  submit({ target: { method: 'post', action: '/admin/models/test', hasAttribute: () => false, dataset: { land: 'test-model' } }, submitter: { dataset: {} } });
  win.location.pathname = '/admin/testing';
  assert.equal(initKeepPlace(page, storage, win), true);
  assert.equal(landed, 'test-model');
  submit({ target: { method: 'post', action: '/admin/settings/view', hasAttribute: () => false, dataset: {} }, submitter: { dataset: {} } });
  main.scrollTop = 0;
  initKeepPlace(page, storage, win);
  assert.equal(main.scrollTop, 300);
});

test('landing on a place inside a closed tab opens that tab first', async () => {
  const { initKeepPlace } = await import('../../admin_ui/assets/admin.mjs');
  const store = new Map([['mm-admin-place', JSON.stringify({ path: '/admin/model-library', tops: [0], land: 'test-model' })]]);
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) };
  const order = [];
  const panel = { hidden: true, id: 'test-watch' };
  const target = { closest: () => panel, scrollIntoView: () => order.push('scroll') };
  const tab = { click: () => { order.push('tab'); panel.hidden = false; } };
  const page = { addEventListener: () => {}, getElementById: (id) => ({ 'test-model': target, 'tab-test-watch': tab, main: { scrollTop: 0 } })[id] ?? null };
  assert.equal(initKeepPlace(page, storage, { location: { pathname: '/admin/testing', search: '', hash: '' }, requestAnimationFrame: (f) => f() }), true);
  assert.deepEqual(order.slice(0, 2), ['tab', 'scroll']);
});

test('the sign-in page shows the picture chosen in Settings, with its alt text, and keeps the drawing otherwise', async () => {
  const { initSigninPicture } = await import('../../admin_ui/assets/admin.mjs');
  const made = [];
  const art = { removed: null, replaceChildren: (el) => made.push(el), removeAttribute(k) { this.removed = k; } };
  const page = { getElementById: (id) => (id === 'signinArt' ? art : null), createElement: () => ({}) };
  const reply = (view) => async () => ({ json: async () => view });
  assert.equal(await initSigninPicture(page, reply({ items: { signin: [{ item: 'image', image: '/api/public/view?image=7', alt: 'Our office' }] } })), true);
  assert.equal(made[0].src, '/api/public/view?image=7');
  assert.equal(made[0].alt, 'Our office');
  assert.equal(art.removed, 'aria-hidden');
  assert.equal(await initSigninPicture(page, reply({ items: { signin: [{ item: 'image', image: null }] } })), false);
  assert.equal(await initSigninPicture(page, reply({ items: { signin: [{ item: 'image', image: 'https://evil.example/x.png' }] } })), false);
});

test('the job bar steps through several jobs, counts the waiting ones and opens the exact run', async () => {
  const { jobBarText } = await import('../../admin_ui/assets/admin.mjs');
  const s = { running: true, queue: [{ id: 'q1' }], jobs: [
    { id: 'a1', title: 'Model training (new candidate)', phase: 'training', progress: 0.42, seconds: 5154 },
    { id: 'b2', title: 'Testing model b45a91a2', phase: 'testing', progress: null, seconds: 9 }] };
  const first = jobBarText(s, 0);
  assert.equal(first.count, '1 of 2'); assert.equal(first.detail, '42% · 85 min 54 s · 2 running: 1 training, 1 test · 1 waiting'); assert.equal(first.href, '/admin/models?job=a1#train-model');
  const second = jobBarText(s, 5);
  assert.equal(second.at, 1); assert.equal(second.detail, 'Starting… · 9 s · 2 running: 1 training, 1 test · 1 waiting'); assert.equal(second.href, '/admin/testing?test=b2#test-model');
  const one = jobBarText({ running: true, title: 'Data update', phase: 'data', progress: 0.5, seconds: 61 });
  assert.equal(one.count, ''); assert.equal(one.href, '/admin/data#job'); assert.equal(one.detail, '50% · 1 min 1 s');
});

test('the job mix names how many of each kind are running', async () => {
  const { jobMix } = await import('../../admin_ui/assets/admin.mjs');
  assert.equal(jobMix([{ phase: 'testing', title: 'Testing model a' }, { phase: 'testing', title: 'Testing model b' }]), '2 running: 2 tests');
  assert.equal(jobMix([{ phase: 'training', title: 'Model training' }, { phase: 'data', title: 'Data update' }, { phase: 'testing' }], [{}, {}]), '3 running: 1 training, 1 test, 1 data update · 2 waiting');
  assert.equal(jobMix([], [{}]), '1 waiting');
  assert.equal(jobMix([]), 'Nothing running');
});

test('the job bar says how long is left and when the job should finish', async () => {
  const { etaText, jobBarText } = await import('../../admin_ui/assets/admin.mjs');
  const now = new Date(2027, 0, 1, 9, 0, 0);
  assert.equal(etaText(90 * 60, now), 'about 1 h 30 min left, done around 10:30 AM');
  assert.equal(etaText(20 * 3600, now), 'about 20 h left, done around Sat 5:00 AM');
  assert.equal(etaText(null, now), '');
  const v = jobBarText({ running: true, jobs: [{ id: 'a', title: 'Model training', phase: 'training', progress: 0.5, seconds: 60, eta_seconds: 120 }] });
  assert.match(v.detail, /^50% · 1 min 0 s · about 2 min left, done around /);
});
