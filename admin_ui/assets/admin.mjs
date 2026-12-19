// /admin_ui/assets/admin.mjs — administrator page behavior: the collapsible sidebar, confirmation messages,
// Copy output, and live progress for the running job.

// COLLAPSE SIDEBAR / EXPAND SIDEBAR on desktops; MENU opens it on phones and tablets.
export function initSidebar(doc, storage) {
  const toggle = doc.getElementById('sidebarToggle'), menu = doc.getElementById('menuButton'), side = doc.getElementById('sidebar');
  if (!side) return false;
  const set = collapsed => {
    doc.body.classList.toggle('collapsed', collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.querySelector('.label').textContent = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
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

// Forms with data-confirm ask first: the message names the item and the consequence; Cancel keeps everything.
export function initConfirm(doc) {
  const dialog = doc.getElementById('confirmDialog');
  if (!dialog) return false;
  const ok = doc.getElementById('confirmOk'), cancel = doc.getElementById('confirmCancel');
  let pending = null;
  doc.addEventListener('submit', event => {
    const form = event.target;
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

// The progress bar under the top bar: on every page while a job runs, with how far it has got.
export function watchJobBar(doc, fetcher = fetch, schedule = setTimeout, interval = 3000) {
  const bar = doc.getElementById('jobBar');
  if (!bar) return false;
  const title = doc.getElementById('jobBarTitle'), detail = doc.getElementById('jobBarDetail'), fill = doc.getElementById('jobBarFill'), link = doc.getElementById('jobBarLink');
  let wasRunning = false;
  const tick = async () => {
    let wait = interval;
    try {
      const response = await fetcher(bar.dataset.url, {credentials: 'same-origin', cache: 'no-store'});
      if (response.ok) {
        const s = await response.json();
        bar.hidden = !s.running;
        if (s.running) {
          const pct = typeof s.progress === 'number' ? Math.round(s.progress * 100) : null;
          title.textContent = s.title || 'Working';
          const mins = Math.floor((s.seconds || 0) / 60), secs = (s.seconds || 0) % 60;
          detail.textContent = `${pct === null ? 'Starting…' : `${pct}%`} · ${mins ? `${mins} min ` : ''}${secs} s`;
          fill.style.width = pct === null ? '100%' : `${Math.max(2, pct)}%`;
          bar.classList.toggle('indeterminate', pct === null);
          link.href = s.phase === 'data' ? '/admin/data#job' : s.phase === 'testing' ? '/admin/testing#test-model' : '/admin/models#train-model';
        } else wait = interval * 4;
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
export function initArrange(doc, storage, path = globalThis.location?.pathname || '') {
  const content = doc.querySelector?.('main .content');
  if (!content || !doc.getElementById('sidebar')) return false;
  const blocks = () => [...content.children].filter(el => !el.classList.contains('page-head') && el.tagName !== 'SCRIPT');
  const keyOf = el => el.id || el.querySelector('h2, h3')?.textContent.trim().slice(0, 60) || el.className;
  const storeKey = `mm-admin-layout:${path}`;
  const save = () => { try { storage?.setItem(storeKey, JSON.stringify(blocks().map(keyOf))); } catch { /* storage unavailable */ } };
  try {
    const order = JSON.parse(storage?.getItem(storeKey) || '[]');
    const byKey = new Map(blocks().map(el => [keyOf(el), el]));
    for (const key of order) { const el = byKey.get(key); if (el) content.appendChild(el); }
    const script = [...content.children].filter(el => el.tagName === 'SCRIPT');
    for (const el of script) content.appendChild(el);
  } catch { /* keep the page order */ }
  let dragging = null;
  for (const block of blocks()) {
    if (blocks().length < 2) break;
    block.classList.add('arrangeable');
    const handle = doc.createElement('button');
    handle.type = 'button';
    handle.className = 'drag-handle';
    handle.title = 'Drag to move this section, or press the up and down arrow keys';
    handle.setAttribute('aria-label', `Move section: ${keyOf(block)}`);
    handle.textContent = '⠿';
    // Up and down arrows beside the handle move the section one place; the order is remembered.
    const tools = doc.createElement('div');
    tools.className = 'section-tools';
    const arrow = (label, text, step) => {
      const b = doc.createElement('button');
      b.type = 'button'; b.className = 'move-btn'; b.textContent = text; b.title = label; b.setAttribute('aria-label', `${label}: ${keyOf(block)}`);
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
  content.addEventListener('dragover', event => {
    if (!dragging) return;
    event.preventDefault();
    const after = blocks().filter(el => el !== dragging).find(el => event.clientY < el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2);
    if (after) after.before(dragging); else content.appendChild(dragging);
  });
  const reset = doc.createElement('button');
  reset.type = 'button'; reset.className = 'head-btn layout-reset'; reset.textContent = '⟲';
  reset.title = 'Reset page layout'; reset.setAttribute('aria-label', 'Reset page layout');
  reset.addEventListener('click', () => { try { storage?.removeItem(storeKey); } catch { /* ignore */ } globalThis.location?.reload(); });
  headTools(doc, storage, path).appendChild(reset);
  return true;
}

// The page's intro message can be closed (×) and opened again with the ⓘ button; the choice is kept per page.
function headTools(doc, storage, path) {
  const head = doc.querySelector('main .content .page-head');
  let tools = head?.querySelector('.head-tools');
  if (head && !tools) {
    tools = doc.createElement('div');
    tools.className = 'head-tools';
    head.appendChild(tools);
  }
  return tools || doc.createElement('div');
}

// Links to a section (#name) land on the same spot every time: after sections are rearranged, below the
// sticky job bar, and also when the link points at the page already open (Watch on the same page).
export function initAnchors(doc, loc = globalThis.location) {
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
    if (url.origin !== loc.origin || url.pathname !== loc.pathname || !url.hash) return;
    if (go(url.hash.slice(1), true)) { event.preventDefault(); history.replaceState(null, '', url.hash); }
  });
  return true;
}

export function initIntro(doc, storage, path = globalThis.location?.pathname || '') {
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
  open.type = 'button'; open.className = 'head-btn intro-open'; open.textContent = 'ⓘ';
  open.title = 'About this page'; open.setAttribute('aria-controls', intro.id);
  const show = (visible) => {
    intro.hidden = !visible;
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
                         reload = () => globalThis.location?.reload()) {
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

if (typeof document !== 'undefined') {
  initSidebar(document, globalThis.localStorage);
  initConfirm(document);
  initCopy(document, globalThis.navigator?.clipboard);
  initClear(document);
  initIntro(document, globalThis.localStorage);
  initArrange(document, globalThis.localStorage);
  initAnchors(document);
  watchJobBar(document);
  watchJob(document);
  watchJob(document, fetch, setTimeout, 5000, 'tests-run');
}
