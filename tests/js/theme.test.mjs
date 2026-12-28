// /tests/js/theme.test.mjs
// The Day / Night / Eye comfort switch: saved choice first, then the device setting; links to the other site carry the theme;
// blocked storage and older browsers still get a working switch.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import test from './select-test.mjs';
import { page, fire, memoryStorage, brokenStorage } from './dom.mjs';

const require = createRequire(import.meta.url);
const file = require.resolve('../../admin_ui/assets/theme.js');

function load(body, { url = 'https://admin.test/admin', storage = memoryStorage(), dark = false, media = true, events = true, address = true } = {}) {
  const { window, document } = page(body, { url });
  const listeners = [];
  const globals = {
    document, localStorage: storage, location: address ? window.location : undefined, CustomEvent: events ? window.CustomEvent : undefined,
    matchMedia: media ? () => ({ matches: dark, addEventListener: (name, fn) => listeners.push(fn) }) : undefined,
  };
  const old = {};
  for (const [k, v] of Object.entries(globals)) { old[k] = Object.getOwnPropertyDescriptor(globalThis, k); Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true }); }
  if (!address) delete globalThis.location;
  if (!media) delete globalThis.matchMedia;
  delete require.cache[file];
  try { require(file); } finally {
    for (const [k, d] of Object.entries(old)) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; }
  }
  return { window, document, storage, listeners, run: (fn) => {
    for (const [k, v] of Object.entries(globals)) Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
    try { fn(); } finally { for (const [k, d] of Object.entries(old)) { if (d) Object.defineProperty(globalThis, k, d); else delete globalThis[k]; } }
  } };
}

const BODY = '<button data-theme-toggle></button><a id="site" data-keep-theme href="https://brainiacly.github.io/MarketMirror/">Site</a><a id="odd" data-keep-theme href="http://[bad">Odd</a><a id="plain" href="/x">x</a>';

test('the device setting applies when nothing is saved, and the switch moves Day, Night, Eye comfort', () => {
  const t = load(BODY, { dark: true });
  const root = t.document.documentElement, button = t.document.querySelector('[data-theme-toggle]');
  assert.equal(root.dataset.theme, 'dark');
  assert.equal(button.getAttribute('aria-label'), 'Switch to eye comfort mode');
  const seen = [];
  t.document.addEventListener('themechange', (e) => seen.push(e.detail));
  t.run(() => fire(t.window, button, 'click'));
  assert.equal(root.dataset.theme, 'comfort');
  assert.equal(t.storage.data['mm-theme'], 'comfort');
  t.run(() => fire(t.window, button, 'click'));
  assert.equal(root.dataset.theme, 'light');
  assert.deepEqual(seen, ['comfort', 'light']);
  t.run(() => fire(t.window, t.document.getElementById('site'), 'click'));
  assert.equal(new URL(t.document.getElementById('site').href).searchParams.get('theme'), 'light');
  t.run(() => fire(t.window, t.document.getElementById('odd'), 'click'));
  t.run(() => fire(t.window, t.document.getElementById('plain'), 'click'));
  delete t.storage.data['mm-theme'];
  t.run(() => t.listeners[0]());
  assert.equal(root.dataset.theme, 'dark', 'the device changed and nothing is saved');
  t.storage.data['mm-theme'] = 'light';
  t.run(() => t.listeners[0]());
  assert.equal(root.dataset.theme, 'dark', 'a saved choice is kept');
  root.dataset.theme = 'unknown';
  t.run(() => fire(t.window, t.document, 'DOMContentLoaded'));
  assert.equal(button.getAttribute('aria-label'), 'Switch to night mode');
  t.run(() => fire(t.window, button, 'click'));
  assert.equal(root.dataset.theme, 'dark');
});

test('a theme in the address is saved; a saved choice wins over the device', () => {
  const asked = load(BODY, { url: 'https://admin.test/admin?theme=comfort' });
  assert.equal(asked.document.documentElement.dataset.theme, 'comfort');
  assert.equal(asked.storage.data['mm-theme'], 'comfort');
  const saved = load(BODY, { url: 'https://admin.test/admin?theme=purple', storage: memoryStorage({ 'mm-theme': 'light' }), dark: true });
  assert.equal(saved.document.documentElement.dataset.theme, 'light');
});

test('blocked storage, no device setting, no events and no address still give a theme', () => {
  const t = load(BODY, { storage: brokenStorage, media: false, events: false, address: false });
  assert.equal(t.document.documentElement.dataset.theme, 'light');
  t.run(() => fire(t.window, t.document.querySelector('[data-theme-toggle]'), 'click'));
  assert.equal(t.document.documentElement.dataset.theme, 'dark');
  const throwing = load(BODY, { storage: memoryStorage() });
  void throwing;
  const odd = load(BODY);
  odd.run(() => {
    const target = odd.document.createElement('span');
    target.closest = undefined;
    odd.document.body.append(target);
    fire(odd.window, target, 'click');
  });
});
