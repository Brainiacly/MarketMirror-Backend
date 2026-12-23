// /tests/js/sweep.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { planSize, estimateText, warningText, watch, follow } from "../../admin_ui/assets/sweep.mjs";

test("the plan size follows the chosen settings", () => {
  assert.deepEqual(planSize([4, 3]), { singles: 7, combos: 12, total: 19 });
  assert.deepEqual(planSize([]), { singles: 0, combos: 0, total: 0 });
});

test("the estimate follows the epochs and the measured speed", () => {
  assert.match(estimateText(19, 100, null), /19 trials of 100 epochs each\. The time is estimated/);
  assert.match(estimateText(19, 100, 1), /about 32 minutes/);
  assert.match(estimateText(19, 1000, 1), /about 5\.3 hours/);
  assert.match(estimateText(0, 100, 1), /Choose at least one/);
  assert.match(warningText("X."), /^This can take weeks or longer\. X\. Choosing fewer settings/);
});

function fakePage(epochs = "100") {
  const listeners = {};
  const boxes = [{ checked: true, dataset: { values: "4" } }, { checked: true, dataset: { values: "3" } }];
  const field = { value: epochs };
  const button = { disabled: false };
  const form = {
    dataset: { perEpoch: "1", confirm: "" },
    querySelectorAll: () => boxes,
    querySelector: (q) => (q === "button" ? button : field),
    addEventListener: (name, fn) => { listeners[name] = fn; },
  };
  const out = { textContent: "" };
  const doc = { getElementById: (id) => ({ sweepStart: form, sweepEstimate: out }[id]) };
  return { doc, form, out, boxes, field, button, listeners };
}

test("unticking a box or changing the epochs updates the estimate and the warning", () => {
  const page = fakePage();
  watch(page.doc);
  assert.match(page.out.textContent, /19 trials of 100 epochs/);
  page.boxes[1].checked = false;
  page.listeners.change();
  assert.match(page.out.textContent, /^8 trials of 100 epochs/);
  page.field.value = "1000";
  page.listeners.input();
  assert.match(page.out.textContent, /8 trials of 1,000 epochs each: about 2\.2 hours/);
  assert.match(page.form.dataset.confirm, /8 trials of 1,000 epochs/);
  page.boxes[0].checked = false;
  page.listeners.change();
  assert.equal(page.button.disabled, true);
});

test("a page without the start form, a missing speed, a blank epochs field and no button are all handled", () => {
  assert.equal(watch({ getElementById: () => null }), null);
  assert.equal(watch(undefined), null);
  const page = fakePage("");
  page.form.dataset.perEpoch = "";
  page.form.querySelector = (q) => (q === "button" ? null : page.field);
  watch(page.doc);
  assert.match(page.out.textContent, /19 trials of 0 epochs each\. The time is estimated/);
  page.form.querySelector = () => null;
  page.listeners.change();
  assert.match(page.out.textContent, /19 trials of 0 epochs/);
});

function livePage(status = "running") {
  const live = { dataset: { url: "/admin/scan/live", status }, innerHTML: "old" };
  const doc = { hidden: false, open: null, getElementById: (id) => (id === "scanLive" ? live : null), querySelector: () => doc.open };
  return { doc, live };
}

function reply(html, status, ok = true) {
  return async () => ({ ok, headers: { get: (name) => (name === "X-Scan-Status" ? status : null) }, text: async () => html });
}

test("the status and best result refresh on their own while the scan runs", async () => {
  const page = livePage();
  const timers = [];
  let fetcher = reply("new", "running");
  const refresh = follow(page.doc, { fetcher: (...args) => fetcher(...args), reload: () => {}, timer: (fn, ms) => timers.push([fn, ms]) });
  assert.equal(timers[0][1], 5000);
  assert.equal(await refresh(), "running");
  assert.equal(page.live.innerHTML, "new");
  fetcher = reply("new", "paused");
  assert.equal(await refresh(), "paused");
  assert.equal(page.live.innerHTML, "new");
});

test("the page reloads when the scan starts or stops so the start form shows or hides", async () => {
  let reloads = 0;
  const page = livePage("running");
  const refresh = follow(page.doc, { fetcher: reply("done", "finished"), reload: () => { reloads += 1; }, timer: () => {} });
  assert.equal(await refresh(), "reloaded");
  assert.equal(reloads, 1);
  const idle = livePage("");
  const first = follow(idle.doc, { fetcher: reply("x", null), reload: () => { reloads += 1; }, timer: () => {} });
  assert.equal(await first(), "idle");
  assert.equal(reloads, 1);
  const saved = globalThis.location;
  let called = false;
  globalThis.location = { reload: () => { called = true; } };
  const page2 = livePage("idle");
  const second = follow(page2.doc, { fetcher: reply("x", "running"), timer: () => {} });
  assert.equal(await second(), "reloaded");
  assert.equal(called, true);
  globalThis.location = saved;
});

test("refreshing waits while a dialog is open or the tab is hidden, and survives errors", async () => {
  const page = livePage();
  const refresh = follow(page.doc, { fetcher: reply("x", "running", false), reload: () => {}, timer: () => {} });
  assert.equal(await refresh(), "failed");
  page.doc.open = {};
  assert.equal(await refresh(), "skipped");
  page.doc.open = null;
  page.doc.hidden = true;
  assert.equal(await refresh(), "skipped");
  const broken = livePage();
  const offline = follow(broken.doc, { fetcher: async () => { throw new Error("down"); }, timer: () => {} });
  assert.equal(await offline(), "offline");
  assert.equal(follow(undefined), null);
  assert.equal(follow({ getElementById: () => null }), null);
  assert.equal(follow(livePage().doc, { fetcher: null }), null);
  const noQuery = livePage();
  delete noQuery.doc.querySelector;
  assert.equal(await follow(noQuery.doc, { fetcher: reply("y", "running"), timer: () => {} })(), "running");
});
