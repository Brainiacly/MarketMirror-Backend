// /admin_ui/assets/layout_editor.mjs — Settings > Site layout (beta): arrange the public header and sidebar.
// Drag items between Header, Sidebar and Not shown (or use the arrow and "Move to" buttons, which also work from the
// keyboard), add dividers and spaces, and choose fonts. A preview shows the result; Save layout stores it.

const box = document.getElementById("layoutEditor");
const field = document.getElementById("layoutValue");

if (box && field) {
  const catalog = JSON.parse(box.dataset.catalog);
  const names = { ...catalog.names, divider: "Divider", space: "Flexible space" };
  const all = [...catalog.fixed, ...catalog.links];
  let seq = 0;
  let state;

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const tag = (id) => ({ id, key: `k${seq++}` });

  function fromLayout(layout) {
    const header = layout.header.map(tag), sidebar = layout.sidebar.map(tag);
    const placed = new Set([...layout.header, ...layout.sidebar]);
    return { header, sidebar, hidden: all.filter((id) => !placed.has(id)).map(tag), title_align: layout.title_align, fonts: structuredClone(layout.fonts) };
  }

  function toLayout() {
    return { header: state.header.map((i) => i.id), sidebar: state.sidebar.map((i) => i.id), title_align: state.title_align, fonts: state.fonts };
  }

  const LISTS = [["header", "Header"], ["sidebar", "Sidebar"], ["hidden", "Not shown"]];

  function item(list, it, index, length) {
    const sep = it.id === "divider" || it.id === "space";
    const moves = LISTS.filter(([k]) => k !== list && !(it.id === "title") && !(sep && k === "hidden") && !(it.id === "space" && k === "sidebar"));
    return `<li draggable="true" data-list="${list}" data-key="${it.key}" class="${sep ? "sep" : ""}">`
      + `<span class="grip" aria-hidden="true">⋮⋮</span><span class="name">${esc(names[it.id])}${it.id === "title" ? ' <small>(stays in the header)</small>' : ""}</span>`
      + `<span class="tools">`
      + `<button type="button" class="mini" data-act="up" aria-label="Move ${esc(names[it.id])} up"${index === 0 || list === "hidden" ? " disabled" : ""}>▲</button>`
      + `<button type="button" class="mini" data-act="down" aria-label="Move ${esc(names[it.id])} down"${index === length - 1 || list === "hidden" ? " disabled" : ""}>▼</button>`
      + (moves.length ? `<select class="mini-select" data-act="move" aria-label="Move ${esc(names[it.id])} to"><option value="">Move to…</option>${moves.map(([k, label]) => `<option value="${k}">${label}</option>`).join("")}</select>` : "")
      + (sep ? `<button type="button" class="mini" data-act="remove" aria-label="Remove this ${esc(names[it.id]).toLowerCase()}">×</button>` : "")
      + `</span></li>`;
  }

  function fonts() {
    const rows = Object.entries(catalog.groups).map(([g, [label, lo, hi]]) => {
      const f = state.fonts[g];
      return `<tr><th scope="row">${esc(label)}</th>`
        + `<td><select data-font="${g}" data-prop="family" aria-label="${esc(label)} font">${Object.entries(catalog.families).map(([k, v]) => `<option value="${k}"${f.family === k ? " selected" : ""}>${esc(v)}</option>`).join("")}</select></td>`
        + `<td><input type="number" data-font="${g}" data-prop="size" min="${lo}" max="${hi}" step="1" value="${f.size}" aria-label="${esc(label)} size in pixels"> <span class="hint">px (${lo}–${hi})</span></td>`
        + `<td><select data-font="${g}" data-prop="weight" aria-label="${esc(label)} weight">${catalog.weights.map((w) => `<option value="${w}"${f.weight === w ? " selected" : ""}>${{ 400: "Regular", 500: "Medium", 600: "Semibold", 700: "Bold", 800: "Extra bold" }[w]}</option>`).join("")}</select></td></tr>`;
    }).join("");
    return `<table class="font-table"><thead><tr><th scope="col">Text</th><th scope="col">Font</th><th scope="col">Size</th><th scope="col">Weight</th></tr></thead><tbody>${rows}</tbody></table>`
      + `<label class="field inline"><span class="field-label">Page title position</span><select data-align><option value="center"${state.title_align === "center" ? " selected" : ""}>Centered</option><option value="left"${state.title_align === "left" ? " selected" : ""}>Next to the items before it</option></select></label>`;
  }

  // PREVIEW WINDOW: the real public site in a frame, showing the unsaved arrangement (and the view chosen under
  // Public site view). Nothing is saved or stored until Save layout; the frame passes the settings in its address.
  const PAGES = [["compare.html", "Compare"], ["index.html", "Home"], ["results.html", "Results"], ["learn.html", "Help"], ["status.html", "Status"], ["problem.html", "Report a problem"]];
  const DESKTOP = 1400;
  box.querySelector(":scope > .hint")?.remove();   // the "Loading…" placeholder from the server
  const SHOW = [["beta", "Beta layout (your changes)"], ["current", "As it is now"], ["week1", "Week 1 proposal"], ["classic", "Classic (report)"]];
  box.insertAdjacentHTML("afterbegin", `<div class="pv-controls" role="group" aria-label="Preview options">
    <label>Show <select data-pv="show">${SHOW.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
    <label>Page <select data-pv="page">${PAGES.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
    <span class="seg" role="group" aria-label="Day, night or eye comfort"><button type="button" data-pv-theme="light" aria-pressed="true">Day</button><button type="button" data-pv-theme="dark" aria-pressed="false">Night</button><button type="button" data-pv-theme="comfort" aria-pressed="false">Eye comfort</button></span>
    <span class="seg" role="group" aria-label="Screen size"><button type="button" data-pv-size="desktop" aria-pressed="true">Desktop</button><button type="button" data-pv-size="phone" aria-pressed="false">Phone</button></span>
    <button type="button" class="pv-reload" data-pv-reload>Reload</button>
    <a class="pv-open" data-pv-open target="_blank" rel="noopener">Open in a new tab</a>
    <span class="pv-state" aria-live="polite"></span></div>
    <div class="pv-frame-wrap"><iframe class="pv-frame" title="Preview of the public site with these settings"></iframe>
      <div class="pv-fallback" hidden><p><strong>The preview could not be shown inside this page.</strong> The server's security settings may not allow the public site in a frame.</p>
      <p><a data-pv-open target="_blank" rel="noopener">Open the preview in a new tab</a>: it shows exactly the same thing, and nothing is saved.</p></div></div>
    <div id="layoutBody"></div>`);
  const frame = box.querySelector(".pv-frame"), wrap = box.querySelector(".pv-frame-wrap"), body = box.querySelector("#layoutBody");
  const pv = { page: "compare.html", theme: "light", size: "desktop", show: "beta" };
  const open = { arrange: false, fonts: false };
  const form = box.closest("form");
  const viewSelect = document.querySelector('select[name="view"]');
  let pending = null;

  function previewUrl() {
    const layout = toLayout();
    const settings = pv.show === "beta" ? { view: "modern", layout: { ...layout, beta: true } }
      : pv.show === "current" ? { view: "modern", layout: { ...layout, beta: false } }
      : { view: pv.show, layout: { ...layout, beta: false } };
    const base = catalog.site.endsWith("/") ? catalog.site : catalog.site + "/";
    return `${base}${pv.page}?preview=${encodeURIComponent(JSON.stringify(settings))}&theme=${pv.theme}`;
  }

  function fit() {
    if (pv.size === "phone") { frame.style.width = "390px"; frame.style.height = "760px"; frame.style.transform = "none"; wrap.style.height = "760px"; return; }
    const scale = Math.min(1, (wrap.clientWidth || DESKTOP) / DESKTOP);
    frame.style.width = `${DESKTOP}px`; frame.style.height = "900px"; frame.style.transform = `scale(${scale})`; wrap.style.height = `${Math.round(900 * scale)}px`;
  }

  function refresh(now = false) {
    clearTimeout(pending);
    const go = () => {
      const url = previewUrl();
      box.querySelectorAll("[data-pv-open]").forEach((a) => { a.href = url; });
      if (frame.dataset.url !== url) {
        frame.dataset.url = url; frame.src = url; ready = false;
        box.querySelector(".pv-state").textContent = "Updating preview…";
        clearTimeout(watchdog);
        watchdog = setTimeout(() => { if (!ready) showFallback(true); }, 9000);
      }
    };
    if (now) go(); else pending = setTimeout(go, 500);
  }
  // The preview page sends "mm-preview-ready" when it has drawn. If that never arrives (the frame was blocked),
  // say so plainly and offer the same preview in a new tab.
  let ready = false, watchdog = null;
  const fallback = box.querySelector(".pv-fallback");
  function showFallback(on) {
    fallback.hidden = !on; frame.hidden = on;
    if (on) { box.querySelector(".pv-state").textContent = ""; wrap.style.height = "auto"; } else fit();
  }
  addEventListener("message", (e) => {
    if (e.source !== frame.contentWindow || e.data?.type !== "mm-preview-ready") return;
    ready = true; clearTimeout(watchdog); showFallback(false); box.querySelector(".pv-state").textContent = "";
  });
  box.querySelector(".pv-controls").addEventListener("click", (e) => {
    const t = e.target.closest("button");
    if (!t) return;
    if (t.dataset.pvTheme) pv.theme = t.dataset.pvTheme;
    if (t.dataset.pvSize) pv.size = t.dataset.pvSize;
    if (t.matches("[data-pv-reload]")) { frame.dataset.url = ""; refresh(true); return; }
    box.querySelectorAll("[data-pv-theme]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.pvTheme === pv.theme)));
    box.querySelectorAll("[data-pv-size]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.pvSize === pv.size)));
    fit(); refresh(true);
  });
  box.querySelector('[data-pv="page"]').addEventListener("change", (e) => { pv.page = e.target.value; refresh(true); });
  box.querySelector('[data-pv="show"]').addEventListener("change", (e) => { pv.show = e.target.value; refresh(true); });
  form?.querySelector('input[name="beta"]')?.addEventListener("change", () => refresh());
  viewSelect?.addEventListener("change", () => refresh());
  addEventListener("resize", fit);

  function render(focusKey, focusAct) {
    body.innerHTML = `<details class="le-section" data-sec="arrange"${open.arrange ? " open" : ""}><summary>Arrange the header and sidebar <span class="hint">drag items, or use the arrows</span></summary><div class="layout-lists">${LISTS.map(([k, label]) => `<div class="layout-list"><h3>${label} <span class="count">${state[k].filter((i) => i.id !== "divider" && i.id !== "space").length}</span></h3>`
        + `<ul data-list="${k}" aria-label="${label}">${state[k].map((it, i) => item(k, it, i, state[k].length)).join("") || '<li class="empty">Drop items here</li>'}</ul>`
        + (k === "header" ? '<div class="adds"><button type="button" class="btn btn-secondary btn-small" data-add="header:divider">+ Divider</button><button type="button" class="btn btn-secondary btn-small" data-add="header:space">+ Space</button></div>'
          : k === "sidebar" ? '<div class="adds"><button type="button" class="btn btn-secondary btn-small" data-add="sidebar:divider">+ Divider</button></div>' : "")
        + `</div>`).join("")}</div>`
      + `<div class="actions"><button type="button" class="btn btn-secondary btn-small" data-defaults>Restore default arrangement</button></div></details>`
      + `<details class="le-section" data-sec="fonts"${open.fonts ? " open" : ""}><summary>Fonts <span class="hint">page title, header and sidebar</span></summary>${fonts()}</details>`
      + `<details class="le-section"><summary>How this works</summary><p class="hint">Off, visitors see the current layout, unchanged. On, the header shows only what you place in it and the other links move to a sidebar on the left (a scrolling row under the header on phones). The page title always stays in the header, and Compare must be shown. Classic and Week 1 views use their own layouts, so beta applies only to the current view. Nothing changes for visitors until you press Save layout; they see it the next time a page loads.</p></details>`
      + `<p class="why" id="layoutProblem" role="alert" hidden></p>`;
    field.value = JSON.stringify(toLayout());
    check();
    refresh();
    if (focusKey) box.querySelector(`li[data-key="${focusKey}"] [data-act="${focusAct}"]:not([disabled])`)?.focus() ?? box.querySelector(`li[data-key="${focusKey}"]`)?.focus();
  }

  // The same rules the server applies, shown before saving.
  function check() {
    const shown = new Set([...state.header, ...state.sidebar].map((i) => i.id));
    const problem = !shown.has("compare") ? "Compare must be in the header or the sidebar." : "";
    const p = box.querySelector("#layoutProblem");
    p.hidden = !problem; p.textContent = problem;
    const save = box.closest("form")?.querySelector("button:not([type])");
    if (save) save.disabled = Boolean(problem);
  }

  function find(key) {
    for (const [k] of LISTS) { const i = state[k].findIndex((it) => it.key === key); if (i >= 0) return [k, i]; }
    return [null, -1];
  }

  function move(key, to, index) {
    const [from, i] = find(key);
    if (!from) return;
    const [it] = state[from].splice(i, 1);
    if (to === "hidden" && (it.id === "divider" || it.id === "space")) return;   // dragging a divider out removes it
    const list = state[to];
    list.splice(index === undefined ? list.length : Math.min(index, list.length), 0, it);
  }

  box.addEventListener("click", (e) => {
    const add = e.target.closest("[data-add]");
    if (add) { const [list, id] = add.dataset.add.split(":"); state[list].push(tag(id)); render(); return; }
    if (e.target.closest("[data-defaults]")) { state = fromLayout(catalog.defaults); render(); return; }
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const li = btn.closest("li"), key = li.dataset.key, [list, i] = find(key);
    if (btn.dataset.act === "remove") { state[list].splice(i, 1); render(); return; }
    const j = btn.dataset.act === "up" ? i - 1 : i + 1;
    if (j < 0 || j >= state[list].length) return;
    [state[list][i], state[list][j]] = [state[list][j], state[list][i]];
    render(key, btn.dataset.act);
  });

  box.addEventListener("toggle", (e) => { const sec = e.target.dataset?.sec; if (sec) open[sec] = e.target.open; }, true);
  box.addEventListener("change", (e) => {
    const t = e.target;
    if (t.dataset.act === "move" && t.value) { const key = t.closest("li").dataset.key; move(key, t.value); render(key, "up"); return; }
    if (t.dataset.font) {
      const g = state.fonts[t.dataset.font];
      if (t.dataset.prop === "family") g.family = t.value;
      else {
        const [, lo, hi] = catalog.groups[t.dataset.font];
        const v = Math.round(Number(t.value));
        g[t.dataset.prop] = t.dataset.prop === "size" ? Math.min(hi, Math.max(lo, Number.isFinite(v) ? v : lo)) : v;
      }
      render(); return;
    }
    if (t.matches("[data-align]")) { state.title_align = t.value; render(); }
  });

  // Drag and drop, within a list or between lists. The drop position follows the pointer.
  let dragging = null;
  box.addEventListener("dragstart", (e) => {
    const li = e.target.closest?.("li[data-key]");
    if (!li) return;
    dragging = li.dataset.key; li.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", dragging);
  });
  box.addEventListener("dragend", () => { dragging = null; box.querySelectorAll(".dragging,.drop-target").forEach((n) => n.classList.remove("dragging", "drop-target")); });
  box.addEventListener("dragover", (e) => {
    const ul = e.target.closest?.("ul[data-list]");
    if (!ul || !dragging) return;
    const it = state[find(dragging)[0]][find(dragging)[1]];
    const to = ul.dataset.list;
    if ((it.id === "title" && to !== "header") || (it.id === "space" && to === "sidebar")) return;
    e.preventDefault(); ul.classList.add("drop-target");
  });
  box.addEventListener("dragleave", (e) => e.target.closest?.("ul[data-list]")?.classList.remove("drop-target"));
  box.addEventListener("drop", (e) => {
    const ul = e.target.closest?.("ul[data-list]");
    if (!ul || !dragging) return;
    e.preventDefault();
    const items = [...ul.querySelectorAll("li[data-key]")].filter((li) => li.dataset.key !== dragging);
    const index = items.findIndex((li) => { const r = li.getBoundingClientRect(); return e.clientY < r.top + r.height / 2; });
    move(dragging, ul.dataset.list, index < 0 ? items.length : index);
    dragging = null; render();
  });

  // Cancel (form reset) puts back the saved arrangement.
  box.closest("form")?.addEventListener("reset", () => setTimeout(() => { state = fromLayout(JSON.parse(field.defaultValue)); render(); }, 0));

  state = fromLayout(JSON.parse(field.value));
  render();
  fit();
  refresh(true);
}
