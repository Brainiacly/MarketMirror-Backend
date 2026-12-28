// /tests/js/dom.mjs
// A browser page for the admin script tests (jsdom), with the few browser parts jsdom leaves out: dialogs, popovers, scrolling and a canvas
// that records what is drawn.
import { JSDOM, VirtualConsole } from 'jsdom';

export function fakeContext() {
  const calls = [];
  const state = { calls };
  return new Proxy(state, {
    get(target, key) {
      if (key in target) return target[key];
      if (key === 'measureText') return (text) => ({ width: String(text).length * 7 });
      return (...args) => { calls.push([key, ...args]); };
    },
    set(target, key, value) { target[key] = value; return true; }
  });
}

export function page(body, { url = 'https://admin.test/admin/models', head = '', theme } = {}) {
  const quiet = new VirtualConsole();  // jsdom says "not implemented" for form navigation; the tests do not need it
  const dom = new JSDOM(`<!doctype html><html${theme ? ` data-theme="${theme}"` : ''}><head>${head}</head><body>${body}</body></html>`,
    { url, pretendToBeVisual: true, virtualConsole: quiet });
  const w = dom.window;
  w.HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute('open', ''); };
  w.HTMLDialogElement.prototype.close = function close() { this.removeAttribute('open'); };
  w.HTMLElement.prototype.showPopover = function showPopover() { this.dataset.shown = 'yes'; };
  w.Element.prototype.scrollIntoView = function scrollIntoView() { (w.scrolled ||= []).push(this.id || this.tagName); };
  w.HTMLCanvasElement.prototype.getContext = function getContext() { return (this.fake ||= fakeContext()); };
  w.HTMLFormElement.prototype.requestSubmit = function requestSubmit() { (w.submitted ||= []).push(this.id || this.action); };
  return { window: w, document: w.document };
}

export function memoryStorage(start = {}) {
  const data = { ...start };
  return { data, getItem: (k) => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v); }, removeItem: (k) => { delete data[k]; } };
}

export const brokenStorage = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); }, removeItem() { throw new Error('blocked'); } };

export function fire(window, target, type, init = {}) {
  const Kind = type === 'keydown' ? window.KeyboardEvent : type === 'click' ? window.MouseEvent : window.Event;
  const event = new Kind(type, { bubbles: true, cancelable: true, ...init });
  for (const [k, v] of Object.entries(init)) if (!(k in event)) Object.defineProperty(event, k, { value: v });
  target.dispatchEvent(event);
  return event;
}

export const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
