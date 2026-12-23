// /tests/js/backups.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { summary, watch } from "../../admin_ui/assets/backups.mjs";

function page() {
  const listeners = [];
  const element = (extra = {}) => ({ hidden: false, disabled: false, href: "#", value: "", open: false, attrs: {}, handlers: {},
    setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; }, addEventListener(n, fn) { this.handlers[n] = fn; }, ...extra });
  const box = (value, latest) => ({ value, checked: false, dataset: { latest: latest ? "yes" : "no" }, addEventListener: (n, fn) => listeners.push(fn) });
  const boxes = [box("new.sql", true), box("old.sql", false), box("older.sql", false)];
  const summaryEl = element();
  const ids = { backupBar: element(), backupOpen: element(), backupRestore: element({ querySelector: () => summaryEl }), backupRestoreName: element(),
    backupDeleteButton: element(), backupCount: element({ textContent: "" }) };
  const doc = { getElementById: (id) => ids[id], querySelectorAll: () => boxes };
  return { doc, ids, boxes, summaryEl, change: () => listeners.forEach((fn) => fn()) };
}

test("the bar stays hidden until a backup is ticked", () => {
  const p = page();
  watch(p.doc);
  assert.equal(p.ids.backupBar.hidden, true);
  p.boxes[1].checked = true;
  p.change();
  assert.equal(p.ids.backupBar.hidden, false);
  assert.equal(p.ids.backupOpen.href, "/admin/backups/view?backup=old.sql");
  assert.equal(p.ids.backupRestoreName.value, "old.sql");
  assert.equal(p.ids.backupDeleteButton.disabled, false);
  assert.match(p.ids.backupCount.textContent, /^1 backup selected\. Open, restore or delete it\./);
});

test("several ticked: open and restore wait for one, delete keeps the latest copy", () => {
  const p = page();
  watch(p.doc);
  p.boxes[0].checked = true;
  p.change();
  assert.equal(p.ids.backupDeleteButton.disabled, true);
  assert.match(p.ids.backupCount.textContent, /latest copy can be opened or restored but not deleted/);
  p.boxes[2].checked = true;
  p.ids.backupRestore.open = true;
  p.change();
  assert.equal(p.ids.backupOpen.getAttribute("aria-disabled"), "true");
  assert.equal(p.ids.backupRestoreName.value, "");
  assert.equal(p.ids.backupRestore.open, false);
  assert.equal(p.ids.backupDeleteButton.disabled, false);
  assert.match(p.ids.backupCount.textContent, /2 backups selected.*except the latest copy/);
  let stopped = 0;
  p.ids.backupOpen.handlers.click({ preventDefault: () => { stopped += 1; } });
  p.summaryEl.handlers.click({ preventDefault: () => { stopped += 1; } });
  assert.equal(stopped, 2);
  p.boxes[0].checked = false;
  p.boxes[2].checked = false;
  p.boxes[1].checked = true;
  p.change();
  p.ids.backupOpen.handlers.click({ preventDefault: () => { stopped += 1; } });
  p.summaryEl.handlers.click({ preventDefault: () => { stopped += 1; } });
  assert.equal(stopped, 2);
});

test("summary wording and pages without the list", () => {
  assert.equal(summary(0, false), "");
  assert.match(summary(3, false), /^3 backups selected\. Open and Restore use one backup at a time; Delete removes the ticked ones\.$/);
  assert.equal(watch({ getElementById: () => null }), null);
  assert.equal(watch(undefined), null);
});
