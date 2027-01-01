// /admin_ui/assets/admin.mjs — administrator page behavior: the collapsible sidebar, confirmation messages,
// Copy output, and live progress for the running job.

// The admin page this script is on. On GitHub Pages the admin screens are shown inside the Pages admin page, which names the screen in
// mmAdminPage (pathname, search, hash, origin, reload); at the server's own address it is the browser's location.
export const here = (win = globalThis) => win.mmAdminPage || win.location;

// COLLAPSE SIDEBAR / EXPAND SIDEBAR on desktops; MENU opens it on phones and tablets.
export function initSidebar(doc, storage) {
  const toggle = doc.getElementById('sidebarToggle'), menu = doc.getElementById('menuButton'), side = doc.getElementById('sidebar');
  if (!side) return false;
  const set = collapsed => {
    doc.body.classList.toggle('collapsed', collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.querySelector('.label').textContent = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
    toggle.title = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
    toggle.querySelector('.icon').textContent = collapsed ? '»' : '«';
    try { storage?.setItem('mm-admin-sidebar', collapsed ? 'collapsed' : 'open'); } catch { /* storage unavailable */ }
  };
  let saved = null;
  try { saved = storage?.getItem('mm-admin-sidebar'); } catch { /* storage unavailable */ }
  set(saved === 'collapsed');
  toggle.addEventListener('click', () => set(!doc.body.classList.contains('collapsed')));
  menu?.addEventListener('click', () => {
    const open = menu.getAttribute('aria-expanded') !== 'true';
    menu.setAttribute('aria-expanded', String(open));
    side.classList.toggle('open', open);
  });
  return true;
}

// The sidebar keeps its scroll position from page to page, so choosing a lower link does not jump the menu back to the top.
export function initSidebarScroll(doc, storage, win = globalThis) {
  const side = doc.getElementById('sidebar'), nav = doc.getElementById('sidebarNav');
  if (!side) return false;
  const boxes = [side, nav].filter(Boolean);
  try {
    const saved = JSON.parse(storage?.getItem('mm-admin-sidebar-scroll') || '[]');
    boxes.forEach((box, i) => { if (Number.isFinite(saved[i])) box.scrollTop = saved[i]; });
  } catch { /* storage unavailable */ }
  const save = () => { try { storage?.setItem('mm-admin-sidebar-scroll', JSON.stringify(boxes.map(box => box.scrollTop))); } catch { /* storage unavailable */ } };
  side.addEventListener('click', event => { if (event.target?.closest?.('a')) save(); });
  win.addEventListener?.('pagehide', save);
  return true;
}

// Forms with data-confirm ask first: the message names the item and the consequence; Cancel keeps everything.
export function initConfirm(doc) {
  const dialog = doc.getElementById('confirmDialog');
  if (!dialog) return false;
  const ok = doc.getElementById('confirmOk'), cancel = doc.getElementById('confirmCancel');
  let pending = null;
  doc.addEventListener('submit', event => {
    const form = event.target;
    // A second button on the same form that does something safe (Test selected next to Delete selected) skips the delete question.
    if (event.submitter && 'noConfirm' in (event.submitter.dataset || {})) return;
    if (!form.dataset?.confirm || form.dataset.confirmed === 'yes') return;
    if (!form.checkValidity?.()) return;
    event.preventDefault();
    pending = form;
    doc.getElementById('confirmTitle').textContent = form.dataset.confirmTitle || 'Are you sure?';
    doc.getElementById('confirmText').textContent = form.dataset.confirm;
    ok.textContent = form.dataset.confirmAction || 'Continue';
    ok.className = 'btn ' + ('danger' in form.dataset ? 'btn-danger' : 'btn-primary');
    dialog.showModal();
  }, true);
  ok.addEventListener('click', () => {
    dialog.close();
    if (!pending) return;
    pending.dataset.confirmed = 'yes';
    pending.requestSubmit ? pending.requestSubmit() : pending.submit();
    pending = null;
  });
  cancel.addEventListener('click', () => { pending = null; dialog.close(); });
  return true;
}

// Select all and Clear for a group of checkboxes; the count and the delete button follow the ticks. A confirm message may name the count as {n}.
export function initPick(doc) {
  const tools = [...(doc.querySelectorAll?.('[data-pick-tools]') || [])];
  for (const bar of tools) {
    const group = bar.dataset.pickTools;
    const boxes = () => [...doc.querySelectorAll(`input[type=checkbox][data-pick="${group}"]`)].filter(box => !box.disabled);
    const count = bar.querySelector('[data-pick-count]');
    const needs = bar.querySelector('[data-pick-needs]'), buttons = [...bar.querySelectorAll('[data-pick-needs]')];
    const update = () => {
      const open = boxes(), n = open.filter(box => box.checked).length;
      if (count) count.textContent = n ? `${n} selected` : 'None selected';
      // With nothing that can be ticked (every model here is in use or waiting for a job), Select all and Clear are off too.
      const all = bar.querySelector('[data-pick-all]'), none = bar.querySelector('[data-pick-none]');
      if (all) all.disabled = open.length === 0 || n === open.length;
      if (none) none.disabled = n === 0;
      for (const button of buttons) button.disabled = n === 0;
      if (needs) {
        const form = needs.form || doc.getElementById(needs.getAttribute('form'));
        if (form?.dataset?.confirmTemplate) form.dataset.confirm = form.dataset.confirmTemplate.replace('{n}', String(n));
      }
      return n;
    };
    const set = (on) => { for (const box of boxes()) { if (box.checked !== on) { box.checked = on; box.dispatchEvent(new (box.ownerDocument.defaultView?.Event || Event)('change', { bubbles: true })); } } update(); };
    bar.querySelector('[data-pick-all]')?.addEventListener('click', () => set(true));
    bar.querySelector('[data-pick-none]')?.addEventListener('click', () => set(false));
    for (const box of boxes()) box.addEventListener('change', update);
    update();
  }
  return tools.length;
}

// COPY OUTPUT copies the text of the named output area.
export function initCopy(doc, clipboard) {
  doc.addEventListener('click', async event => {
    const button = event.target.closest?.('[data-copy]');
    if (!button) return;
    const source = doc.getElementById(button.dataset.copy);
    try { await clipboard.writeText(source.textContent); button.textContent = 'Copied'; }
    catch { button.textContent = 'Select the text to copy'; }
  });
}

// CLEAR OUTPUT empties the view of an output area (the saved log is not changed).
export function initClear(doc) {
  doc.addEventListener('click', event => {
    const button = event.target.closest?.('[data-clear]');
    if (!button) return;
    const target = doc.getElementById(button.dataset.clear);
    if (target) { target.textContent = ''; target.dataset.cleared = String(Date.now()); }
  });
}

// Train new model: picking "Clone of …" opens that model's settings window (loading the page that carries it when needed); a window marked data-open-now (Clone on a model's page) opens on arrival.
export function initChoiceWindows(doc) {
  for (const select of doc.querySelectorAll?.('[data-open-choice]') || []) {
    select.addEventListener('change', () => {
      const option = select.selectedOptions?.[0];
      const box = option?.dataset?.popover && doc.getElementById(option.dataset.popover);
      if (box?.showPopover) { box.showPopover(); select.value = ''; return; }
      // Windows are built only when asked for: open the page that carries this one.
      const href = option?.dataset?.href;
      if (href) { const link = doc.createElement('a'); link.href = href; doc.body.append(link); link.click(); link.remove(); select.value = ''; }
    });
  }
  for (const box of doc.querySelectorAll?.('[data-open-now]') || []) { try { box.showPopover?.(); } catch { /* already open */ } }
  // Current settings means what is in the Settings form now, saved or not: its fields go along with Train.
  for (const start of doc.querySelectorAll?.('form.start-train') || []) {
    start.addEventListener('submit', () => {
      const settings = doc.querySelector('form[action="/admin/models/settings"]');
      if (!settings || start.elements.from?.value !== 'current') return;
      for (const old of start.querySelectorAll('[data-copied]')) old.remove();
      for (const field of settings.elements) {
        if (!field.name || field.name === 'token' || field.name === 'then' || ((field.type === 'checkbox' || field.type === 'radio') && !field.checked)) continue;
        const copy = doc.createElement('input');
        copy.type = 'hidden'; copy.name = field.name; copy.value = field.value; copy.dataset.copied = '';
        start.append(copy);
      }
      const marker = doc.createElement('input');
      marker.type = 'hidden'; marker.name = 'from_form'; marker.value = '1'; marker.dataset.copied = '';
      start.append(marker);
    });
  }
  return true;
}

// The network's parts in plain words, for the groups of boxes in Starting weights and biases.
export function partName(name) {
  const lstm = /^lstm\.(weight|bias)_(ih|hh)_l(\d+)$/.exec(name);
  if (lstm) return `${lstm[2] === 'ih' ? 'Inputs into the memory' : 'Memory to memory'}, layer ${Number(lstm[3]) + 1}`;
  if (name.startsWith('projection.')) return 'Dense layer';
  if (name.startsWith('head.')) return 'Outputs';
  return name;
}

// Starting weights and biases windows: Random or Set values shows its own boxes; Each one builds a box per value from the numbers sent with the page
// and, on submit, packs them back into one field, so a form with thousands of values stays one field.
export function initStartValues(doc) {
  const show = (form) => {
    for (const el of form.querySelectorAll('[data-mode]')) {
      const [key, want] = el.dataset.mode.split('=');
      const picked = form.querySelector(`[data-switch="${key}"]:checked`);
      el.hidden = !picked || picked.value !== want;
      if (!picked && el.dataset.mode.endsWith('=random')) el.hidden = false;
    }
    for (const el of form.querySelectorAll('[data-when]')) {
      const [key, want] = el.dataset.when.split('=');
      const scope = form.querySelector(`[data-scope="${key}"]`);
      el.hidden = !scope || scope.value !== want;
    }
  };
  const build = (grid) => {
    if (grid.dataset.built) return;
    const source = grid.parentElement.querySelector(`[data-each-values="${grid.dataset.eachGrid}"]`);
    let values = {};
    try { values = JSON.parse(source?.textContent || '{}'); } catch { values = {}; }
    for (const [name, rows] of Object.entries(values)) {
      const box = doc.createElement('details'); box.className = 'each-param';
      const flat = rows.flat();
      box.innerHTML = `<summary>${partName(name)} (${flat.length.toLocaleString('en-US')})</summary>`;
      const list = doc.createElement('div'); list.className = 'each-values';
      (Array.isArray(rows[0]) ? rows : [rows]).forEach((row, r) => row.forEach((v, c) => {
        const input = doc.createElement('input');
        input.type = 'number'; input.step = '0.00001'; input.min = '-10'; input.max = '10'; input.value = v;
        input.dataset.param = name; input.dataset.pos = r * row.length + c; input.dataset.was = v;
        input.setAttribute('aria-label', `${partName(name)} ${Array.isArray(rows[0]) ? `row ${r + 1} column ${c + 1}` : `value ${c + 1}`}`);
        list.append(input);
      }));
      box.append(list); grid.append(box);
    }
    grid.dataset.built = '1';
  };
  const changes = (grid) => {
    const out = {};
    for (const input of grid.querySelectorAll('input[data-param]')) {
      if (input.value === '' || Number(input.value) === Number(input.dataset.was)) continue;
      (out[input.dataset.param] ??= []).push([Number(input.dataset.pos), Number(input.value)]);
    }
    return Object.keys(out).length ? JSON.stringify(out) : '';
  };
  for (const form of doc.querySelectorAll?.('form') || []) {
    if (!form.querySelector('[data-switch]')) continue;
    show(form);
    // The boxes are built only when their window is open: a page can hold many Clone windows with thousands of values each.
    const buildShown = (root) => { for (const g of root.querySelectorAll('[data-each-grid]')) if (!g.closest('[data-when]')?.hidden) build(g); };
    form.addEventListener('change', (e) => {
      show(form);
      if (e.target.matches('[data-scope]') && e.target.value === 'each') buildShown(e.target.closest('[popover]') || form);
    });
    form.addEventListener('toggle', (e) => { if (e.newState === 'open') buildShown(e.target); }, true);
    // Only the boxes that were changed are sent; the server rebuilds the rest, so the form stays small for any model.
    form.addEventListener('submit', () => {
      for (const grid of form.querySelectorAll('[data-each-grid]')) {
        const kind = grid.dataset.eachGrid;
        const each = grid.parentElement.querySelector(`input[name="${kind}_each"]`);
        const changed = grid.parentElement.querySelector(`input[name="${kind}_changes"]`);
        if (each) each.value = '';
        if (changed) changed.value = grid.dataset.built ? changes(grid) : '';
      }
    });
  }
  return true;
}

// The progress bar under the top bar: on every page while a job runs, with how far it has got. With several jobs, ‹ and › step through them
// (each shows its own progress and time), the count says which one this is and how many wait, and Watch opens that exact run.
// Train settings, preset: the kind is picked first and the second list keeps only that kind's presets. Custom closes the presets and opens Adjust settings.
export function initPresetKinds(doc) {
  const kind = doc.querySelector?.('[data-preset-kind]'), pick = doc.querySelector?.('[data-preset-pick]'), use = doc.querySelector?.('[data-preset-use]');
  if (!kind || !pick) return false;
  const apply = (opening) => {
    const custom = kind.value === 'custom';
    for (const group of pick.querySelectorAll('optgroup')) {
      const mine = group.dataset.group === kind.value;
      group.hidden = !mine;
      for (const o of group.querySelectorAll('option')) o.disabled = !mine;
    }
    pick.disabled = custom;
    if (use) use.disabled = custom;
    if (!custom && (!pick.selectedOptions[0] || pick.selectedOptions[0].disabled)) {
      const first = pick.querySelector(`optgroup[data-group="${kind.value}"] option`);
      if (first) pick.value = first.value;
    }
    const adjust = doc.querySelector('.adjust-box');
    if (custom && opening && adjust) { adjust.open = true; adjust.scrollIntoView?.({ block: 'start', behavior: 'smooth' }); }
  };
  kind.addEventListener('change', () => apply(true));
  apply(false);
  return true;
}

/** How many jobs are running and of which kind, with the waiting ones: "3 running: 1 training, 2 tests · 1 waiting". */
export function jobMix(jobs, queue = []) {
  const list = Array.isArray(jobs) ? jobs : [];
  const kindOf = (j) => (j.phase === "testing" || /^testing model/i.test(j.title || "") ? "test" : j.phase === "data" ? "data" : "training");
  const counts = { training: 0, test: 0, data: 0 };
  for (const j of list) counts[kindOf(j)] += 1;
  const names = { training: ["training", "trainings"], test: ["test", "tests"], data: ["data update", "data updates"] };
  const parts = Object.entries(counts).filter(([, n]) => n).map(([k, n]) => `${n} ${names[k][n === 1 ? 0 : 1]}`);
  const waiting = Array.isArray(queue) ? queue.length : 0;
  if (!list.length) return waiting ? `${waiting} waiting` : "Nothing running";
  return `${list.length} running: ${parts.join(", ")}` + (waiting ? ` · ${waiting} waiting` : "");
}

/** "about 2 h 10 min left, done around 3:40 PM" (with the day when it is not today), from the server's estimate in seconds. */
export function etaText(seconds, now = new Date()) {
  if (!Number.isFinite(seconds) || seconds < 0) return '';
  const mins = Math.max(1, Math.round(seconds / 60));
  const left = mins >= 60 ? `${Math.floor(mins / 60)} h${mins % 60 ? ` ${mins % 60} min` : ''}` : `${mins} min`;
  const at = new Date(now.getTime() + seconds * 1000);
  const clock = at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
  const day = at.toDateString() === now.toDateString() ? '' : `${at.toLocaleDateString('en-US', { weekday: 'short' })} `;
  return `about ${left} left, done around ${day}${clock}`;
}

export function jobBarText(s, index = 0) {
  const jobs = Array.isArray(s.jobs) && s.jobs.length ? s.jobs : [{ id: '', title: s.title, phase: s.phase, progress: s.progress, seconds: s.seconds }];
  const at = Math.min(Math.max(0, index), jobs.length - 1), job = jobs[at];
  const pct = typeof job.progress === 'number' ? Math.round(job.progress * 100) : null;
  const secs = Math.max(0, Math.floor(job.seconds || 0)), mins = Math.floor(secs / 60);
  const waiting = Array.isArray(s.queue) ? s.queue.length : 0;
  const id = encodeURIComponent(job.id || '');
  const href = job.phase === 'data' ? '/admin/data#job' : job.phase === 'testing' ? `/admin/testing${id ? `?test=${id}` : ''}#test-model` : `/admin/models${id ? `?job=${id}` : ''}#train-model`;
  return { at, total: jobs.length, title: job.title || 'Working', pct, href,
           detail: `${pct === null ? 'Starting…' : `${pct}%`} · ${mins ? `${mins} min ` : ''}${secs % 60} s`
             + (etaText(job.eta_seconds) ? ` · ${etaText(job.eta_seconds)}` : '') + (jobs.length > 1 || waiting ? ` · ${jobMix(jobs, s.queue)}` : ''),
           count: jobs.length > 1 ? `${at + 1} of ${jobs.length}` : '' };
}

export function watchJobBar(doc, fetcher = fetch, schedule = setTimeout, interval = 3000) {
  const bar = doc.getElementById('jobBar');
  if (!bar) return false;
  const title = doc.getElementById('jobBarTitle'), detail = doc.getElementById('jobBarDetail'), fill = doc.getElementById('jobBarFill'), link = doc.getElementById('jobBarLink');
  const step = doc.getElementById('jobBarStep'), count = doc.getElementById('jobBarCount');
  let wasRunning = false, index = 0, last = null;
  // On Train and Test the arrows under the header move through what that page can show (running jobs, then saved models); the page sets doc.mmPageSteps.
  const show = () => {
    const page = doc.mmPageSteps, running = Boolean(last && last.running);
    bar.hidden = !running && !page;
    if (running) {
      const v = jobBarText(last, index);
      index = v.at;
      title.textContent = page ? 'Working' : v.title;
      detail.textContent = page ? `${page.name()} · ${v.detail}` : v.detail;
      fill.style.width = v.pct === null ? '100%' : `${Math.max(2, v.pct)}%`;
      bar.classList.toggle('indeterminate', v.pct === null);
      link.href = v.href; link.hidden = false;
      // On Train and Test the arrows step through what the page can show (running jobs, then saved models), so the count says "view", not "job".
      if (step) { step.hidden = page ? page.total() < 2 : v.total < 2; if (count) count.textContent = page ? `view ${page.where()}` : v.count; }
    } else if (page) {
      title.textContent = 'Showing'; detail.textContent = page.name();
      fill.style.width = '0%'; bar.classList.remove('indeterminate'); link.hidden = true;
      if (step) { step.hidden = page.total() < 2; if (count) count.textContent = `view ${page.where()}`; }
    }
  };
  for (const [id, move] of [['jobBarPrev', -1], ['jobBarNext', 1]]) {
    doc.getElementById(id)?.addEventListener('click', () => {
      if (doc.mmPageSteps) { doc.mmPageSteps.step(move); show(); return; }
      const n = (last?.jobs || []).length || 1; index = (index + move + n) % n; show();
    });
  }
  doc.addEventListener?.('pagesteps', show);
  const tick = async () => {
    let wait = interval;
    try {
      const response = await fetcher(bar.dataset.url, {credentials: 'same-origin', cache: 'no-store'});
      if (response.ok) {
        const s = await response.json();
        last = s;
        show();
        if (!s.running) wait = interval * 4;
        wasRunning = s.running;
      }
    } catch { /* keep the bar as it was */ }
    schedule(tick, wasRunning ? interval : wait);
  };
  tick();
  return true;
}

// Arrange the page: drag a section by its handle (or focus the handle and press the up and down arrow keys) to move it.
// Side-by-side boxes sit in one row element, so they move together. The order is saved for this page in this browser.
export function initArrange(doc, storage, path = here()?.pathname || '') {
  const content = doc.querySelector?.('main .content');
  if (!content || !doc.getElementById('sidebar')) return false;
  // On a page with tabs, sections are arranged within each tab, and each tab remembers its own order.
  const panels = [...content.querySelectorAll('[role=tabpanel]')];
  const areas = panels.length ? panels.map(panel => [panel, `mm-admin-layout:${path}#${panel.id}`]) : [[content, `mm-admin-layout:${path}`]];
  for (const [area, storeKey] of areas) arrangeIn(doc, area, storeKey, storage);
  // The move and reset controls stay out of everyday work: they appear only after Edit layout is pressed.
  const edit = doc.createElement('button');
  edit.type = 'button'; edit.className = 'head-btn layout-edit';
  edit.innerHTML = '<span class="head-icon" aria-hidden="true">✎</span><span class="head-label">Arrange</span>';
  edit.title = 'Show the controls that move the sections of this page'; edit.setAttribute('aria-pressed', 'false');
  const reset = doc.createElement('button');
  reset.type = 'button'; reset.className = 'head-btn layout-reset';
  reset.innerHTML = '<span class="head-icon" aria-hidden="true">⟲</span><span class="head-label">Reset</span>';
  reset.title = 'Put the sections of this page back in their original order'; reset.setAttribute('aria-label', 'Reset page layout');
  reset.hidden = true;
  reset.addEventListener('click', () => { try { for (const [, key] of areas) storage?.removeItem(key); } catch { /* ignore */ } here()?.reload(); });
  edit.addEventListener('click', () => {
    const on = edit.getAttribute('aria-pressed') !== 'true';
    edit.setAttribute('aria-pressed', String(on));
    edit.querySelector('.head-label').textContent = on ? 'Done' : 'Arrange';
    edit.title = on ? 'Done arranging this page' : 'Show the controls that move the sections of this page';
    doc.body?.classList.toggle('editing-layout', on);
    reset.hidden = !on;
  });
  const tools = headTools(doc, storage, path);
  tools.appendChild(edit);
  tools.appendChild(reset);
  return true;
}

function arrangeIn(doc, area, storeKey, storage) {
  const blocks = () => [...area.children].filter(el => !el.classList.contains('page-head') && !el.classList.contains('tabs') && !el.classList.contains('workflow-tabs') && el.tagName !== 'FOOTER' && el.tagName !== 'SCRIPT');
  const keyOf = el => el.id || el.querySelector('h2, h3')?.textContent.trim().slice(0, 60) || el.className;
  const save = () => { try { storage?.setItem(storeKey, JSON.stringify(blocks().map(keyOf))); } catch { /* storage unavailable */ } };
  try {
    const order = JSON.parse(storage?.getItem(storeKey) || '[]');
    const byKey = new Map(blocks().map(el => [keyOf(el), el]));
    for (const key of order) { const el = byKey.get(key); if (el) area.appendChild(el); }
    for (const el of [...area.children].filter(el => el.tagName === 'SCRIPT')) area.appendChild(el);
  } catch { /* keep the page order */ }
  let dragging = null;
  if (blocks().length < 2) return;
  // The section's own title, as a person reads it, for the move buttons' names.
  const nameOf = (block) => (block.querySelector('h2, h3, summary')?.textContent || keyOf(block)).replace(/^\d+\.\s*/, '').replace(/\s+/g, ' ').trim();
  for (const block of blocks()) {
    block.classList.add('arrangeable');
    const handle = doc.createElement('button');
    handle.type = 'button';
    handle.className = 'drag-handle';
    handle.title = 'Drag to move this section, or press the up and down arrow keys';
    handle.setAttribute('aria-label', `Move section: ${nameOf(block)}`);
    handle.textContent = '⠿';
    // Up and down arrows beside the handle move the section one place; the order is remembered.
    const tools = doc.createElement('div');
    tools.className = 'section-tools';
    const arrow = (label, text, step) => {
      const b = doc.createElement('button');
      b.type = 'button'; b.className = 'move-btn'; b.textContent = text; b.title = label; b.setAttribute('aria-label', `${label}: ${nameOf(block)}`);
      b.addEventListener('click', () => {
        const list = blocks(), i = list.indexOf(block), j = i + step;
        if (j < 0 || j >= list.length) return;
        if (step < 0) list[j].before(block); else list[j].after(block);
        save(); b.focus(); block.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      });
      return b;
    };
    tools.append(arrow('Move up', '▲', -1), arrow('Move down', '▼', 1), handle);
    block.prepend(tools);
    handle.addEventListener('pointerdown', () => { block.draggable = true; });
    block.addEventListener('dragstart', event => { dragging = block; block.classList.add('dragging'); event.dataTransfer?.setData('text/plain', keyOf(block)); });
    block.addEventListener('dragend', () => { block.draggable = false; block.classList.remove('dragging'); dragging = null; save(); });
    handle.addEventListener('keydown', event => {
      const list = blocks(), i = list.indexOf(block);
      if (event.key === 'ArrowUp' && i > 0) { list[i - 1].before(block); }
      else if (event.key === 'ArrowDown' && i < list.length - 1) { list[i + 1].after(block); }
      else return;
      event.preventDefault(); handle.focus(); save();
    });
  }
  area.addEventListener('dragover', event => {
    if (!dragging || !area.contains(dragging)) return;
    event.preventDefault();
    const after = blocks().filter(el => el !== dragging).find(el => event.clientY < el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2);
    if (after) after.before(dragging); else area.appendChild(dragging);
  });
}

// TABS (ui.tabs): one panel shown at a time. A link to a section inside a panel (#fred, #layout…) opens that panel;
// otherwise the last tab used on this page is opened. Arrow keys move between tabs. Without scripts every panel shows.
export function initTabs(doc, storage, path = here()?.pathname || '') {
  for (const box of doc.querySelectorAll?.('[data-tabs]') || []) {
    const tabs = [...box.querySelectorAll('[role=tab]')];
    const panels = tabs.map(t => doc.getElementById(t.getAttribute('aria-controls')));
    const key = `mm-admin-tab:${path}:${box.id}`;
    const show = (i, focus = false) => {
      tabs.forEach((t, n) => { const on = n === i; t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1; panels[n].hidden = !on; });
      if (focus) tabs[i].focus();
      try { storage?.setItem(key, tabs[i].id); } catch { /* storage unavailable */ }
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => { show(i); try { history.replaceState(null, '', '#' + panels[i].id); } catch { /* ignore */ } });
      t.addEventListener('keydown', e => {
        const step = { ArrowRight: 1, ArrowLeft: -1, Home: -i, End: tabs.length - 1 - i }[e.key];
        if (step === undefined) return;
        e.preventDefault(); show((i + step + tabs.length) % tabs.length, true);
      });
    });
    const openFor = (hash) => {
      const target = hash && doc.getElementById(decodeURIComponent(hash.slice(1)));
      const i = target ? panels.findIndex(p => p === target || p.contains(target)) : -1;
      if (i >= 0) { show(i); if (target !== panels[i]) target.scrollIntoView?.({ block: 'start' }); return true; }
      return false;
    };
    if (!openFor(here()?.hash)) {
      let saved = null; try { saved = storage?.getItem(key); } catch { /* ignore */ }
      const i = tabs.findIndex(t => t.id === saved);
      show(i >= 0 ? i : 0);
    }
    globalThis.addEventListener?.('hashchange', () => openFor(here().hash));
  }
}

// The page's intro message can be closed (×) and opened again with the ⓘ button; the choice is kept per page.
// On Model pages they sit in the numbered workflow bar, right after the last tab; elsewhere beside the page title. Same place either way.
function headTools(doc, storage, path) {
  const existing = doc.querySelector('.head-tools');
  if (existing) return existing;
  const tools = doc.createElement('div');
  tools.className = 'head-tools';
  tools.setAttribute('role', 'toolbar');
  tools.setAttribute('aria-label', 'Page tools');
  const bar = doc.querySelector('main .content .workflow-tabs');
  const title = doc.querySelector('.top .top-title');
  if (bar) bar.appendChild(tools);
  else if (title) { tools.classList.add('in-top'); title.after(tools); }
  else (doc.querySelector('main .content .page-head') || doc.createElement('div')).appendChild(tools);
  return tools;
}

// Links to a section (#name) land on the same spot every time: after sections are rearranged, below the
// sticky job bar, and also when the link points at the page already open (Watch on the same page).
export function initAnchors(doc, loc = here()) {
  const go = (id, smooth) => {
    const target = id && doc.getElementById(decodeURIComponent(id));
    if (!target) return false;
    target.scrollIntoView({block: 'start', behavior: smooth ? 'smooth' : 'auto'});
    target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 1600);
    return true;
  };
  if (loc?.hash) requestAnimationFrame(() => go(loc.hash.slice(1), false));
  doc.addEventListener('click', event => {
    const link = event.target.closest?.('a[href*="#"]');
    if (!link || !loc) return;
    const url = new URL(link.href, loc.href);
    // Only the page already open: a different ?query (such as ?clone=…) is another page, so the browser or the admin shell loads it.
    if (url.origin !== loc.origin || url.pathname !== loc.pathname || url.search !== (loc.search || '') || !url.hash) return;
    if (go(url.hash.slice(1), true)) { event.preventDefault(); try { history.replaceState(null, '', url.hash); } catch { /* the Pages admin page keeps its own address */ } }
  });
  return true;
}

export function initIntro(doc, storage, path = here()?.pathname || '') {
  const head = doc.querySelector?.('main .content .page-head');
  const intro = head?.querySelector(':scope > p');
  if (!intro) return false;
  const key = `mm-admin-intro:${path}`;
  intro.id ||= 'pageIntro';
  intro.classList.add('page-intro');
  const close = doc.createElement('button');
  close.type = 'button'; close.className = 'intro-close'; close.textContent = '×';
  close.title = 'Hide this message'; close.setAttribute('aria-label', 'Hide this message');
  intro.appendChild(close);
  const open = doc.createElement('button');
  open.type = 'button'; open.className = 'head-btn intro-open';
  open.innerHTML = '<span class="head-icon" aria-hidden="true">ⓘ</span><span class="head-label">About</span>';
  open.title = 'Show or hide what this page is for'; open.setAttribute('aria-controls', intro.id);
  const show = (visible) => {
    intro.hidden = !visible;
    head.classList.toggle('intro-hidden', !visible);
    open.setAttribute('aria-expanded', String(visible));
    open.setAttribute('aria-label', visible ? 'Hide the page description' : 'Show the page description');
    try { visible ? storage?.removeItem(key) : storage?.setItem(key, 'hidden'); } catch { /* storage unavailable */ }
  };
  close.addEventListener('click', () => { show(false); open.focus(); });
  open.addEventListener('click', () => show(intro.hidden));
  headTools(doc, storage, path).prepend(open);
  let hidden = false;
  try { hidden = storage?.getItem(key) === 'hidden'; } catch { /* ignore */ }
  show(!hidden);
  return true;
}

// Keep a running job's output up to date: the data or model job (#job) and the system tests (#tests-run).
// When it finishes, the page reloads so every status on it (candidates, previous runs) shows the result.
export function watchJob(doc, fetcher = fetch, schedule = setTimeout, interval = 5000, panelId = 'job',
                         reload = () => here()?.reload()) {
  const panel = doc.getElementById(panelId);
  if (!panel || panel.dataset.running !== 'true') return false;
  const label = doc.getElementById(panel.dataset.label || 'job-label');
  const log = doc.getElementById(panel.dataset.log || 'job-log');
  const tick = async () => {
    try {
      const response = await fetcher(panel.dataset.jobUrl, {credentials: 'same-origin', cache: 'no-store'});
      if (!response.ok) return;
      const status = await response.json();
      if (label) label.textContent = status.label;
      if (log) { log.textContent = status.log; log.scrollTop = log.scrollHeight; }
      if (!status.running) { panel.dataset.running = 'false'; reload(); return; }
    } catch { /* keep the last status visible if the connection drops */ }
    schedule(tick, interval);
  };
  schedule(tick, interval);
  return true;
}

// A button press reloads the same page; put the page back where it was scrolled instead of at the top.
export function initKeepPlace(doc, storage, win = globalThis) {
  const key = 'mm-admin-place';
  const page = () => (here(win)?.pathname || '') + (here(win)?.search || '');
  const panes = () => [doc.getElementById?.('main'), doc.scrollingElement].filter(Boolean);
  doc.addEventListener?.('submit', event => {
    const form = event.target;
    if (form.method.toLowerCase() !== 'post' || form.hasAttribute('download') || /\/logout$/.test(form.action)) return;
    // A button may name the part of the page to show next (Train shows the training charts, Test the testing charts).
    const land = event.submitter?.dataset?.land || form.dataset?.land || '';
    try { storage?.setItem(key, JSON.stringify({path: page(), tops: panes().map(p => p.scrollTop), land})); } catch { /* storage unavailable */ }
  }, true);
  let saved = null;
  try { saved = JSON.parse(storage?.getItem(key) || 'null'); storage?.removeItem(key); } catch { saved = null; }
  if (!saved) return false;
  const target = saved.land && doc.getElementById?.(saved.land);
  if (target) {
    // A place inside a tab opens that tab first.
    const panel = target.closest?.('[role=tabpanel]');
    if (panel && panel.hidden) doc.getElementById?.('tab-' + panel.id)?.click?.();
    const go = () => target.scrollIntoView?.({block: 'start'});
    go(); (win.requestAnimationFrame || (f => f()))(go);
    return true;
  }
  if (saved.path !== page() || here(win)?.hash) return false;
  const put = () => panes().forEach((p, i) => { if (Number.isFinite(saved.tops?.[i])) p.scrollTop = saved.tops[i]; });
  put();
  (win.requestAnimationFrame || (f => f()))(put);
  return true;
}

// Settings > Pictures and charts can replace the drawing on the sign-in page with a picture (FR-ADM-11); the drawing stays when none is chosen.
export async function initSigninPicture(doc, fetcher = globalThis.fetch) {
  const art = doc.getElementById?.('signinArt');
  if (!art || !fetcher) return false;
  try {
    const view = await (await fetcher('/api/public/view', { cache: 'no-store' })).json();
    const slot = (view.items?.signin || []).find(x => x.item === 'image');
    if (!slot || !slot.image || !/^\/api\/public\/view\?image=\d+$/.test(slot.image)) return false;
    const img = doc.createElement('img');
    img.src = slot.image; img.alt = slot.alt || ''; img.className = 'signin-photo';
    art.replaceChildren(img); art.removeAttribute('aria-hidden');
    return true;
  } catch { return false; }
}

// Keep the Models sidebar destination on the last explicitly visited workflow page.
export function initModelNavigation(doc, storage, path = here()?.pathname || '') {
  const allowed = ['/admin/models', '/admin/testing', '/admin/model-library'];
  const key = 'mm-admin-model-page';
  try {
    if (allowed.includes(path)) storage?.setItem(key, path);
    const last = storage?.getItem(key);
    const sidebarLink = doc.querySelector('#sidebarNav a[href="/admin/models"]');
    if (sidebarLink && allowed.includes(last)) sidebarLink.href = last;
  } catch { /* storage unavailable */ }
}

// Everything an admin page needs, started once when the page loads.
export function start(doc, win = globalThis) {
  initSidebar(doc, win.localStorage);
  initSidebarScroll(doc, win.sessionStorage);
  initConfirm(doc);
  initCopy(doc, win.navigator?.clipboard);
  initClear(doc);
  initPick(doc);
  initIntro(doc, win.localStorage);
  initTabs(doc, win.localStorage);
  initArrange(doc, win.localStorage);
  initAnchors(doc);
  watchJobBar(doc);
  initPresetKinds(doc);
  initChoiceWindows(doc);
  initStartValues(doc);
  initModelNavigation(doc, win.sessionStorage);
  initKeepPlace(doc, win.sessionStorage);
  initSigninPicture(doc);
  if (!doc.querySelector?.('.workflow-tabs')) watchJob(doc);
  watchJob(doc, fetch, setTimeout, 5000, 'tests-run');
  showWhenReady(doc, win);
}

// The page is shown only after the steps above have added their buttons and hidden what should be hidden, so it does not jump while it loads.
export function showWhenReady(doc, win = globalThis) {
  const root = doc.documentElement;
  if (!root?.classList) return false;
  const hash = (here(win)?.hash || '').slice(1);
  const target = hash && doc.getElementById?.(decodeURIComponent(hash));
  const frame = win.requestAnimationFrame || (f => f());
  frame(() => {
    root.classList.add('mm-ready');
    // A link to a part of the page lands there once everything above it has its final size.
    if (target && !target.closest?.('[hidden]')) target.scrollIntoView?.({ block: 'start' });
  });
  return true;
}

if (typeof document !== 'undefined') start(document);
