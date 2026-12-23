// /admin_ui/assets/sweep.mjs — Best settings scan: keeps the estimate in step with the boxes and the epochs, and refreshes the status and best result without reloading.

export function planSize(sizes) {
  const chosen = sizes.filter((n) => n > 0);
  const singles = chosen.reduce((sum, n) => sum + n, 0);
  const combos = chosen.length ? chosen.reduce((product, n) => product * n, 1) : 0;
  return { singles, combos, total: singles + combos };
}

export function estimateText(total, epochs, perEpoch) {
  if (!total) return "Choose at least one setting or the model inputs to try.";
  const trials = `${total.toLocaleString("en-US")} trials of ${epochs.toLocaleString("en-US")} epochs each`;
  if (!perEpoch) return `${trials}. The time is estimated after the first trial finishes.`;
  const seconds = total * epochs * perEpoch;
  for (const [unit, size] of [["years", 31557600], ["weeks", 604800], ["days", 86400], ["hours", 3600]]) {
    if (seconds >= size) return `${trials}: about ${(seconds / size).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} ${unit} at the current speed.`;
  }
  return `${trials}: about ${Math.max(1, Math.round(seconds / 60)).toLocaleString("en-US")} minutes at the current speed.`;
}

export function warningText(estimate) {
  return `This can take weeks or longer. ${estimate} Choosing fewer settings or fewer epochs makes it shorter. It runs in the background at low priority; the site, data updates and training keep working.`;
}

export function watch(doc = globalThis.document) {
  const form = doc?.getElementById?.("sweepStart");
  const out = doc?.getElementById?.("sweepEstimate");
  if (!form || !out) return null;
  const perEpoch = Number(form.dataset.perEpoch) || null;
  const update = () => {
    const sizes = [...form.querySelectorAll("input[type=checkbox][data-values]")].filter((box) => box.checked).map((box) => Number(box.dataset.values));
    const epochs = Math.max(0, Math.round(Number(form.querySelector("input[name=epochs]")?.value) || 0));
    const { singles, total } = planSize(sizes);
    const text = estimateText(total, epochs, perEpoch);
    out.textContent = total ? `${text} The first ${singles.toLocaleString("en-US")} trials change one thing at a time; the rest try every combination.` : text;
    form.dataset.confirm = warningText(text);
    const button = form.querySelector("button");
    if (button) button.disabled = !total || !epochs;
    return text;
  };
  form.addEventListener("input", update);
  form.addEventListener("change", update);
  update();
  return update;
}

const ACTIVE = new Set(["running", "paused"]);

export function follow(doc = globalThis.document, { fetcher = globalThis.fetch, reload = () => globalThis.location?.reload(), every = 5000, timer = globalThis.setInterval } = {}) {
  const live = doc?.getElementById?.("scanLive");
  if (!live || !fetcher) return null;
  let status = live.dataset.status || null;
  const refresh = async () => {
    if (doc.hidden || doc.querySelector?.("dialog[open]")) return "skipped";
    let response;
    try {
      response = await fetcher(live.dataset.url, { credentials: "same-origin", headers: { Accept: "text/html" } });
    } catch {
      return "offline";
    }
    if (!response.ok) return "failed";
    const next = response.headers.get("X-Scan-Status") || "idle";
    if (status !== null && ACTIVE.has(status) !== ACTIVE.has(next)) {
      reload();
      return "reloaded";
    }
    status = next;
    const html = await response.text();
    if (html !== live.innerHTML) live.innerHTML = html;
    return next;
  };
  timer(refresh, every);
  return refresh;
}

watch();
follow();
