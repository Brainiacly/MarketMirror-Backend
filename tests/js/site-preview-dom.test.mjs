// /tests/js/site-preview-dom.test.mjs
// Settings > Site look in a real page: the frame follows the look, the page links and the page picked; Phone and Computer resize it;
// the sidebar choice is off for the older looks.
import assert from 'node:assert/strict';
import test from './select-test.mjs';
import { page, fire } from './dom.mjs';

const markup = (form = true) => `${form ? `<form action="/admin/settings/view"><select id="siteLook"><option value="modern" selected>Newer</option><option value="classic">Report</option></select>
  <input type="radio" name="nav" value="top"><input type="radio" name="nav" value="sidebar" checked></form>` : ''}
  <div id="sitePreview" data-site="https://brainiacly.github.io/MarketMirror"><select data-pv="page"><option value="index.html">Home</option><option value="compare.html">Compare</option></select>
  <button type="button" data-pv-size="desktop" aria-pressed="true">Computer</button><button type="button" data-pv-size="phone" aria-pressed="false">Phone</button>
  <a data-pv-open></a><div class="pv-frame-wrap"><iframe class="pv-frame"></iframe></div></div><a href="#tab-site" id="tabLink">Site look</a>`;

const loaded = page(markup());
const resized = [];
globalThis.document = loaded.document;
globalThis.addEventListener = (name, fn) => resized.push(fn);
const { initSitePreview } = await import('../../admin_ui/assets/site_preview.mjs');
delete globalThis.document;
delete globalThis.addEventListener;

const preview = (url) => JSON.parse(new URL(url).searchParams.get('preview'));

test('the preview starts with the page that loads it and follows every choice', async () => {
  const { window, document } = loaded;
  const frame = document.querySelector('.pv-frame'), wrap = document.querySelector('.pv-frame-wrap');
  assert.deepEqual(preview(frame.dataset.url), { view: 'modern', layout: { beta: true } });
  assert.equal(document.querySelector('[data-pv-open]').href, frame.dataset.url);
  assert.equal(frame.style.width, '1280px');
  const page_ = document.querySelector('[data-pv="page"]');
  page_.value = 'compare.html';
  fire(window, page_, 'change');
  assert.match(frame.dataset.url, /\/MarketMirror\/compare\.html\?preview=/);
  const look = document.getElementById('siteLook');
  look.value = 'classic';
  fire(window, look, 'change');
  assert.equal(document.querySelector('input[value="sidebar"]').disabled, true);
  assert.equal(document.querySelector('input[value="top"]').checked, true);
  assert.deepEqual(preview(frame.dataset.url), { view: 'classic', layout: { beta: false } });
  const before = frame.dataset.url;
  fire(window, look, 'change');
  assert.equal(frame.dataset.url, before, 'the same address is not loaded again');
  fire(window, document.querySelectorAll('[data-pv-size]')[1], 'click');
  assert.equal(frame.style.width, '390px');
  assert.equal(wrap.style.height, '700px');
  assert.equal(document.querySelectorAll('[data-pv-size]')[1].getAttribute('aria-pressed'), 'true');
  fire(window, document.getElementById('sitePreview'), 'click');
  fire(window, document.querySelectorAll('[data-pv-size]')[0], 'click');
  Object.defineProperty(wrap, 'clientWidth', { value: 640 });
  resized[0]();
  assert.equal(frame.style.transform, 'scale(0.5)');
  assert.equal(wrap.style.height, '410px');
  fire(window, document.getElementById('tabLink'), 'click');
  fire(window, document.body, 'click');
  await new Promise((resolve) => setTimeout(resolve, 5));
});

test('a page without the preview, a preview without a form, and one without a frame', () => {
  assert.equal(initSitePreview(page('').document), false);
  const bare = page(markup(false).replace('<div class="pv-frame-wrap"><iframe class="pv-frame"></iframe></div>', ''));
  assert.equal(initSitePreview(bare.document), true);
  assert.deepEqual(preview(bare.document.querySelector('[data-pv-open]').href), { view: 'modern', layout: { beta: false } });
  const nearby = page(`<form id="near"><input type="radio" name="nav" value="top" checked></form>${markup(false).replace('data-site="https://brainiacly.github.io/MarketMirror"', 'data-site="https://example.org/"')}`);
  nearby.document.body.insertBefore(nearby.document.getElementById('near'), nearby.document.getElementById('sitePreview'));
  assert.equal(initSitePreview(nearby.document), true);
  assert.match(nearby.document.querySelector('.pv-frame').dataset.url, /^https:\/\/example\.org\/index\.html/);
});
