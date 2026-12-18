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
  watchJob(document);
  watchJob(document, fetch, setTimeout, 5000, 'tests-run');
}
