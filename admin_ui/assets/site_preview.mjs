// /admin_ui/assets/site_preview.mjs
// Settings > Site look: shows the public site in a frame with the look and page links picked above, before they are saved.
export function previewUrl(site, page, look, nav) {
  const view = look === "modern" && nav === "sidebar" ? "modern" : look;
  const settings = { view, layout: { beta: look === "modern" && nav === "sidebar" } };
  const base = site.endsWith("/") ? site : `${site}/`;
  return `${base}${page}?preview=${encodeURIComponent(JSON.stringify(settings))}`;
}

export function initSitePreview(doc = document) {
  const box = doc.getElementById("sitePreview"); if (!box) return false;
  const form = box.previousElementSibling?.matches?.("form") ? box.previousElementSibling : doc.querySelector('form[action$="/settings/view"]');
  const lookSelect = doc.getElementById("siteLook"), frame = box.querySelector(".pv-frame"), wrap = box.querySelector(".pv-frame-wrap");
  const pv = { page: "index.html", size: "desktop" };
  const nav = () => form?.querySelector('input[name="nav"]:checked')?.value || "top";
  const sync = () => {
    // The sidebar only works with the Newer look, so the switch is off for the other looks.
    const newer = lookSelect?.value === "modern";
    for (const r of form?.querySelectorAll('input[name="nav"]') || []) r.disabled = !newer && r.value === "sidebar";
    if (!newer) { const top = form?.querySelector('input[name="nav"][value="top"]'); if (top) top.checked = true; }
    const url = previewUrl(box.dataset.site, pv.page, lookSelect?.value || "modern", nav());
    box.querySelectorAll("[data-pv-open]").forEach((a) => { a.href = url; });
    if (frame && frame.dataset.url !== url) { frame.dataset.url = url; frame.src = url; }
    fit();
  };
  const fit = () => {
    if (!frame || !wrap) return;
    if (pv.size === "phone") { frame.style.width = "390px"; frame.style.height = "700px"; frame.style.transform = "none"; wrap.style.height = "700px"; return; }
    const W = 1280, scale = Math.min(1, (wrap.clientWidth || W) / W);
    frame.style.width = `${W}px`; frame.style.height = "820px"; frame.style.transform = `scale(${scale})`; wrap.style.height = `${Math.round(820 * scale)}px`;
  };
  form?.addEventListener("change", sync);
  box.querySelector('[data-pv="page"]')?.addEventListener("change", (e) => { pv.page = e.target.value; sync(); });
  box.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-pv-size]"); if (!b) return;
    pv.size = b.dataset.pvSize;
    box.querySelectorAll("[data-pv-size]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    fit();
  });
  globalThis.addEventListener?.("resize", fit);
  // The tab may be hidden when the page opens; size the frame when it shows.
  doc.addEventListener?.("click", (e) => { if (e.target.closest?.('[href="#tab-site"],[aria-controls="tab-site"]')) setTimeout(fit, 0); });
  sync();
  return true;
}

if (typeof document !== "undefined") initSitePreview();
