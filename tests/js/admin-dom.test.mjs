// /tests/js/admin-dom.test.mjs
// The admin page scripts in a real page: sidebar, confirm box, copy and clear, clone and start windows, starting values, job bar,
// arranging sections, tabs, the page intro, links to sections, keeping the place and the sign-in picture.
import assert from 'node:assert/strict';
import test from './select-test.mjs';
import { page, memoryStorage, brokenStorage, fire, tick } from './dom.mjs';
import * as admin from '../../admin_ui/assets/admin.mjs';

test('sidebar: collapses and remembers, opens on phones, and works without storage', () => {
  const { window, document } = page('<button id="sidebarToggle"><span class="icon"></span><span class="label"></span></button><button id="menuButton" aria-expanded="false"></button><nav id="sidebar"><div id="sidebarNav"><a href="/admin">Home</a></div></nav>');
  const store = memoryStorage({ 'mm-admin-sidebar': 'collapsed' });
  assert.equal(admin.initSidebar(document, store), true);
  assert.equal(document.body.classList.contains('collapsed'), true);
  assert.equal(document.querySelector('.label').textContent, 'Expand sidebar');
  fire(window, document.getElementById('sidebarToggle'), 'click');
  assert.equal(store.data['mm-admin-sidebar'], 'open');
  fire(window, document.getElementById('menuButton'), 'click');
  assert.equal(document.getElementById('sidebar').classList.contains('open'), true);
  assert.equal(admin.initSidebar(document, brokenStorage), true, 'storage that throws is ignored');
  assert.equal(admin.initSidebar(page('').document, store), false);
});

test('sidebar scroll: restored, saved on a link click and when leaving, never breaks on blocked storage', () => {
  const { window, document } = page('<nav id="sidebar"><div id="sidebarNav"><a href="/admin/data">Data</a><span>text</span></div></nav>');
  const store = memoryStorage({ 'mm-admin-sidebar-scroll': '[12, "x"]' });
  const leave = [];
  assert.equal(admin.initSidebarScroll(document, store, { addEventListener: (name, fn) => leave.push([name, fn]) }), true);
  assert.equal(document.getElementById('sidebar').scrollTop, 12);
  fire(window, document.querySelector('span'), 'click');
  assert.equal(store.data['mm-admin-sidebar-scroll'], '[12, "x"]', 'not a link: nothing saved');
  fire(window, document.querySelector('a'), 'click');
  assert.equal(store.data['mm-admin-sidebar-scroll'], '[12,0]');
  leave[0][1]();
  assert.equal(admin.initSidebarScroll(document, brokenStorage, {}), true);
  fire(window, document.querySelector('a'), 'click');
  assert.equal(admin.initSidebarScroll(page('').document, store), false);
});

test('confirm box: asks first, Continue sends the form, Cancel keeps everything', () => {
  const { window, document } = page(`<form id="del" data-confirm="Delete model abc?" data-confirm-title="Delete?" data-confirm-action="Delete" data-danger><button>Go</button></form>
    <form id="plain" data-confirm="Sure?"><input required name="x"></form><form id="free"></form>
    <dialog id="confirmDialog"><h2 id="confirmTitle"></h2><p id="confirmText"></p><button id="confirmOk"></button><button id="confirmCancel"></button></dialog>`);
  assert.equal(admin.initConfirm(document), true);
  const dialog = document.getElementById('confirmDialog');
  assert.equal(fire(window, document.getElementById('free'), 'submit').defaultPrevented, false, 'no confirm: sent at once');
  assert.equal(fire(window, document.getElementById('plain'), 'submit').defaultPrevented, false, 'an invalid form is left to the browser');
  assert.equal(fire(window, document.getElementById('del'), 'submit').defaultPrevented, true);
  assert.equal(dialog.hasAttribute('open'), true);
  assert.equal(document.getElementById('confirmTitle').textContent, 'Delete?');
  assert.equal(document.getElementById('confirmOk').className, 'btn btn-danger');
  fire(window, document.getElementById('confirmOk'), 'click');
  assert.deepEqual(window.submitted, ['del']);
  assert.equal(fire(window, document.getElementById('del'), 'submit').defaultPrevented, false, 'already confirmed');
  fire(window, document.getElementById('confirmOk'), 'click');
  assert.equal(window.submitted.length, 1, 'Continue with nothing waiting does nothing');
  const plain = document.getElementById('plain');
  plain.querySelector('input').value = 'ok';
  fire(window, plain, 'submit');
  assert.equal(document.getElementById('confirmTitle').textContent, 'Are you sure?');
  assert.equal(document.getElementById('confirmOk').textContent, 'Continue');
  fire(window, document.getElementById('confirmCancel'), 'click');
  assert.equal(dialog.hasAttribute('open'), false);
  plain.requestSubmit = undefined;
  plain.submit = () => window.submitted.push('submit()');
  fire(window, plain, 'submit');
  fire(window, document.getElementById('confirmOk'), 'click');
  assert.equal(window.submitted.at(-1), 'submit()', 'older browsers: submit()');
  assert.equal(admin.initConfirm(page('').document), false);
});

test('a safe second button on a delete form skips the delete question and keeps its own address', () => {
  const { window, document } = page(`<form id="del-untested" data-confirm="2 model(s) and their files are deleted." data-danger></form>
    <div data-pick-tools="untested"><button type="button" data-pick-all>Select all</button><button type="button" data-pick-none>Clear</button>
    <button id="test" form="del-untested" formaction="/admin/models/test-many" data-pick-needs data-no-confirm disabled>Test selected</button>
    <button id="del" form="del-untested" data-pick-needs disabled>Delete selected</button><span data-pick-count></span></div>
    <input type="checkbox" data-pick="untested" id="a">
    <dialog id="confirmDialog"><h2 id="confirmTitle"></h2><p id="confirmText"></p><button id="confirmOk"></button><button id="confirmCancel"></button></dialog>`);
  admin.initConfirm(document);
  admin.initPick(document);
  const test = document.getElementById('test'), del = document.getElementById('del');
  assert.deepEqual([test.disabled, del.disabled], [true, true], 'both wait for a tick');
  document.querySelector('[data-pick-all]').click();
  assert.deepEqual([test.disabled, del.disabled], [false, false], 'both follow the ticks');
  const form = document.getElementById('del-untested');
  assert.equal(fire(window, form, 'submit', { submitter: test }).defaultPrevented, false, 'Test selected goes straight through');
  assert.equal(document.getElementById('confirmDialog').hasAttribute('open'), false);
  assert.equal(fire(window, form, 'submit', { submitter: del }).defaultPrevented, true, 'Delete selected still asks first');
  assert.equal(document.getElementById('confirmDialog').hasAttribute('open'), true);
});

test('copy and clear: copy the output, say when it cannot, and clear the view only', async () => {
  const { window, document } = page('<pre id="out">log text</pre><button data-copy="out">Copy</button><button data-clear="out">Clear</button><button data-clear="nothing">Clear</button><p id="x">x</p>');
  const copied = [];
  admin.initCopy(document, { writeText: async (t) => { copied.push(t); } });
  admin.initClear(document);
  fire(window, document.querySelector('[data-copy]'), 'click');
  await tick();
  assert.deepEqual(copied, ['log text']);
  assert.equal(document.querySelector('[data-copy]').textContent, 'Copied');
  fire(window, document.getElementById('x'), 'click');
  const other = page('<pre id="out">t</pre><button data-copy="out">Copy</button>');
  admin.initCopy(other.document, { writeText: async () => { throw new Error('denied'); } });
  fire(other.window, other.document.querySelector('button'), 'click');
  await tick();
  assert.equal(other.document.querySelector('button').textContent, 'Select the text to copy');
  fire(window, document.querySelectorAll('[data-clear]')[0], 'click');
  assert.equal(document.getElementById('out').textContent, '');
  assert.ok(document.getElementById('out').dataset.cleared);
  fire(window, document.querySelectorAll('[data-clear]')[1], 'click');
});

test('clone windows open from the picker and on arrival; Train sends the settings form as it is', () => {
  const { window, document } = page(`
    <form method="post" action="/admin/models/settings"><input name="token" value="t"><input name="hidden" value="48"><input type="checkbox" name="bias" value="true">
      <input type="checkbox" name="automatic" value="true" checked><input type="radio" name="weight_mode" value="random"><input type="radio" name="weight_mode" value="set" checked><button name="then" value="save">Save</button><input value="no name"></form>
    <form class="start-train" id="go"><input type="hidden" name="from" value="current"></form>
    <form class="start-train" id="other"><input type="hidden" name="from" value="default"></form>
    <select data-open-choice><option value="">Clone…</option><option value="clone:a" data-popover="clone-a">A</option><option value="clone:b" data-popover="gone">B</option><option value="clone:c" data-popover="clone-c" data-href="/admin/models?clone=c#train-model">C</option></select>
    <div id="clone-a" popover></div><div id="now" data-open-now></div><div id="broken" data-open-now></div>`);
  document.getElementById('broken').showPopover = () => { throw new Error('already open'); };
  assert.equal(admin.initChoiceWindows(document), true);
  assert.equal(document.getElementById('now').dataset.shown, 'yes');
  const pick = document.querySelector('[data-open-choice]');
  pick.value = 'clone:a';
  fire(window, pick, 'change');
  assert.equal(document.getElementById('clone-a').dataset.shown, 'yes');
  assert.equal(pick.value, '', 'the picker goes back to Clone…');
  pick.value = 'clone:b';
  fire(window, pick, 'change');
  assert.equal(pick.value, 'clone:b', 'no window: the choice stays');
  const opened = [];
  document.addEventListener('click', (event) => { opened.push(event.target.getAttribute('href')); event.preventDefault(); });
  pick.value = 'clone:c';
  fire(window, pick, 'change');
  assert.deepEqual(opened, ['/admin/models?clone=c#train-model'], 'a window not on the page: the page that carries it opens');
  assert.equal(pick.value, '');
  const go = document.getElementById('go');
  fire(window, go, 'submit');
  fire(window, go, 'submit');
  const sent = [...go.querySelectorAll('[data-copied]')].map((i) => `${i.name}=${i.value}`);
  assert.deepEqual(sent, ['hidden=48', 'automatic=true', 'weight_mode=set', 'from_form=1'], 'copied once, without the token, buttons or unticked boxes');
  fire(window, document.getElementById('other'), 'submit');
  assert.equal(document.getElementById('other').querySelectorAll('[data-copied]').length, 0, 'Default settings send nothing extra');
  const lone = page('<form class="start-train"><input name="from" value="current"></form>');
  admin.initChoiceWindows(lone.document);
  fire(lone.window, lone.document.querySelector('form'), 'submit');
  assert.equal(lone.document.querySelectorAll('[data-copied]').length, 0, 'no settings form on the page');
});

test('starting values: random or set shows its own boxes; each one builds a box per value and sends only the changed ones', () => {
  const values = JSON.stringify({ 'lstm.weight_ih_l0': [[0.1, 0.2], [0.3, 0.4]], 'head.bias': [0.5, 0.6] });
  const { window, document } = page(`
    <form id="f"><div class="start-values">
      <input type="radio" name="weight_mode" value="random" data-switch="t-weight"><input type="radio" name="weight_mode" value="set" data-switch="t-weight" checked>
      <div data-mode="t-weight=random" id="rand"></div><div data-mode="t-weight=set" id="setp">
        <select name="weight_scope" data-scope="t-weight"><option value="all">All</option><option value="node">Node</option><option value="each">Each</option></select>
        <div data-when="t-weight=all" id="all"></div><div data-when="t-weight=each" id="each">
          <input type="hidden" name="weight_each" value="old"><input type="hidden" name="weight_changes"><div data-each-grid="weight"></div><script type="application/json" data-each-values="weight">${values}</script></div></div>
      <div data-mode="t-bias=random" id="brand"></div><div data-when="t-none=each" id="orphan"></div>
    </div></form><form id="plain"><input name="x"></form>`);
  assert.equal(admin.initStartValues(document), true);
  assert.equal(document.getElementById('rand').hidden, true);
  assert.equal(document.getElementById('setp').hidden, false);
  assert.equal(document.getElementById('brand').hidden, false, 'no switch yet: Random shows');
  assert.equal(document.getElementById('each').hidden, true);
  assert.equal(document.getElementById('orphan').hidden, true);
  const scope = document.querySelector('[data-scope]');
  fire(window, document.getElementById('f'), 'submit');
  assert.equal(document.querySelector('[name="weight_each"]').value, '', 'the full values are never sent');
  assert.equal(document.querySelector('[name="weight_changes"]').value, '', 'not opened: nothing changed, nothing sent');
  scope.value = 'each';
  fire(window, scope, 'change');
  const boxes = document.querySelectorAll('input[data-param]');
  assert.equal(boxes.length, 6);
  assert.equal(boxes[0].getAttribute('aria-label'), 'Inputs into the memory, layer 1 row 1 column 1');
  assert.equal(boxes[5].getAttribute('aria-label'), 'Outputs value 2');
  assert.equal(document.querySelector('.each-param summary').textContent, 'Inputs into the memory, layer 1 (4)');
  boxes[3].value = '0.9';
  fire(window, scope, 'change');
  assert.equal(document.querySelectorAll('input[data-param]').length, 6, 'built once');
  fire(window, document.getElementById('f'), 'submit');
  assert.deepEqual(JSON.parse(document.querySelector('[name="weight_changes"]').value), { 'lstm.weight_ih_l0': [[3, 0.9]] }, 'row 2 column 2 of a 2-wide table is position 3');
  boxes[5].value = '0.7'; boxes[0].value = '';
  fire(window, document.getElementById('f'), 'submit');
  assert.deepEqual(JSON.parse(document.querySelector('[name="weight_changes"]').value), { 'lstm.weight_ih_l0': [[3, 0.9]], 'head.bias': [[1, 0.7]] }, 'an emptied box keeps its value');
  boxes[3].value = '0.4'; boxes[5].value = '0.6';
  fire(window, document.getElementById('f'), 'submit');
  assert.equal(document.querySelector('[name="weight_changes"]').value, '', 'changed back: nothing sent');
  const open = page(`<form><input type="radio" data-switch="c-bias" value="set" checked><select data-scope="c-bias"><option value="each" selected>Each</option></select>
    <input type="hidden" name="bias_changes"><div data-each-grid="bias"></div><script data-each-values="bias">{broken</script></form>`);
  admin.initStartValues(open.document);
  assert.equal(open.document.querySelector('[data-each-grid]').dataset.built, undefined, 'not built while its window is closed');
  fire(open.window, open.document.querySelector('form'), 'toggle', { newState: 'closed' });
  assert.equal(open.document.querySelector('[data-each-grid]').dataset.built, undefined);
  fire(open.window, open.document.querySelector('form'), 'toggle', { newState: 'open' });
  assert.equal(open.document.querySelector('[data-each-grid]').dataset.built, '1', 'built when the window opens, even from unreadable values');
  fire(open.window, open.document.querySelector('form'), 'submit');
  assert.equal(open.document.querySelector('[name="bias_changes"]').value, '');
});

test('job bar: steps through jobs, says how many wait, and slows down when idle', async () => {
  const { window, document } = page(`<div id="jobBar" data-url="/admin/job" hidden><span id="jobBarTitle"></span><span id="jobBarDetail"></span><span id="jobBarFill"></span>
    <a id="jobBarLink"></a><span id="jobBarStep" hidden><button id="jobBarPrev"></button><span id="jobBarCount"></span><button id="jobBarNext"></button></span></div>`);
  const replies = [
    { running: true, jobs: [{ id: 'a', title: 'Model training', phase: 'training', progress: 0.5, seconds: 75 }, { id: 'b', title: 'Model tests', phase: 'testing', progress: null, seconds: 5 }], queue: [{}] },
    { running: true, title: 'Data update', phase: 'data', progress: 0.01, seconds: 3 },
    { running: false },
  ];
  let n = 0;
  const waits = [];
  const fetcher = async () => { if (n === 3) throw new Error('offline'); if (n === 4) { n++; return { ok: false }; } return { ok: true, json: async () => replies[n++] }; };
  let next = null;
  assert.equal(admin.watchJobBar(document, fetcher, (fn, ms) => { waits.push(ms); next = fn; }, 100), true);
  await tick();
  assert.equal(document.getElementById('jobBarTitle').textContent, 'Model training');
  assert.equal(document.getElementById('jobBarDetail').textContent, '50% · 1 min 15 s · 2 running: 1 training, 1 test · 1 waiting');
  assert.equal(document.getElementById('jobBarCount').textContent, '1 of 2');
  assert.equal(document.getElementById('jobBarStep').hidden, false);
  fire(window, document.getElementById('jobBarNext'), 'click');
  assert.equal(document.getElementById('jobBarTitle').textContent, 'Model tests');
  assert.equal(document.getElementById('jobBar').classList.contains('indeterminate'), true);
  assert.match(document.getElementById('jobBarLink').href, /\/admin\/testing\?test=b#test-model$/);
  fire(window, document.getElementById('jobBarPrev'), 'click');
  assert.equal(document.getElementById('jobBarTitle').textContent, 'Model training');
  await next(); await tick();
  assert.equal(document.getElementById('jobBarTitle').textContent, 'Data update');
  assert.match(document.getElementById('jobBarLink').href, /\/admin\/data#job$/);
  await next(); await tick();
  assert.equal(document.getElementById('jobBar').hidden, true);
  fire(window, document.getElementById('jobBarNext'), 'click');
  await next(); await tick();
  await next(); await tick();
  assert.deepEqual(waits, [100, 100, 400, 100, 100]);
  assert.equal(admin.watchJobBar(page('').document), false);
  const bare = page('<div id="jobBar" data-url="/j"><span id="jobBarTitle"></span><span id="jobBarDetail"></span><span id="jobBarFill"></span><a id="jobBarLink"></a></div>');
  admin.watchJobBar(bare.document, async () => ({ ok: true, json: async () => ({ running: true, jobs: [] }) }), () => {});
  await tick();
  assert.equal(bare.document.getElementById('jobBarTitle').textContent, 'Working');
});

test('arrange: move sections with buttons, keys and dragging; tabs keep their own order; reset and done', () => {
  const html = `<div class="top"><span class="top-title">Train</span></div><nav id="sidebar"></nav><main><div class="content">
    <div class="page-head"><h1>T</h1></div><section id="one"><h2>One</h2></section><section><h2>Two</h2></section><section class="three"></section><script></script><footer></footer></div></main>`;
  const { window, document } = page(html);
  const store = memoryStorage({ 'mm-admin-layout:/admin/models': JSON.stringify(['three', 'missing']) });
  const reloads = [];
  const location = globalThis.location;
  globalThis.location = { reload: () => reloads.push(1) };
  try {
    assert.equal(admin.initArrange(document, store, '/admin/models'), true);
    const order = () => [...document.querySelectorAll('.content > section')].map((s) => s.id || s.querySelector('h2')?.textContent || s.className.split(' ')[0]);
    assert.deepEqual(order(), ['one', 'Two', 'three'], 'a saved section goes after the others; one no longer on the page is skipped');
    assert.equal(document.querySelector('.content').lastElementChild.tagName, 'SCRIPT', 'scripts stay last');
    const tools = document.querySelector('.head-tools');
    assert.ok(tools.classList.contains('in-top'), 'beside the page title');
    const [edit, reset] = tools.querySelectorAll('button');
    fire(window, edit, 'click');
    assert.equal(document.body.classList.contains('editing-layout'), true);
    assert.equal(reset.hidden, false);
    fire(window, edit, 'click');
    assert.equal(edit.querySelector('.head-label').textContent, 'Arrange');
    const ups = document.querySelectorAll('.move-btn');
    fire(window, ups[0], 'click');
    fire(window, ups[3], 'click');
    assert.deepEqual(order(), ['one', 'three', 'Two'], 'the first cannot move up; Two moved down');
    fire(window, ups[1], 'click');
    const handle = document.querySelector('#one .drag-handle');
    fire(window, handle, 'keydown', { key: 'ArrowUp' });
    fire(window, handle, 'keydown', { key: 'ArrowDown' });
    fire(window, handle, 'keydown', { key: 'x' });
    fire(window, handle, 'pointerdown');
    assert.equal(document.getElementById('one').draggable, true);
    const area = document.querySelector('.content');
    const one = document.getElementById('one');
    fire(window, area, 'dragover', { clientY: 0 });
    fire(window, one, 'dragstart', { dataTransfer: { setData() {} } });
    for (const s of document.querySelectorAll('.content > section')) s.getBoundingClientRect = () => ({ top: 100, height: 50 });
    fire(window, area, 'dragover', { clientY: 0 });
    fire(window, area, 'dragover', { clientY: 999 });
    fire(window, one, 'dragend');
    assert.equal(one.draggable, false);
    assert.ok(store.data['mm-admin-layout:/admin/models']);
    fire(window, reset, 'click');
    assert.equal(store.data['mm-admin-layout:/admin/models'], undefined);
    assert.deepEqual(reloads, [1]);
  } finally {
    globalThis.location = location;
  }
  // Tabs: each panel is arranged on its own; tools go into the workflow bar.
  const tabs = page(`<nav id="sidebar"></nav><main><div class="content"><div class="workflow-tabs"></div><div class="tabs"></div>
    <div role="tabpanel" id="p1"><section><h3>A</h3></section><section><h3>B</h3></section></div><div role="tabpanel" id="p2"><section>Only</section></div></div></main>`);
  admin.initArrange(tabs.document, brokenStorage, '/admin/settings');
  fire(tabs.window, tabs.document.querySelectorAll('#p1 .move-btn')[1], 'click');
  assert.equal(tabs.document.querySelector('#p1 section h3').textContent, 'B', 'moved even when the order cannot be saved');
  assert.ok(tabs.document.querySelector('.workflow-tabs .head-tools'));
  assert.equal(tabs.document.querySelectorAll('#p2 .drag-handle').length, 0, 'one section: nothing to move');
  fire(tabs.window, tabs.document.querySelectorAll('.head-tools button')[1], 'click');
  const plain = page('<nav id="sidebar"></nav><main><div class="content"><div class="page-head"></div><section>a</section></div></main>');
  admin.initArrange(plain.document, null, '/x');
  assert.ok(plain.document.querySelector('.page-head .head-tools'));
  const nowhere = page('<nav id="sidebar"></nav><main><div class="content"><section>a</section></div></main>');
  admin.initArrange(nowhere.document, null, '/x');
  assert.equal(admin.initArrange(page('<main><div class="content"></div></main>').document, null), false);
});

test('tabs: open the linked panel, else the last one used; keys move between tabs', () => {
  const html = `<div data-tabs id="t"><button role="tab" id="tab-a" aria-controls="a">A</button><button role="tab" id="tab-b" aria-controls="b">B</button><button role="tab" id="tab-c" aria-controls="c">C</button></div>
    <div id="a" role="tabpanel"></div><div id="b" role="tabpanel"><h2 id="deep">Deep</h2></div><div id="c" role="tabpanel"></div>`;
  const { window, document } = page(html, { url: 'https://admin.test/admin/settings#deep' });
  const saved = globalThis.location, events = [];
  globalThis.location = window.location;
  globalThis.addEventListener = (name, fn) => events.push(fn);
  globalThis.history = window.history;
  try {
    const store = memoryStorage();
    admin.initTabs(document, store, '/admin/settings');
    assert.equal(document.getElementById('b').hidden, false);
    assert.deepEqual(window.scrolled, ['deep']);
    fire(window, document.getElementById('tab-a'), 'click');
    assert.equal(document.getElementById('a').hidden, false);
    assert.equal(store.data['mm-admin-tab:/admin/settings:t'], 'tab-a');
    fire(window, document.getElementById('tab-a'), 'keydown', { key: 'ArrowLeft' });
    assert.equal(document.getElementById('c').hidden, false);
    fire(window, document.getElementById('tab-c'), 'keydown', { key: 'Home' });
    fire(window, document.getElementById('tab-a'), 'keydown', { key: 'End' });
    fire(window, document.getElementById('tab-c'), 'keydown', { key: 'ArrowRight' });
    fire(window, document.getElementById('tab-a'), 'keydown', { key: 'Enter' });
    assert.equal(document.getElementById('a').hidden, false);
    window.location.hash = '#b';
    events[0]();
    assert.equal(document.getElementById('b').hidden, false);
    window.location.hash = '';
    const again = page(html, { url: 'https://admin.test/admin/settings' });
    globalThis.location = again.window.location;
    admin.initTabs(again.document, memoryStorage({ 'mm-admin-tab:/p:t': 'tab-c' }), '/p');
    assert.equal(again.document.getElementById('c').hidden, false);
    admin.initTabs(page(html).document, brokenStorage, '/p');
    delete globalThis.history;
    fire(again.window, again.document.getElementById('tab-b'), 'click');
  } finally {
    globalThis.location = saved;
    delete globalThis.addEventListener;
    delete globalThis.history;
  }
});

test('page intro: closes and opens again, remembered per page', () => {
  const { window, document } = page('<main><div class="content"><div class="page-head"><h1>Data</h1><p>What this page is for.</p></div></div></main>');
  const store = memoryStorage({ 'mm-admin-intro:/admin/data': 'hidden' });
  assert.equal(admin.initIntro(document, store, '/admin/data'), true);
  const intro = document.querySelector('.page-intro');
  assert.equal(intro.hidden, true);
  const open = document.querySelector('.intro-open');
  fire(window, open, 'click');
  assert.equal(intro.hidden, false);
  assert.equal(store.data['mm-admin-intro:/admin/data'], undefined);
  fire(window, document.querySelector('.intro-close'), 'click');
  assert.equal(intro.hidden, true);
  assert.equal(admin.initIntro(page('<main><div class="content"><div class="page-head"><p id="kept">x</p></div></div></main>').document, brokenStorage, '/x'), true);
  assert.equal(admin.initIntro(page('').document, store), false);
});

test('links to a section scroll to it on this page and flash it', () => {
  const { window, document } = page('<a id="here" href="/admin/models#train-model">Here</a><a id="away" href="/admin/data#job">Away</a><a id="gone" href="/admin/models#nothing">Gone</a><a id="top" href="/admin/models#">Top</a><a id="other" href="/admin/models?clone=abc#train-model">Clone</a><section id="train-model"></section>', { url: 'https://admin.test/admin/models#train-model' });
  const frames = [];
  globalThis.requestAnimationFrame = (fn) => frames.push(fn);
  globalThis.history = window.history;
  try {
    assert.equal(admin.initAnchors(document, window.location), true);
    frames[0]();
    assert.ok(document.getElementById('train-model').classList.contains('flash'));
    assert.equal(fire(window, document.getElementById('here'), 'click').defaultPrevented, true);
    assert.equal(fire(window, document.getElementById('away'), 'click').defaultPrevented, false);
    assert.equal(fire(window, document.getElementById('gone'), 'click').defaultPrevented, false);
    assert.equal(fire(window, document.getElementById('top'), 'click').defaultPrevented, false);
    assert.equal(fire(window, document.getElementById('other'), 'click').defaultPrevented, false, 'another ?query is another page: it loads');
    // Shown inside the Pages admin page, the address cannot change; the section is still shown.
    globalThis.history = { replaceState: () => { throw new Error('SecurityError'); } };
    assert.equal(fire(window, document.getElementById('here'), 'click').defaultPrevented, true);
    const none = page('<a href="/x#y">y</a>');
    admin.initAnchors(none.document, null);
    fire(none.window, none.document.querySelector('a'), 'click');
  } finally {
    delete globalThis.requestAnimationFrame;
    delete globalThis.history;
  }
});

test('job output: updates while running and reloads when done; a failed reply waits for the next one', async () => {
  const { document } = page('<section id="job" data-running="true" data-job-url="/admin/job"><p id="job-label"></p><pre id="job-log"></pre></section>');
  const replies = [{ ok: false }, { ok: true, json: async () => ({ running: true, label: 'Working', log: 'line' }) }, { ok: true, json: async () => ({ running: false, label: 'Done', log: 'end' }) }];
  let next = null;
  const reloads = [];
  admin.watchJob(document, async () => { if (!replies.length) throw new Error('offline'); return replies.shift(); }, (fn) => { next = fn; }, 5, 'job', () => reloads.push(1));
  await next();
  await next();
  assert.equal(document.getElementById('job-label').textContent, 'Working');
  await next();
  assert.equal(document.getElementById('job').dataset.running, 'false');
  assert.deepEqual(reloads, [1]);
  const quiet = page('<section id="job" data-running="true" data-job-url="/j"></section>');
  let again = null;
  admin.watchJob(quiet.document, async () => { throw new Error('offline'); }, (fn) => { again = fn; });
  await again();
  admin.watchJob(quiet.document, async () => ({ ok: true, json: async () => ({ running: false }) }), (fn) => { again = fn; }, 5, 'job');
  globalThis.location = undefined;
  await again();
  delete globalThis.location;
});

test('keep place: saved on a post, restored on the same page; a named part of the page opens its tab first', () => {
  const html = `<div id="main"></div><form id="post" method="post" action="/admin/x"></form><form id="get" method="get"></form><form id="dl" method="post" download></form>
    <form id="out" method="post" action="/admin/logout"></form><form id="landing" method="post" data-land="deep"><button id="b" data-land="deep">Go</button></form>
    <button role="tab" id="tab-p2"></button><div role="tabpanel" id="p2" hidden><section id="deep"></section></div>`;
  const { window, document } = page(html, { url: 'https://admin.test/admin/models?x=1' });
  const store = memoryStorage();
  const win = { location: window.location, requestAnimationFrame: (f) => f() };
  assert.equal(admin.initKeepPlace(document, store, win), false);
  document.getElementById('main').scrollTop = 40;
  for (const id of ['get', 'dl', 'out']) fire(window, document.getElementById(id), 'submit');
  assert.equal(store.data['mm-admin-place'], undefined);
  fire(window, document.getElementById('post'), 'submit');
  assert.deepEqual(JSON.parse(store.data['mm-admin-place']), { path: '/admin/models?x=1', tops: [40], land: '' });
  const back = page(html, { url: 'https://admin.test/admin/models?x=1' });
  assert.equal(admin.initKeepPlace(back.document, store, { location: back.window.location, requestAnimationFrame: (f) => f() }), true);
  assert.equal(back.document.getElementById('main').scrollTop, 40);
  fire(window, document.getElementById('landing'), 'submit', { submitter: document.getElementById('b') });
  const land = page(html);
  let opened = 0;
  land.document.getElementById('tab-p2').addEventListener('click', () => { opened += 1; });
  assert.equal(admin.initKeepPlace(land.document, store, { location: land.window.location }), true);
  assert.equal(opened, 1);
  fire(window, document.getElementById('post'), 'submit');
  const elsewhere = page(html, { url: 'https://admin.test/admin/data' });
  assert.equal(admin.initKeepPlace(elsewhere.document, store, { location: elsewhere.window.location }), false);
  fire(window, document.getElementById('post'), 'submit');
  const hashed = page(html, { url: 'https://admin.test/admin/models?x=1#job' });
  assert.equal(admin.initKeepPlace(hashed.document, store, { location: hashed.window.location }), false);
  admin.initKeepPlace(document, brokenStorage, win);
  fire(window, document.getElementById('post'), 'submit');
  fire(window, document.getElementById('landing'), 'submit');
  const shown = page('<section id="deep"></section>');
  assert.equal(admin.initKeepPlace(shown.document, store, {}), true);
});

test('sign-in picture: replaces the drawing only with a listed picture', async () => {
  const make = () => page('<div id="signinArt" aria-hidden="true"><svg></svg></div>');
  const reply = (view) => async () => ({ json: async () => view });
  let p = make();
  assert.equal(await admin.initSigninPicture(p.document, reply({ items: { signin: [{ item: 'image', image: '/api/public/view?image=4', alt: 'Harbor' }] } })), true);
  assert.equal(p.document.querySelector('img').alt, 'Harbor');
  assert.equal(p.document.getElementById('signinArt').hasAttribute('aria-hidden'), false);
  p = make();
  assert.equal(await admin.initSigninPicture(p.document, reply({ items: { signin: [{ item: 'image', image: 'https://evil.example/x.png' }] } })), false);
  assert.equal(await admin.initSigninPicture(p.document, reply({})), false);
  assert.equal(await admin.initSigninPicture(p.document, reply({ items: { signin: [{ item: 'image', image: '/api/public/view?image=5' }] } })), true);
  assert.equal(p.document.querySelector('img').alt, '');
  assert.equal(await admin.initSigninPicture(p.document, async () => { throw new Error('offline'); }), false);
  assert.equal(await admin.initSigninPicture(page('').document, reply({})), false);
  assert.equal(await admin.initSigninPicture(p.document, null), false);
});

test('the Models link remembers the last model page; blocked storage is ignored', () => {
  const { document } = page('<nav id="sidebarNav"><a href="/admin/models">Models</a></nav>');
  const store = memoryStorage();
  admin.initModelNavigation(document, store, '/admin/testing');
  assert.equal(document.querySelector('a').getAttribute('href'), '/admin/testing');
  admin.initModelNavigation(document, store, '/admin/data');
  assert.equal(document.querySelector('a').getAttribute('href'), '/admin/testing');
  admin.initModelNavigation(page('').document, store, '/admin/data');
  admin.initModelNavigation(document, brokenStorage, '/admin/models');
});

test('the rarer ways through: no storage, no paths given, no values sent, links without a job id', async () => {
  // Sidebar scroll and arranging without any storage.
  const side = page('<nav id="sidebar"><a href="/x">x</a></nav>');
  admin.initSidebarScroll(side.document, undefined, {});
  fire(side.window, side.document.querySelector('a'), 'click');
  // Each-value grids with no values sent, no hidden field, and an unopened grid with nothing to send back.
  const grids = page(`<form><input type="radio" data-switch="t-weight" value="set" checked><select data-scope="t-weight"><option value="each" selected>Each</option></select>
    <div><div data-each-grid="weight"></div></div><div><input name="bias_each" value="old"><div data-each-grid="bias" data-built=""></div></div></form>`);
  admin.initStartValues(grids.document);
  fire(grids.window, grids.document.querySelector('form'), 'toggle', { newState: 'open' });
  assert.equal(grids.document.querySelector('[data-each-grid="weight"]').dataset.built, '1');
  assert.equal(grids.document.querySelectorAll('input[data-param]').length, 0);
  grids.document.querySelector('[data-each-grid="bias"]').dataset.built = '';
  fire(grids.window, grids.document.querySelector('form'), 'submit');
  assert.equal(grids.document.querySelector('[name="bias_each"]').value, '', 'no values to send back');
  // Watch links for jobs with no id yet.
  assert.equal(admin.jobBarText({ running: true, title: 'Model tests', phase: 'testing' }).href, '/admin/testing#test-model');
  assert.equal(admin.jobBarText({ running: true, title: 'Model training', phase: 'training' }).href, '/admin/models#train-model');
  // Paths taken from the page address when none is given.
  const saved = globalThis.location;
  globalThis.location = { pathname: '/admin/data', hash: '', reload() {} };
  try {
    const p = page(`<nav id="sidebar"></nav><nav id="sidebarNav"><a href="/admin/models">M</a></nav><main><div class="content"><div class="page-head"><p>Intro</p></div>
      <section id="a">a</section><section id="b">b</section></div></main><div data-tabs id="t"><button role="tab" id="tab-x" aria-controls="x"></button></div><div id="x"></div>`);
    admin.initArrange(p.document, null);
    admin.initIntro(p.document, null);
    assert.equal(p.document.querySelectorAll('.head-tools').length, 1, 'the page tools are made once and shared');
    admin.initTabs(p.document, null);
    admin.initModelNavigation(p.document, null);
    const downs = p.document.querySelectorAll('.move-btn');
    fire(p.window, downs[3], 'click');
    fire(p.window, downs[0], 'click');
    fire(p.window, downs[1], 'click');
    assert.equal(p.document.querySelector('.content > section').id, 'b');
    fire(p.window, downs[0], 'click');
    assert.equal(p.document.querySelector('.content > section').id, 'a', 'Move up puts it back before b');
  } finally {
    globalThis.location = saved;
  }
  // Keep place: a page with no animation frames, and a window with no address.
  const html = '<div id="main"></div><form method="post" action="/admin/x"></form>';
  const first = page(html, { url: 'https://admin.test/admin/x' });
  const store = memoryStorage();
  admin.initKeepPlace(first.document, store, {});
  fire(first.window, first.document.querySelector('form'), 'submit');
  assert.equal(JSON.parse(store.data['mm-admin-place']).path, '');
  assert.equal(admin.initKeepPlace(page(html).document, store, {}), true);
  // The job output's own reload when nothing is passed in.
  const job = page('<section id="job" data-running="true" data-job-url="/j"></section>');
  let next = null;
  const reloaded = [];
  globalThis.location = { reload: () => reloaded.push(1) };
  try {
    admin.watchJob(job.document, async () => ({ ok: true, json: async () => ({ running: false }) }), (fn) => { next = fn; });
    await next();
  } finally {
    globalThis.location = saved;
  }
  assert.deepEqual(reloaded, [1]);
});

test('the page start runs the job output only where there are no workflow tabs', () => {
  const { document } = page('<div class="workflow-tabs"></div><section id="job" data-running="true" data-job-url="/j"></section><section id="tests-run" data-running="false"></section>');
  const waits = [];
  const original = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms) => waits.push(ms);
  try {
    admin.start(document, {});
  } finally {
    globalThis.setTimeout = original;
  }
  assert.deepEqual(waits, [], 'the Models pages show progress in their own charts');
});

test('value groups are named in plain words', () => {
  assert.equal(admin.partName('lstm.weight_hh_l1'), 'Memory to memory, layer 2');
  assert.equal(admin.partName('lstm.bias_ih_l0'), 'Inputs into the memory, layer 1');
  assert.equal(admin.partName('projection.0.weight'), 'Dense layer');
  assert.equal(admin.partName('something.else'), 'something.else');
});

test('inside the Pages admin page, the scripts read the admin screen it names, not the Pages address', () => {
  const shown = { pathname: '/admin/models', search: '?job=2', hash: '' };
  assert.equal(admin.here({ mmAdminPage: shown, location: { pathname: '/MarketMirror/admin.html' } }), shown);
  const own = { pathname: '/admin/data' };
  assert.equal(admin.here({ location: own }), own);
});

test('pick tools: Select all ticks every enabled box, Clear unticks them, and the delete button and count follow', async () => {
  const { window, document } = page(`<form id="del-x" data-confirm-template="{n} model(s) are deleted." data-confirm="x"></form>
    <div class="pick-tools" data-pick-tools="x"><button type="button" data-pick-all>Select all</button><button type="button" data-pick-none>Clear</button>
    <button form="del-x" data-pick-needs disabled>Delete selected</button><span data-pick-count></span></div>
    <input type="checkbox" data-pick="x" id="a"><input type="checkbox" data-pick="x" id="b"><input type="checkbox" data-pick="x" id="c" disabled><input type="checkbox" data-pick="y" id="d">`);
  assert.equal(admin.initPick(document), 1);
  const count = document.querySelector('[data-pick-count]'), del = document.querySelector('[data-pick-needs]');
  assert.equal(count.textContent, 'None selected');
  assert.equal(del.disabled, true);
  document.querySelector('[data-pick-all]').click();
  assert.deepEqual(['a', 'b', 'c', 'd'].map(id => document.getElementById(id).checked), [true, true, false, false], 'disabled and other groups stay as they were');
  assert.equal(count.textContent, '2 selected');
  assert.equal(del.disabled, false);
  assert.equal(document.getElementById('del-x').dataset.confirm, '2 model(s) are deleted.');
  document.querySelector('[data-pick-none]').click();
  assert.equal(count.textContent, 'None selected');
  assert.equal(del.disabled, true);
  const b = document.getElementById('b'); b.checked = true; b.dispatchEvent(new window.Event('change'));
  assert.equal(count.textContent, '1 selected');
  const empty = page(`<div class="pick-tools" data-pick-tools="z"><button type="button" data-pick-all>Select all</button><button type="button" data-pick-none>Clear</button></div>
    <input type="checkbox" data-pick="z" disabled>`).document;
  admin.initPick(empty);
  assert.equal(empty.querySelector('[data-pick-all]').disabled, true, 'nothing can be ticked, so Select all is off');
  assert.equal(empty.querySelector('[data-pick-none]').disabled, true);
});

test('the page shows once it is set up, then lands on the part its address names', () => {
  const { document } = page('<main><div class="content"><div style="height:2000px"></div><section id="part">x</section></div></main>');
  let landed = 0;
  document.getElementById('part').scrollIntoView = () => { landed += 1; };
  const win = { mmAdminPage: { pathname: '/admin/models', search: '', hash: '#part' }, requestAnimationFrame: (f) => f() };
  assert.equal(admin.showWhenReady(document, win), true);
  assert.ok(document.documentElement.classList.contains('mm-ready'));
  assert.equal(landed, 1);
});
