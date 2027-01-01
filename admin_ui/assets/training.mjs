// /admin_ui/assets/training.mjs — Training center: live meters, line charts and diagrams for model training and testing.
const NIGHT = Object.freeze({
  training: "#22d3ee", validation: "#f472b6", alpha: "#fbbf24", best: "rgba(52, 211, 153, 0.18)", bestLine: "#34d399",
  grid: "rgba(148, 163, 184, 0.16)", text: "#cbd5e1", muted: "#7c8ba1", lstm: "#22d3ee", baseline: "#a78bfa", limit: "#f8fafc",
  pass: "#34d399", fail: "#f87171", warn: "#fbbf24", twin: "#fb923c"
});
// Day mode: the same colors, deepened so they read on a light panel.
const DAY = Object.freeze({ ...NIGHT, training: "#0891b2", validation: "#db2777", alpha: "#d97706", best: "rgba(16, 185, 129, 0.16)", bestLine: "#059669",
  grid: "rgba(100, 116, 139, 0.2)", text: "#334155", muted: "#64748b", lstm: "#0891b2", baseline: "#7c3aed", limit: "#0f172a", pass: "#059669", fail: "#dc2626", warn: "#d97706", twin: "#ea580c" });
// Color-blind charts (the eye switch): Okabe–Ito colors, which stay apart for red-green and blue-yellow color blindness.
// The model is blue, the twin orange, the baseline reddish purple; pass is bluish green and fail vermillion, and every mark also differs by shape or dash.
const SAFE_NIGHT = Object.freeze({ ...NIGHT, training: "#56b4e9", validation: "#e69f00", alpha: "#f0e442", best: "rgba(0, 158, 115, 0.2)", bestLine: "#2fd3a0",
  lstm: "#56b4e9", baseline: "#cc79a7", twin: "#e69f00", pass: "#2fd3a0", fail: "#ff8a4c", warn: "#f0e442" });
const SAFE_DAY = Object.freeze({ ...DAY, training: "#0072b2", validation: "#c46f00", alpha: "#8a7f00", best: "rgba(0, 158, 115, 0.16)", bestLine: "#009e73",
  lstm: "#0072b2", baseline: "#a8447f", twin: "#c46f00", pass: "#007a59", fail: "#c24e00", warn: "#8a7f00" });
const COLORS = { ...NIGHT };
function usePalette(doc) {
  const root = doc?.documentElement?.dataset || {};
  const dark = (root.theme || "dark") === "dark", safe = root.vision === "safe";
  Object.assign(COLORS, safe ? (dark ? SAFE_NIGHT : SAFE_DAY) : dark ? NIGHT : DAY);
  LINE_COLORS.splice(0, LINE_COLORS.length, ...(safe ? (dark ? ["#56b4e9", "#e69f00", "#2fd3a0", "#cc79a7", "#f0e442"] : ["#0072b2", "#c46f00", "#009e73", "#a8447f", "#8a7f00"]) : BASE_LINE_COLORS));
}
const RING = 2 * Math.PI * 50;

export const fmt = (v, digits = 4) => (v === null || v === undefined || !Number.isFinite(v) ? "—"
  : Math.abs(v) !== 0 && (Math.abs(v) < 0.001 || Math.abs(v) >= 100000) ? v.toExponential(2) : v.toFixed(digits));

/** A key across the top of a chart: each item is a short line (solid or dashed), a filled box or a tick, then its name. Returns the height used. */
export function legend(ctx, items, left, top, right) {
  ctx.save();
  ctx.font = "12px system-ui, sans-serif"; ctx.textAlign = "left"; ctx.lineWidth = 2;
  let x = left, y = top + 10;
  for (const item of items) {
    const size = (ctx.measureText(item.label).width || item.label.length * 6.5) + 30;
    if (x + size > right && x > left) { x = left; y += 18; }
    ctx.strokeStyle = item.color; ctx.fillStyle = item.color; ctx.setLineDash(item.dash || []);
    if (item.kind === "box") ctx.fillRect(x, y - 6, 16, 10);
    else if (item.kind === "tick") { ctx.beginPath(); ctx.moveTo(x + 8, y - 8); ctx.lineTo(x + 8, y + 5); ctx.stroke(); }
    else { ctx.lineWidth = item.width || 2; ctx.beginPath(); ctx.moveTo(x, y - 1); ctx.lineTo(x + 16, y - 1); ctx.stroke(); ctx.lineWidth = 2; }
    ctx.setLineDash([]); ctx.fillStyle = COLORS.text; ctx.fillText(item.label, x + 21, y + 3);
    x += size;
  }
  ctx.restore();
  return y - top + 12;
}

export function colorScale(t) {
  // 0 = best (green) … 1 = worst (red), through amber.
  const stops = [[52, 211, 153], [251, 191, 36], [248, 113, 113]];
  const x = Math.max(0, Math.min(1, t)) * 2, i = Math.min(1, Math.floor(x)), f = x - i;
  const c = stops[i].map((v, k) => Math.round(v + (stops[i + 1][k] - v) * f));
  return `rgb(${c.join(",")})`;
}

function setup(canvas) {
  const ratio = globalThis.devicePixelRatio || 1;
  const width = canvas.clientWidth || canvas.parentElement.clientWidth || 600;
  // The drawing buffer is resized below (canvas.height), which also changes the height attribute; keep the
  // designed height separately so the chart never grows on screens that scale pixels (125%, 150%, 200%).
  if (!canvas.dataset.height) canvas.dataset.height = canvas.getAttribute("height") || "260";
  const height = Math.min(480, Number(canvas.dataset.height) || 260);
  canvas.style.height = `${height}px`;
  canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.font = "12px Inter, system-ui, sans-serif";
  return { ctx, width, height };
}

function empty(ctx, width, height, text) {
  // The message wraps onto more lines so it fits a phone screen.
  ctx.fillStyle = COLORS.muted; ctx.textAlign = "center";
  const lines = [], room = Math.max(120, width - 32);
  let line = "";
  for (const word of String(text).split(" ")) {
    const next = line ? `${line} ${word}` : word;
    if (line && ctx.measureText && ctx.measureText(next).width > room) { lines.push(line); line = word; } else line = next;
  }
  lines.push(line);
  lines.forEach((l, i) => ctx.fillText(l, width / 2, height / 2 + (i - (lines.length - 1) / 2) * 18));
}

export function logRange(values) {
  const good = values.filter((v) => Number.isFinite(v) && v > 0);
  if (!good.length) return [1e-3, 1];
  let lo = Math.min(...good), hi = Math.max(...good);
  if (lo === hi) { lo /= 2; hi *= 2; }
  return [Math.pow(10, Math.floor(Math.log10(lo) * 4) / 4), Math.pow(10, Math.ceil(Math.log10(hi) * 4) / 4)];
}

/** Charts are drawn on a canvas, so each one also carries a written summary for screen readers (NFR-PLT-04). */
export function describe(canvas, text) {
  canvas?.setAttribute?.("role", "img");
  canvas?.setAttribute?.("aria-label", text);
  return text;
}

function drawLoss(canvas, data, hover) {
  const { ctx, width, height } = setup(canvas);
  const epochs = data.epochs || [];
  if (!epochs.length) { describe(canvas, "Loss chart: no training recorded yet."); return empty(ctx, width, height, "No training recorded yet. Press Train new model above."); }
  const keyItems = [{ label: "Training loss", color: COLORS.training }, { label: "Checking loss", color: COLORS.validation, dash: [6, 4] },
    { label: "Alpha (right scale)", color: COLORS.alpha, width: 1.2 }, { label: "Best range", color: COLORS.best, kind: "box" },
    { label: "Saved epoch", color: COLORS.bestLine, kind: "tick" }, { label: "Fewest epochs", color: COLORS.muted, dash: [5, 5] }];
  const keyHeight = legend(ctx, keyItems, 58, 2, width - 10);
  const pad = { l: 58, r: 62, t: 16 + keyHeight, b: 44 };
  const W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  // The axis runs to the fewest epochs or as far as training went, whichever is longer; training past the fewest only continues while it improves.
  const maxEpoch = Math.max(data.minimum || 0, epochs[epochs.length - 1].epoch, 1);
  const [lo, hi] = logRange(epochs.flatMap((e) => [e.training_loss, e.validation_loss]));
  const [alo, ahi] = logRange(epochs.map((e) => e.alpha));
  const X = (e) => pad.l + (e / maxEpoch) * W;
  const Y = (v) => pad.t + H - ((Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo))) * H;
  const A = (v) => pad.t + H - ((Math.log10(v) - Math.log10(alo)) / (Math.log10(ahi) - Math.log10(alo))) * H;
  // Grid and axes
  ctx.strokeStyle = COLORS.grid; ctx.fillStyle = COLORS.muted; ctx.lineWidth = 1; ctx.textAlign = "right";
  for (let k = 0; k <= 4; k++) {
    const v = Math.pow(10, Math.log10(lo) + (k / 4) * (Math.log10(hi) - Math.log10(lo))), y = Y(v);
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + W, y); ctx.stroke(); ctx.fillText(fmt(v, 3), pad.l - 6, y + 4);
  }
  ctx.textAlign = "left"; ctx.fillStyle = COLORS.alpha;
  for (let k = 0; k <= 2; k++) {
    const v = Math.pow(10, Math.log10(alo) + (k / 2) * (Math.log10(ahi) - Math.log10(alo)));
    ctx.fillText(fmt(v, 5), pad.l + W + 6, A(v) + 4);
  }
  ctx.fillStyle = COLORS.muted; ctx.textAlign = "center";
  for (let k = 0; k <= 5; k++) { const e = Math.round((k / 5) * maxEpoch); ctx.fillText(e.toLocaleString(), X(e), height - 24); }
  ctx.fillText("Epoch", pad.l + W / 2, height - 6);
  ctx.save(); ctx.translate(12, pad.t + H / 2); ctx.rotate(-Math.PI / 2); ctx.fillText("Loss (log scale)", 0, 0); ctx.restore();
  // Best range and fewest-epochs line
  const best = (data.ranges || []).reduce((b, r) => (!b || r.average < b.average ? r : b), null);
  if (best) {
    ctx.fillStyle = COLORS.best; ctx.fillRect(X(best.first), pad.t, Math.max(2, X(best.last) - X(best.first)), H);
    if (data.best_epoch) { ctx.strokeStyle = COLORS.bestLine; ctx.setLineDash([]); ctx.beginPath(); ctx.moveTo(X(data.best_epoch), pad.t); ctx.lineTo(X(data.best_epoch), pad.t + H); ctx.stroke(); }
  }
  if (data.minimum && data.minimum < maxEpoch) {
    ctx.strokeStyle = COLORS.muted; ctx.setLineDash([5, 5]); ctx.beginPath(); ctx.moveTo(X(data.minimum), pad.t); ctx.lineTo(X(data.minimum), pad.t + H); ctx.stroke(); ctx.setLineDash([]);
  }
  const line = (key, color, scale, width_ = 1.6) => {
    ctx.strokeStyle = color; ctx.lineWidth = width_; ctx.beginPath(); let started = false;
    for (const e of epochs) {
      const v = e[key]; if (!(v > 0)) { started = false; continue; }
      const x = X(e.epoch), y = scale(v);
      if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
    }
    ctx.stroke();
  };
  ctx.shadowColor = COLORS.training; ctx.shadowBlur = 6; line("training_loss", COLORS.training, Y);
  // Checking loss is dashed, so the two lines differ by more than color.
  ctx.shadowColor = COLORS.validation; ctx.setLineDash([6, 4]); line("validation_loss", COLORS.validation, Y); ctx.setLineDash([]); ctx.shadowBlur = 0;
  line("alpha", COLORS.alpha, A, 1.2);
  const now = epochs[epochs.length - 1], bestRun = (data.ranges || []).reduce((b, r) => (!b || r.average < b.average ? r : b), null);
  describe(canvas, `Loss by epoch (log scale): training loss solid, checking loss dashed, alpha thin. Epoch ${now.epoch.toLocaleString("en-US")} of ${maxEpoch.toLocaleString("en-US")}: training loss ${fmt(now.training_loss, 4)}, checking loss ${fmt(now.validation_loss, 4)}.`
    + (bestRun ? ` Best run of epochs: ${bestRun.first.toLocaleString("en-US")} to ${bestRun.last.toLocaleString("en-US")}.` : ""));
  // Alpha changes: amber markers along the top
  ctx.fillStyle = COLORS.alpha;
  for (const ev of (data.events || []).filter((e) => e.kind === "alpha")) {
    const x = X(ev.epoch); ctx.beginPath(); ctx.moveTo(x - 4, pad.t); ctx.lineTo(x + 4, pad.t); ctx.lineTo(x, pad.t + 7); ctx.fill();
  }
  if (hover !== null && hover !== undefined) {
    const e = epochs.reduce((b, p) => (Math.abs(X(p.epoch) - hover) < Math.abs(X(b.epoch) - hover) ? p : b), epochs[0]);
    const x = X(e.epoch);
    ctx.strokeStyle = "rgba(248,250,252,0.5)"; ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + H); ctx.stroke();
    const lines = [`Epoch ${e.epoch.toLocaleString()}`, `Training loss ${fmt(e.training_loss, 6)}`, `Checking loss ${fmt(e.validation_loss, 6)}`, `Alpha ${fmt(e.alpha, 6)}`];
    const boxX = Math.min(x + 10, width - 190);
    ctx.fillStyle = "rgba(15,23,42,0.92)"; ctx.fillRect(boxX, pad.t + 8, 180, 74); ctx.strokeStyle = "rgba(34,211,238,0.6)"; ctx.strokeRect(boxX, pad.t + 8, 180, 74);
    ctx.textAlign = "left";
    lines.forEach((t, i) => { ctx.fillStyle = [COLORS.text, COLORS.training, COLORS.validation, COLORS.alpha][i]; ctx.fillText(t, boxX + 10, pad.t + 26 + i * 16); });
  }
}

function drawRanges(canvas, data) {
  const { ctx, width, height } = setup(canvas);
  const ranges = data.ranges || [];
  if (!ranges.length) { describe(canvas, "Ranges chart: no ranges yet."); return empty(ctx, width, height, "Ranges appear after the first range of epochs."); }
  const lowest = ranges.reduce((b, r) => (r.average < b.average ? r : b));
  describe(canvas, `Average checking loss for each run of epochs (taller is worse). Lowest: ${fmt(lowest.average, 4)} in epochs ${lowest.first.toLocaleString("en-US")} to ${lowest.last.toLocaleString("en-US")}.`);
  const pad = { l: 50, r: 10, t: 10, b: 26 }, W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  const values = ranges.map((r) => r.average), lo = Math.min(...values), hi = Math.max(...values);
  const bw = W / ranges.length;
  ranges.forEach((r, i) => {
    const t = hi === lo ? 0 : (r.average - lo) / (hi - lo);
    const h = Math.max(2, (0.15 + 0.85 * t) * H);  // taller and redder = higher loss
    ctx.fillStyle = colorScale(t); ctx.fillRect(pad.l + i * bw + 1, pad.t + H - h, Math.max(1, bw - 2), h);
  });
  ctx.fillStyle = COLORS.muted; ctx.textAlign = "right"; ctx.fillText(fmt(hi, 3), pad.l - 6, pad.t + 10); ctx.fillText(fmt(lo, 3), pad.l - 6, pad.t + H);
  ctx.textAlign = "center"; ctx.fillText(`epochs ${ranges[0].first.toLocaleString()}–${ranges[ranges.length - 1].last.toLocaleString()}`, pad.l + W / 2, height - 6);
}

function drawBars(canvas, rows, emptyText) {
  const { ctx, width, height } = setup(canvas);
  if (!rows.length) { describe(canvas, emptyText); return empty(ctx, width, height, emptyText); }
  const twin = rows.some((r) => Number.isFinite(r.twin));
  describe(canvas, "Average miss for each forecast: this model's LSTM, " + (twin ? "its hybrid twin, " : "") + "and the baseline. "
    + rows.map((r) => `${r.name}: LSTM ${fmt(r.lstm, 2)}${twin ? `, hybrid twin ${fmt(r.twin, 2)}` : ""}, baseline ${fmt(r.baseline, 2)}${r.unit ? ` ${r.unit}` : ""}.`).join(" "));
  const keyItems = [{ label: "This model (LSTM)", color: COLORS.lstm, kind: "box" }, ...(twin ? [{ label: "Hybrid twin", color: COLORS.twin, kind: "box" }] : []),
    { label: "Baseline", color: COLORS.baseline, kind: "box" }, { label: "Over the limit", color: COLORS.fail, kind: "box" }, { label: "Limit", color: COLORS.limit, kind: "tick" }];
  const keyHeight = legend(ctx, keyItems, 12, 2, width - 10);
  const pad = { l: 132, r: 150, t: 10 + keyHeight, b: 20 }, W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  const top = Math.max(...rows.flatMap((r) => [r.lstm, r.twin, r.baseline, r.allowance || r.limit].filter(Number.isFinite)), 1) * 1.1;
  const X = (v) => pad.l + (v / top) * W, rowH = H / rows.length;
  rows.forEach((r, i) => {
    const y = pad.t + i * rowH;
    ctx.fillStyle = COLORS.text; ctx.textAlign = "right"; ctx.fillText(r.name, pad.l - 8, y + rowH / 2 + 4);
    const thick = twin ? rowH * 0.22 : rowH * 0.3;
    const bar = (v, color, dy) => { if (!Number.isFinite(v)) return; ctx.fillStyle = color; ctx.fillRect(pad.l, y + dy, Math.max(1, X(v) - pad.l), thick); };
    const within = (v) => (r.limit === undefined ? v <= r.baseline : v <= (r.allowance || r.limit));
    const ok = within(r.lstm);
    if (twin) { bar(r.lstm, ok ? COLORS.lstm : COLORS.fail, rowH * 0.08); bar(r.twin, within(r.twin) ? COLORS.twin : COLORS.fail, rowH * 0.36); bar(r.baseline, COLORS.baseline, rowH * 0.64); }
    else { bar(r.lstm, ok ? COLORS.lstm : COLORS.fail, rowH * 0.12); bar(r.baseline, COLORS.baseline, rowH * 0.5); }
    if (Number.isFinite(r.limit)) {
      ctx.strokeStyle = COLORS.limit; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(X(r.limit), y + 2); ctx.lineTo(X(r.limit), y + rowH - 2); ctx.stroke();
      if (r.allowance) { ctx.strokeStyle = COLORS.warn; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(X(r.allowance), y + 2); ctx.lineTo(X(r.allowance), y + rowH - 2); ctx.stroke(); ctx.setLineDash([]); }
    }
    ctx.textAlign = "left"; ctx.fillStyle = COLORS.muted;
    ctx.fillStyle = ok ? COLORS.pass : COLORS.fail;
    ctx.fillText(`${fmt(r.lstm, 2)}${twin ? ` · ${fmt(r.twin, 2)}` : ""} vs ${fmt(r.baseline, 2)}${r.unit ? ` ${r.unit}` : ""}`, width - pad.r + 8, y + rowH / 2 + 4);
  });
}

/** One forecast's verdict in every test: the newest held-out months, the housing downturn and each earlier period.
    Each row holds this model's LSTM, its hybrid twin and the baseline, the limit, and whether each passed; a missing score stays null. */
export function scoreRows(data, key) {
  const num = (v) => (Number.isFinite(v) ? v : null);
  const twinFor = (match) => { const t = (data.twin_periods || []).find(match); const s = t && t.series ? t.series[key] : null; return s ? { twin: num(s.twin), passed: Boolean(s.passed) } : { twin: null, passed: null }; };
  const a = (data.accuracy || []).find((r) => r.key === key) || null;
  const limit = a ? num(a.allowance || a.limit) : null;
  const unit = a && a.unit === "pts" ? "pts" : key === "stock" ? "pts" : "%";
  const rows = [];
  if (a && num(a.lstm) !== null) {
    const t = twinFor((p) => p.kind === "holdout");
    rows.push({ label: "Newest held-out months", short: "Newest", lstm: num(a.lstm), baseline: num(a.baseline), limit, twin: t.twin, lstmPass: a.method === "lstm", twinPass: t.passed });
  }
  const d = (data.downturn || []).find((r) => r.key === key && r.covered);
  if (d && num(d.lstm) !== null) {
    const t = twinFor((p) => p.kind === "downturn");
    const span = data.downturn_period && data.downturn_period[0] ? ` ${data.downturn_period[0]} to ${data.downturn_period[1]}` : "";
    rows.push({ label: `Downturn${span}`, short: "Downturn", lstm: num(d.lstm), baseline: num(d.baseline), limit, twin: t.twin,
                lstmPass: num(d.baseline) !== null && d.lstm < d.baseline && (limit === null || d.lstm <= limit), twinPass: t.passed });
  }
  for (const p of data.periods || []) {
    const s = (p.series || []).find((x) => x.key === key);
    if (!s || num(s.lstm) === null) continue;
    const lim = num(s.limit) ?? limit;
    const t = twinFor((x) => x.first === p.first);
    rows.push({ label: `${p.first} to ${p.last}`, short: `${String(p.first).slice(0, 4)}–${String(p.last).slice(0, 4)}`, lstm: num(s.lstm), baseline: num(s.baseline), limit: lim, twin: t.twin,
                lstmPass: Boolean(s.better) && (lim === null || s.lstm <= lim), twinPass: t.passed });
  }
  return { rows, unit };
}

/** The scorecard: for one forecast, a row per test. Left of the limit line is a pass; a dot left of the baseline's ring beats the simple method.
    The right column says which of the two models passed that test, so the whole verdict reads down one column. */
export function drawScorecard(canvas, card, name) {
  const { ctx, width, height } = setup(canvas);
  const rows = (card && card.rows) || [];
  if (!rows.length) { describe(canvas, `${name}: no test scores yet.`); return empty(ctx, width, height, "The scorecard fills in as each test is scored: the newest months, the housing downturn, then each earlier period."); }
  const u = card.unit === "pts" ? " pts" : "%";
  const twin = rows.some((r) => r.twin !== null);
  const passed = (k) => rows.filter((r) => r[k] === true).length;
  describe(canvas, `${name}: this model passed ${passed("lstmPass")} of ${rows.length} tests` + (twin ? `, the hybrid twin ${passed("twinPass")} of ${rows.length}` : "") + ". "
    + rows.map((r) => `${r.label}: LSTM ${fmt(r.lstm, 2)}${u}${twin ? `, twin ${fmt(r.twin, 2)}${u}` : ""}, baseline ${fmt(r.baseline, 2)}${u}${r.limit !== null ? `, limit ${fmt(r.limit, 2)}${u}` : ""}.`).join(" "));
  const keyItems = [{ label: "● This model (LSTM)", color: COLORS.lstm, kind: "box" }, ...(twin ? [{ label: "■ Hybrid twin", color: COLORS.twin, kind: "box" }] : []),
    { label: "○ Baseline", color: COLORS.baseline, kind: "box" }, { label: "Limit", color: COLORS.limit, kind: "tick" }];
  const keyHeight = legend(ctx, keyItems, 12, 2, width - 10);
  const narrow = width < 560;
  ctx.font = "12px system-ui, sans-serif";
  const labelOf = (r) => (narrow ? r.short || r.label : r.label);
  const widest = Math.max(...rows.map((r) => ctx.measureText(labelOf(r)).width || labelOf(r).length * 6.5));
  const pad = { l: Math.min(narrow ? 96 : 240, widest + 16), r: narrow ? 84 : 128, t: 30 + keyHeight, b: 44 }, W = Math.max(40, width - pad.l - pad.r), H = height - pad.t - pad.b;
  // One huge miss would squeeze every other row against the left edge, so the scale stops at three times the largest limit or baseline
  // and a miss past it is written at the right edge with an arrow.
  const raw = Math.max(...rows.flatMap((r) => [r.lstm, r.twin, r.baseline, r.limit].filter((v) => v !== null)), 0.5) * 1.12;
  const anchor = Math.max(...rows.flatMap((r) => [r.limit, r.baseline].filter((v) => v !== null)), 0);
  const top = anchor ? Math.min(raw, anchor * 3) : raw;
  const X = (v) => pad.l + Math.min(1, v / top) * W, rowH = H / rows.length;
  ctx.font = "12px system-ui, sans-serif";
  ctx.strokeStyle = COLORS.grid; ctx.lineWidth = 1; ctx.fillStyle = COLORS.muted; ctx.textAlign = "center";
  for (let k = 0; k <= 4; k += 1) { const v = (top * k) / 4, x = X(v); ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + H); ctx.stroke(); ctx.fillText(`${fmt(v, 1)}${u}`, x, height - 26); }
  ctx.fillStyle = COLORS.text; ctx.fillText(`Average miss in ${card.unit === "pts" ? "points" : "percent"}: further left is better`, pad.l + W / 2, height - 6);
  const firstLimit = rows.find((r) => r.limit !== null);
  if (firstLimit) { ctx.fillStyle = COLORS.pass; ctx.textAlign = "left"; ctx.fillText(narrow ? "within limit" : "within the limit", pad.l + 4, pad.t - 10); }
  // The verdict columns carry their own headings, so a tick is never read without knowing whose it is.
  const colLstm = width - pad.r + (narrow ? 22 : 34), colTwin = colLstm + (narrow ? 40 : 56);
  ctx.font = "bold 12px system-ui, sans-serif"; ctx.fillStyle = COLORS.text; ctx.textAlign = "center";
  ctx.fillText("LSTM", colLstm, pad.t - 10); if (twin) ctx.fillText("Twin", colTwin, pad.t - 10);
  ctx.font = "12px system-ui, sans-serif";
  rows.forEach((r, i) => {
    const y = pad.t + i * rowH, mid = y + rowH / 2;
    if (r.limit !== null) {
      ctx.fillStyle = COLORS.best; ctx.fillRect(pad.l, y + 3, X(r.limit) - pad.l, rowH - 6);
      ctx.strokeStyle = COLORS.limit; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(X(r.limit), y + 3); ctx.lineTo(X(r.limit), y + rowH - 3); ctx.stroke();
    }
    ctx.fillStyle = COLORS.text; ctx.textAlign = "right"; ctx.fillText(labelOf(r), pad.l - 8, mid + 4);
    const spread = twin ? rowH * 0.2 : 0;
    if (r.baseline !== null) { ctx.strokeStyle = COLORS.baseline; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.arc(X(r.baseline), mid, 7, 0, 2 * Math.PI); ctx.stroke(); }
    const dot = (v, color, dy, square) => {
      if (v === null) return;
      ctx.fillStyle = color; ctx.beginPath();
      if (square) ctx.rect(X(v) - 5, mid + dy - 5, 10, 10); else ctx.arc(X(v), mid + dy, 5.5, 0, 2 * Math.PI);
      ctx.fill();
      if (v > top) { ctx.fillStyle = COLORS.muted; ctx.textAlign = "right"; ctx.fillText(`${fmt(v, 1)} →`, pad.l + W - 8, mid + dy - 7); }
    };
    dot(r.lstm, COLORS.lstm, -spread, false);
    if (twin) dot(r.twin, COLORS.twin, spread, true);
    const mark = (ok) => (ok === true ? "✓" : ok === false ? "✗" : "–");
    ctx.textAlign = "center"; ctx.font = "bold 15px system-ui, sans-serif";
    ctx.fillStyle = r.lstmPass ? COLORS.pass : COLORS.fail; ctx.fillText(mark(r.lstmPass), colLstm, mid + 4);
    if (twin) { ctx.fillStyle = r.twinPass ? COLORS.pass : r.twinPass === false ? COLORS.fail : COLORS.muted; ctx.fillText(mark(r.twinPass), colTwin, mid + 4); }
    ctx.font = "12px system-ui, sans-serif";
  });
  return true;
}

/** The forecast picker and the totals in one table: a row per forecast, with how many tests the LSTM and the twin passed and whether
    it can be used. The forecast names are buttons; the chart and the numbers below follow the one picked. */
export function scoreTable(data, chosen) {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const keys = (data.accuracy || []).map((a) => a.key);
  const body = keys.map((k) => {
    const { rows } = scoreRows(data, k);
    const lstm = rows.filter((r) => r.lstmPass).length, twinRows = rows.filter((r) => r.twin !== null), twin = twinRows.filter((r) => r.twinPass).length;
    const all = rows.length && lstm === rows.length;
    const count = (n, of) => (of ? `<span class="tag ${n === of ? "ok" : "bad"}">${n === of ? "✓" : "✗"} ${n} of ${of}</span>` : "—");
    const ready = !rows.length ? "Not tested" : all ? '<span class="tag ok">✓ Yes, the LSTM</span>' : '<span class="tag warn">No: the baseline stays</span>';
    return `<tr${k === chosen ? ' class="is-picked"' : ""}><th scope="row"><button type="button" class="linkish" data-key="${esc(k)}" aria-pressed="${k === chosen}">${esc(SERIES_NAMES[k] || k)}</button></th>`
      + `<td>${count(lstm, rows.length)}</td><td>${count(twin, twinRows.length)}</td><td>${ready}</td></tr>`;
  }).join("");
  if (!body) return '<p class="lab-note">Scores appear as each test is done.</p>';
  return `<div class="table-wrap" tabindex="0" role="region" aria-label="Tests passed by each forecast"><table class="score-table"><thead><tr><th scope="col">Forecast (pick one)</th>`
    + `<th scope="col">This model (LSTM): tests passed</th><th scope="col">Hybrid twin: tests passed</th><th scope="col">Can it be used?</th></tr></thead><tbody>${body}</tbody></table></div>`;
}

/** Every test for the picked forecast, in columns: the miss of each model and the baseline, the limit, and each model's result. */
export function detailTable(card) {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const rows = (card && card.rows) || [];
  if (!rows.length) return '<p class="lab-note">No scores for this forecast yet.</p>';
  const u = card.unit === "pts" ? " pts" : "%";
  const v = (x) => (x === null ? "—" : `${fmt(x, 2)}${u}`);
  const verdict = (ok) => (ok === true ? '<span class="tag ok">✓ Pass</span>' : ok === false ? '<span class="tag bad">✗ Fail</span>' : "—");
  const body = rows.map((r) => `<tr><th scope="row">${esc(r.label)}</th><td class="num">${v(r.lstm)}</td><td class="num">${v(r.twin)}</td><td class="num">${v(r.baseline)}</td>`
    + `<td class="num">${v(r.limit)}</td><td>${verdict(r.lstmPass)}</td><td>${verdict(r.twinPass)}</td></tr>`).join("");
  return `<div class="table-wrap" tabindex="0" role="region" aria-label="Every test in numbers"><table class="score-table"><thead><tr><th scope="col">Test</th>`
    + `<th scope="col" class="num">LSTM miss</th><th scope="col" class="num">Twin miss</th><th scope="col" class="num">Baseline miss</th><th scope="col" class="num">Limit</th>`
    + `<th scope="col">LSTM</th><th scope="col">Twin</th></tr></thead><tbody>${body}</tbody></table></div>`
    + '<p class="lab-note">A pass needs a miss within the limit and smaller than the baseline\'s.</p>';
}

/** Which forecasts passed every test, each way: the one line that says whether any model is ready. */
export function scoreSummary(data) {
  const keys = (data.accuracy || []).map((a) => a.key);
  if (!keys.length) return "Scores appear as each test is done.";
  const parts = keys.map((k) => {
    const { rows } = scoreRows(data, k);
    if (!rows.length) return null;
    const lstm = rows.filter((r) => r.lstmPass).length, twinRows = rows.filter((r) => r.twin !== null), twin = twinRows.filter((r) => r.twinPass).length;
    return `${SERIES_NAMES[k] || k}: LSTM ${lstm} of ${rows.length}` + (twinRows.length ? `, twin ${twin} of ${twinRows.length}` : "");
  }).filter(Boolean);
  return parts.length ? `Tests passed. ${parts.join(" · ")}. A forecast can be used only when it passes every test.` : "Scores appear as each test is done.";
}

export const SERIES_NAMES = Object.freeze({ home: "Home values (middle)", rent: "Rent", stock: "Stock returns", home_lower: "Home values (lower)", home_upper: "Home values (upper)" });

/** Testing's live chart: actual held-out values (solid) against the model's one-month predictions (dashed) for the chosen output.
    The shaded gap between them shows where the forecast starts to drift; months arrive output by output as the test runs. */
export function drawHoldout(canvas, chart, key) {
  const { ctx, width, height } = setup(canvas);
  const keys = Object.keys(chart || {});
  if (!keys.length) return empty(ctx, width, height, "Actual and predicted values appear here as the test scores each output.");
  const s = chart[key] || chart[keys[0]];
  const keyHeight = legend(ctx, [{ label: "What really happened", color: COLORS.text }, { label: "Model's one-month guess", color: COLORS.lstm, dash: [6, 4] },
    { label: "Gap between them", color: "rgba(248, 113, 113, 0.5)", kind: "box" }], 58, 2, width - 10);
  const pad = { l: 58, r: 16, t: 12 + keyHeight, b: 34 }, W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  const values = [...s.actual, ...s.predicted].filter(Number.isFinite);
  let lo = Math.min(...values), hi = Math.max(...values);
  if (lo === hi) { lo -= 1; hi += 1; }
  const span = hi - lo; lo -= span * 0.08; hi += span * 0.08;
  const n = s.months.length, X = (i) => pad.l + (n === 1 ? W / 2 : (i / (n - 1)) * W), Y = (v) => pad.t + (1 - (v - lo) / (hi - lo)) * H;
  ctx.strokeStyle = COLORS.grid; ctx.lineWidth = 1; ctx.fillStyle = COLORS.muted; ctx.textAlign = "right";
  for (let k = 0; k <= 4; k += 1) { const v = lo + ((hi - lo) * k) / 4; const y = Y(v); ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(width - pad.r, y); ctx.stroke(); ctx.fillText(fmt(v, 2), pad.l - 6, y + 4); }
  ctx.textAlign = "center";
  const every = Math.max(1, Math.ceil(n / 8));
  for (let i = 0; i < n; i += every) ctx.fillText(s.months[i], X(i), height - 12);
  ctx.fillStyle = "rgba(248, 113, 113, 0.16)";
  for (let i = 0; i < n - 1; i += 1) {
    ctx.beginPath(); ctx.moveTo(X(i), Y(s.actual[i])); ctx.lineTo(X(i + 1), Y(s.actual[i + 1])); ctx.lineTo(X(i + 1), Y(s.predicted[i + 1])); ctx.lineTo(X(i), Y(s.predicted[i])); ctx.closePath(); ctx.fill();
  }
  const line = (vals, color, dash) => { ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.setLineDash(dash); ctx.beginPath(); vals.forEach((v, i) => (i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)))); ctx.stroke(); ctx.setLineDash([]); };
  line(s.actual, COLORS.text, []);
  line(s.predicted, COLORS.lstm, [6, 4]);
  return true;
}

/** The output chips above the chart: one per output already scored, so the chart can switch between them. */
export function holdoutChips(doc, chart, id = "holdoutSeries") {
  const box = doc.getElementById(id); if (!box) return null;
  const keys = Object.keys(chart || {});
  let chosen = box.dataset.chosen && keys.includes(box.dataset.chosen) ? box.dataset.chosen : keys[0] || "";
  const have = [...box.querySelectorAll("button")].map((b) => b.dataset.key).join(",");
  if (have !== keys.join(",")) {
    box.innerHTML = keys.map((k) => `<button type="button" class="chip" data-key="${k}" aria-pressed="${k === chosen}">${SERIES_NAMES[k] || k}</button>`).join("");
  }
  for (const b of box.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.key === chosen));
  box.dataset.chosen = chosen;
  return chosen;
}

/** Training's checking months as the guesses chart wants them: {output: {months, actual, predicted}}. */
export function trainGuesses(trainChart) {
  if (!trainChart || !trainChart.series) return {};
  return Object.fromEntries(Object.entries(trainChart.series).map(([k, s]) => [k, { months: trainChart.months, actual: s.actual, predicted: s.predicted }]));
}

const BASE_LINE_COLORS = Object.freeze(["#22d3ee", "#f472b6", "#fbbf24", "#a78bfa", "#34d399"]);
const LINE_COLORS = [...BASE_LINE_COLORS];
// Each output also has its own line pattern, so the lines can be told apart without color.
const LINE_DASHES = [[], [8, 4], [2, 3], [10, 3, 2, 3], [4, 4]];

/** One line per output: the average miss on the checking months at each charted epoch. Falling lines mean the model is learning. */
export function drawErrors(canvas, points) {
  const { ctx, width, height } = setup(canvas);
  const list = (points || []).filter((p) => p && p.errors);
  if (list.length < 2) { describe(canvas, "Average miss for each output: appears a few epochs into training."); return empty(ctx, width, height, "The average miss for each output appears here a few epochs into training."); }
  const keys = Object.keys(list[0].errors);
  describe(canvas, `Average miss on the checking months for each output, epoch ${list[0].epoch.toLocaleString("en-US")} to ${list.at(-1).epoch.toLocaleString("en-US")}. Now: `
    + keys.map((k) => `${SERIES_NAMES[k] || k} ${fmt(list.at(-1).errors[k], 2)}`).join(", ") + ".");
  // The key sits across the top, like the other charts, so the names never overlap the lines or the epoch labels.
  const keyHeight = legend(ctx, keys.map((k, i) => ({ label: SERIES_NAMES[k] || k, color: LINE_COLORS[i % LINE_COLORS.length], dash: LINE_DASHES[i % LINE_DASHES.length] })), 52, 2, width - 10);
  const pad = { l: 52, r: 16, t: keyHeight + 10, b: 28 }, W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  const values = list.flatMap((p) => keys.map((k) => p.errors[k])).filter(Number.isFinite);
  const hi = Math.max(...values, 0.0001), lo = 0;
  const first = list[0].epoch, last = list.at(-1).epoch;
  const X = (e) => pad.l + (last === first ? 0 : ((e - first) / (last - first)) * W), Y = (v) => pad.t + (1 - (v - lo) / (hi - lo)) * H;
  ctx.strokeStyle = COLORS.grid; ctx.lineWidth = 1; ctx.fillStyle = COLORS.muted; ctx.textAlign = "right";
  for (let k = 0; k <= 4; k += 1) { const v = (hi * k) / 4, y = Y(v); ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(width - pad.r, y); ctx.stroke(); ctx.fillText(fmt(v, 2), pad.l - 6, y + 4); }
  ctx.textAlign = "center"; ctx.fillText(`epoch ${first.toLocaleString("en-US")}`, pad.l + 30, height - 8); ctx.fillText(`epoch ${last.toLocaleString("en-US")}`, width - pad.r - 40, height - 8);
  keys.forEach((k, i) => {
    ctx.strokeStyle = LINE_COLORS[i % LINE_COLORS.length]; ctx.lineWidth = 2; ctx.setLineDash(LINE_DASHES[i % LINE_DASHES.length]); ctx.beginPath();
    let started = false;
    for (const p of list) { const v = p.errors[k]; if (!Number.isFinite(v)) continue; started ? ctx.lineTo(X(p.epoch), Y(v)) : ctx.moveTo(X(p.epoch), Y(v)); started = true; }
    ctx.stroke(); ctx.setLineDash([]);
  });
  return true;
}

/** The chart pickers: one button per chart; only the picked chart shows, and the choice is kept while you move between pages. */
export function initPickers(doc, onChange = () => {}, storage = globalThis.sessionStorage) {
  for (const pick of doc.querySelectorAll?.(".chart-pick") || []) {
    const views = pick.nextElementSibling;
    if (!views) continue;
    const show = (key) => {
      for (const b of pick.querySelectorAll("button[data-view]")) b.setAttribute("aria-pressed", String(b.dataset.view === key));
      for (const panel of views.querySelectorAll(":scope > [data-view]")) panel.hidden = panel.dataset.view !== key;
      try { storage?.setItem(`mm-chart:${pick.id}`, key); } catch { /* storage unavailable */ }
      onChange(key);
    };
    pick.addEventListener("click", (event) => { const b = event.target.closest("button[data-view]"); if (b) show(b.dataset.view); });
    let saved = null;
    try { saved = storage?.getItem(`mm-chart:${pick.id}`); } catch { saved = null; }
    if (saved && pick.querySelector(`button[data-view="${saved}"]`)) show(saved);
  }
  return true;
}

export function architecture(a) {
  const blocks = [
    ["Input", `${a.lookback ?? "?"} months × ${a.features ? a.features : "each series"} (values + present flags)`],
    ["LSTM", `${a.layers ?? "?"} layer${a.layers === 1 ? "" : "s"} × ${a.hidden ?? "?"} units · gates σ, memory tanh`],
    ["Dense", a.dense && a.dense !== "linear" ? `${a.hidden ?? "?"} units · ${a.dense}` : "none (direct)"],
    ["Output", "5 forecasts · linear"]
  ];
  const w = 150, gap = 22, h = 96, total = blocks.length * w + (blocks.length - 1) * gap;
  const parts = blocks.map(([title, text], i) => {
    const x = i * (w + gap);
    const arrow = i < blocks.length - 1 ? `<path d="M${x + w + 3} ${h / 2 + 10} l${gap - 8} 0" class="arch-arrow" marker-end="url(#arrowhead)"/>` : "";
    return `<g><rect x="${x}" y="10" width="${w}" height="${h}" rx="10" class="arch-box arch-${i}"/><text x="${x + w / 2}" y="36" class="arch-title">${title}</text>`
      + `<foreignObject x="${x + 6}" y="40" width="${w - 12}" height="${h - 30}"><div xmlns="http://www.w3.org/1999/xhtml" class="arch-text">${text}</div></foreignObject></g>${arrow}`;
  }).join("");
  const footer = `Backpropagation through time · optimizer ${String(a.optimizer || "adam").toUpperCase()}${a.weights ? ` · ${a.weights.toLocaleString()} weights, ${a.biases.toLocaleString()} biases` : ""}`;
  return `<svg viewBox="-4 0 ${total + 8} 140" role="img" aria-label="Model layout"><defs><marker id="arrowhead" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#22d3ee"/></marker></defs>${parts}`
    + `<text x="${total / 2}" y="132" class="arch-foot">${footer}</text></svg>`;
}

function meter(root, name, fraction, value, color) {
  const fig = root.ownerDocument.querySelector(`[data-meter="${name}"]`); if (!fig) return;
  const ring = fig.querySelector(".value");
  const f = Math.max(0, Math.min(1, Number.isFinite(fraction) ? fraction : 0));
  ring.style.strokeDasharray = `${RING}`; ring.style.strokeDashoffset = `${RING * (1 - f)}`;
  if (color) ring.style.stroke = color;
  fig.querySelector("strong").textContent = value;
}

const esc = (t) => String(t).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
const TEST_NOTE = /^(Model testing|Independent downturn|Test settings|Candidate not eligible|Required prototype)/;

function eventList(items) {
  return items.length
    ? items.map((e) => `<li class="ev-${e.kind}"><span class="ev-epoch">${e.epoch === null || e.epoch === undefined ? "testing" : `epoch ${Number(e.epoch).toLocaleString()}`}</span><span>${esc(e.text)}</span></li>`).join("")
    : "<li>Nothing yet.</li>";
}

// After Clear, only messages that arrive later are shown (Clear marks the last message it saw).
function setLog(doc, id, lines, empty) {
  const el = doc.getElementById(id); if (!el) return;
  if (el.dataset.cleared && !el.dataset.clearedAfter) el.dataset.clearedAfter = lines.at(-1) ?? "";
  let shown = lines;
  if (el.dataset.clearedAfter !== undefined) {
    const at = lines.lastIndexOf(el.dataset.clearedAfter);
    shown = at >= 0 ? lines.slice(at + 1) : lines;
  }
  el.textContent = shown.join("\n") || (el.dataset.cleared ? "Cleared. New messages appear here." : empty);
}

// All five testing stages, always listed: done, running now, or still to come.
const STAGES = ["Score the held-out months and the baseline", "Reproduce the saved forecasts", "Housing downturn test (refits a copy of the model)",
  "Check against current data", "Save the evidence and decide"];
function stageList(data, testing) {
  const now = testing && data.stage ? data.stage.number : 0;
  const finished = !testing && data.tested;
  return STAGES.map((name, i) => {
    const n = i + 1;
    const state = finished || n < now ? "done" : n === now ? "now" : "todo";
    const mark = state === "done" ? "✓" : state === "now" ? "●" : "○";
    const note = state === "now" ? "running now" : state === "done" ? "done" : "waiting";
    return `<li class="stage-${state}"><span class="ev-epoch">${mark} Step ${n} of 5</span><span>${esc(name)} <em>(${note})</em></span></li>`;
  }).join("") + (finished ? `<li class="stage-result ${data.eligible ? "ok" : "bad"}"><span class="ev-epoch">Result</span><span>${esc(data.eligible ? "Tested: can be approved on Test, New models." : (data.reason || "Not eligible."))}</span></li>` : "");
}

function setText(doc, id, text) { const el = doc.getElementById(id); if (el) el.textContent = text; }

export function render(doc, data, hover = null) {
  usePalette(doc);
  const root = doc.getElementById("lab") || doc.getElementById("testLab"); if (!root) return;
  const epochs = data.epochs || [], last = epochs[epochs.length - 1] || {}, first = epochs[0] || {};
  const running = Boolean(data.live && data.live.running);
  // Training and testing can run at once: the testing lab follows the test job, the training lab the training job.
  const label = String((running && data.live.label) || "");
  const testing = running && (Boolean(data.live.test_label) || Boolean(data.stage) || /test/i.test(label) && !/training/i.test(label));
  const trainingNow = running && !/^testing model/i.test(label) && !(data.live.test_label && data.live.test_label === label);
  const saved = data.mode === "model" ? `Model ${data.id.slice(0, 8)} · ${data.state}` : "";
  const pill = doc.getElementById("labPill");
  const afterTraining = running && /^testing model/i.test(label);
  if (pill) { pill.textContent = trainingNow ? "Training" : afterTraining ? "Testing (after training)" : saved ? "Saved model" : "Idle"; pill.dataset.state = trainingNow ? "running" : "idle"; }
  // The job's name is already shown beside the arrows; this line says how far it has got instead of repeating the name.
  const named = (root.querySelector("[data-job-name]")?.textContent || "").trim();
  const progressLine = last.epoch ? `Epoch ${Number(last.epoch).toLocaleString("en-US")}${data.minimum ? ` of at least ${Number(data.minimum).toLocaleString("en-US")}` : ""}` : "Starting…";
  setText(doc, "labJob", saved ? `${saved}${data.stop_reason ? ` · ${data.stop_reason}` : ""}` : trainingNow ? (named === label ? progressLine : label) : "No training is running.");
  const tpill = doc.getElementById("testPill");
  if (tpill) { tpill.textContent = testing ? "Testing" : data.tested ? (data.eligible ? "Passed" : "Not eligible") : saved ? "Not tested" : "Idle"; tpill.dataset.state = testing ? "running" : data.tested && !data.eligible ? "bad" : "idle"; }
  setText(doc, "testJob", testing ? (data.live.test_label || data.live.label) : saved || (data.latest_model ? `No test running. Last test: model ${data.latest_model.slice(0, 8)}` : "No test has run yet. Pick a model on New models and press Test."));
  syncStop(doc, data.live);
  const maximum = data.maximum || last.epoch || 0;
  // With an average of starts, the epochs belong to one start; the caption says which.
  const startLine = [...(data.messages || [])].reverse().find((m) => /^Start \d+ of \d+:/.test(m));
  const startNow = startLine ? /^Start (\d+) of (\d+)/.exec(startLine) : null;
  meter(root, "progress", maximum ? (last.epoch || 0) / maximum : 0, last.epoch ? `${last.epoch.toLocaleString()} / ${maximum.toLocaleString()}${startNow ? ` · start ${startNow[1]} of ${startNow[2]}` : ""}` : "—", COLORS.training);
  const shownJob = ((data.live && data.live.jobs) || []).find((j) => j.id === (data.live.job || data.live.test)) || null;
  const left = shownJob && Number.isFinite(shownJob.eta_seconds) ? shownJob.eta_seconds : null;
  const ran = shownJob ? Number(shownJob.seconds) || 0 : 0;
  const etaParts = left !== null ? /^about (.+) left, done around (.+)$/.exec(etaWords(left)) : null;
  meter(root, "eta", left !== null && ran + left > 0 ? ran / (ran + left) : 0, etaParts ? etaParts[1] : running ? "Working it out…" : "—", COLORS.alpha);
  const etaCaption = root.ownerDocument.querySelector('[data-meter="eta"] figcaption span');
  if (etaCaption) etaCaption.firstChild.textContent = etaParts ? `Time left · done ${etaParts[2]}` : "Time left";
  meter(root, "alpha", last.alpha ? (Math.log10(last.alpha) + 6) / 4 : 0, fmt(last.alpha, 6), COLORS.alpha);
  const improve = (key) => (first[key] && last[key] ? 1 - last[key] / first[key] : 0);
  meter(root, "training", improve("training_loss"), fmt(last.training_loss, 5), COLORS.training);
  meter(root, "validation", improve("validation_loss"), fmt(last.validation_loss, 5), COLORS.validation);
  const best = (data.ranges || []).reduce((b, r) => (!b || r.average < b.average ? r : b), null);
  meter(root, "best", best && first.validation_loss ? 1 - best.average / first.validation_loss : 0, best ? `${fmt(best.average, 5)} @ ${best.first}–${best.last}` : "—", COLORS.bestLine);
  const stage = data.stage ? data.stage.number : data.tested ? 5 : 0;
  meter(root, "stage", stage / 5, data.stage ? `${stage} / 5` : data.tested ? (data.eligible ? "Passed" : "Not eligible") : "—", data.tested && !data.eligible ? COLORS.fail : COLORS.pass);
  const accuracy = data.accuracy || [];
  const tested = accuracy.filter((a) => a.lstm !== null && a.lstm !== undefined);
  const using = accuracy.filter((a) => a.method && a.method !== "none").length;
  const ai = accuracy.filter((a) => a.method === "lstm").length;
  meter(root, "passing", tested.length ? using / accuracy.length : 0, tested.length ? `${using} / ${accuracy.length}` : "—", using ? (ai === using ? COLORS.pass : COLORS.warn) : COLORS.fail);
  meter(root, "lstm", tested.length ? ai / accuracy.length : 0, tested.length ? `${ai} / ${accuracy.length}` : "—", ai ? COLORS.pass : COLORS.fail);
  for (const key of ["home", "rent", "stock"]) {
    const a = accuracy.find((x) => x.key === key);
    const err = a && (a.method === "statistical" ? a.baseline : a.lstm);
    const allow = a && (a.allowance || a.limit);
    const color = !a || !a.method || a.method === "none" ? COLORS.fail : a.method === "lstm" ? COLORS.pass : COLORS.warn;
    const unit = a && a.unit === "pts" ? " pts" : "%";
    const label = err !== null && err !== undefined ? `${fmt(err, 2)}${unit}${allow ? ` (limit ${fmt(allow, 2)}${unit})` : ""}${a.method === "statistical" ? " · baseline" : ""}` : "—";
    meter(root, key, err !== null && err !== undefined && allow ? err / allow : 0, label, color);
  }
  if (doc.getElementById("lossChart")) drawLoss(doc.getElementById("lossChart"), data, hover);
  if (doc.getElementById("rangeChart")) drawRanges(doc.getElementById("rangeChart"), data);
  const twinIn = (kind) => ((data.twin_periods || []).find((p) => p.kind === kind) || { series: {} }).series;
  const withTwin = (rows, kind) => rows.map((r) => ({ ...r, twin: (twinIn(kind)[r.key] || {}).twin }));
  if (doc.getElementById("accuracyChart")) drawBars(doc.getElementById("accuracyChart"), withTwin(accuracy, "holdout"), "Accuracy appears when a model has been tested.");
  const score = doc.getElementById("scoreChart");
  if (score) {
    const box = doc.getElementById("scoreSeries");
    const keys = accuracy.map((a) => a.key);
    const chosen = box && keys.includes(box.dataset.chosen) ? box.dataset.chosen : keys[0] || "";
    if (box) { box.dataset.chosen = chosen; box.innerHTML = scoreTable(data, chosen); }
    const name = SERIES_NAMES[chosen] || chosen || "This forecast";
    const card = scoreRows(data, chosen);
    if (!score.closest("[hidden]")) drawScorecard(score, card, name);
    setText(doc, "scoreTitle", chosen ? `${name}: how far off each model was, test by test` : "Scorecard");
    setText(doc, "detailTitle", chosen ? `${name}: every test in numbers` : "Every test in numbers");
    const detail = doc.getElementById("detailTable"); if (detail) detail.innerHTML = detailTable(card);
    const now = (data.refits || []).at(-1), twinNow = (data.twin_refits || []).at(-1);
    const epochOf = (run) => (run && run.points && run.points.length ? `epoch ${Number(run.points.at(-1)[0]).toLocaleString("en-US")} of ${Number(run.total || 0).toLocaleString("en-US")}` : "");
    setText(doc, "scoreNow", testing && now ? `Retraining now: ${now.label}, this model at ${epochOf(now)}${twinNow ? `, the twin at ${epochOf(twinNow)}` : ""}. Its row appears when it is scored.` : "");
  }
  const holdout = doc.getElementById("holdoutChart");
  if (holdout) {
    const chosen = holdoutChips(doc, data.test_chart);
    drawHoldout(holdout, data.test_chart, chosen);
    const s = (data.test_chart || {})[chosen];
    const gap = s ? s.actual.map((v, i) => Math.abs(v - s.predicted[i])) : [];
    setText(doc, "holdoutNote", s ? `${SERIES_NAMES[chosen] || chosen}: ${s.months.length} held-out months, ${s.months[0]} to ${s.months.at(-1)}. Largest gap ${fmt(Math.max(...gap), 2)} points in ${s.months[gap.indexOf(Math.max(...gap))]}.` : "Solid: actual held-out values. Dashed: the model's one-month predictions. Shaded: the gap between them.");
  }
  // A test that stopped with an error says so at the top, instead of leaving the last saved scores on show as if they were new.
  const problemBox = doc.getElementById("testProblem");
  if (problemBox) {
    const lines = data.test_messages || [];
    const start = lines.map((l) => l.startsWith("Model testing started")).lastIndexOf(true);
    const failed = lines.slice(Math.max(0, start)).find((l) => l.startsWith("Job failed"));
    problemBox.hidden = !failed;
    if (failed) problemBox.textContent = `The last test stopped early: ${failed.replace(/^Job failed:\s*/, "")}. The scores shown are from the test before. Select Messages for the details.`;
  }
  const guess = doc.getElementById("trainGuessChart");
  if (guess && !guess.closest("[hidden]")) {
    const g = trainGuesses(data.train_chart);
    const chosen = holdoutChips(doc, g, "trainSeries");
    drawHoldout(guess, g, chosen);
    if (data.train_chart) setText(doc, "trainGuessNote", `${SERIES_NAMES[chosen] || chosen}: the model's guesses at epoch ${data.train_chart.epoch.toLocaleString("en-US")} for ${data.train_chart.months.length} checking months, against what really happened (change in %).`);
  }
  const twinChart = doc.getElementById("twinTrainChart");
  // The twin's loss is drawn exactly like the model's chart above it: loss, checking loss, alpha and its best range.
  if (twinChart && !twinChart.closest("[hidden]")) {
    const loss = data.twin_loss || {};
    if ((loss.epochs || []).length) drawLoss(twinChart, { ...loss, minimum: data.minimum }, null);
    else drawTwin(twinChart, data.twin_training || {});
  }
  const twinBox = doc.getElementById("twinTable");
  if (twinBox) twinBox.innerHTML = twinTable(data.twin || [], data.twin_model);
  const errs = doc.getElementById("trainErrorChart");
  if (errs && !errs.closest("[hidden]")) drawErrors(errs, data.train_errors);
  if (doc.getElementById("downturnChart")) drawBars(doc.getElementById("downturnChart"), withTwin((data.downturn || []).filter((d) => d.covered).map((d) => ({ ...d, unit: "%" })), "downturn"), "No downturn results yet.");
  const refit = doc.getElementById("refitChart");
  if (refit && !refit.closest("[hidden]")) drawRefit(refit, data.refits || []);
  const twinRefit = doc.getElementById("twinRefitChart");
  if (twinRefit && !twinRefit.closest("[hidden]")) drawRefit(twinRefit, data.twin_refits || [], "The twin's retraining appears here when it starts.");
  const current = (data.refits || []).at(-1);
  if (current) setText(doc, "refitNote", `${current.label}: epoch ${(current.points.at(-1)?.[0] || 0).toLocaleString("en-US")} of ${Number(current.total || 0).toLocaleString("en-US")}. Solid line: training loss; dashed line: checking loss (log scale).`);
  const periods = doc.getElementById("periodTable");
  if (periods) periods.innerHTML = periodTable(data.periods || [], data.twin_periods || []);
  const note = doc.getElementById("downturnNote");
  if (note && data.downturn_period && data.downturn_period[0]) note.textContent = `${data.downturn_period[0]} to ${data.downturn_period[1]}: a real housing decline the model never saw. The LSTM must not miss by much more than the baseline.`;
  const arch = doc.getElementById("architecture"); if (arch) arch.innerHTML = architecture(data.architecture || {});
  const isTest = (e) => e.kind === "stage" || (e.kind === "note" && TEST_NOTE.test(e.text));
  // Training events first, then the newest 60: a long test sends many stage lines that must not push the alpha changes out.
  const trained = (data.events || []).filter((e) => !isTest(e)).slice(-60).reverse();
  const trainList = doc.getElementById("trainEvents"); if (trainList) trainList.innerHTML = eventList(trained);
  const testList = doc.getElementById("labEvents"); if (testList) testList.innerHTML = stageList(data, testing);
  setLog(doc, "labLog", data.messages || [], saved ? `Saved model. ${data.reason || ""}` : "Waiting…");
  setLog(doc, "testLog", data.test_messages || [], saved ? (data.tested ? `Tested. ${data.reason || ""}` : "This model has not been tested yet. Select Test selected model.") : "Waiting…");
}

/** The copy being retrained in testing step 3 (downturn, then each earlier period): its training and checking loss so far, log scale. */
export function drawRefit(canvas, refits, waiting = "The retraining chart appears when testing reaches step 3.") {
  const { ctx, width, height } = setup(canvas);
  const run = refits.at(-1);
  if (!run || !run.points.length) { describe(canvas, "Retraining chart: " + waiting); return empty(ctx, width, height, waiting); }
  const at = run.points.at(-1);
  describe(canvas, `${run.label}: epoch ${at[0].toLocaleString("en-US")} of ${Math.max(run.total || 1, at[0]).toLocaleString("en-US")}. Training loss ${fmt(at[1], 4)} (solid), checking loss ${fmt(at[2], 4)} (dashed).`);
  const keyHeight = legend(ctx, [{ label: `${run.label}: training loss`, color: COLORS.training }, { label: "Checking loss", color: COLORS.validation, dash: [6, 4] }], 58, 2, width - 10);
  const pad = { l: 58, r: 16, t: 12 + keyHeight, b: 30 }, W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  // A copy that blows up for a moment (a checking loss in the millions) would flatten every other line, so the scale stops at 20 times the
  // middle value and anything above it is drawn along the top edge.
  const values = run.points.flatMap((p) => [p[1], p[2]]).filter((v) => Number.isFinite(v) && v > 0).sort((a, b) => a - b);
  const middle = values.length ? values[Math.floor(values.length / 2)] : 1;
  const [lo, rawHi] = logRange(values);
  const hi = Math.min(rawHi, middle * 20);
  const total = Math.max(run.total || 1, run.points.at(-1)[0]);
  const X = (e) => pad.l + (e / total) * W, Y = (v) => pad.t + (1 - (Math.log10(Math.min(Math.max(v, lo), hi)) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo) || 1)) * H;
  ctx.strokeStyle = COLORS.grid; ctx.fillStyle = COLORS.muted; ctx.textAlign = "right";
  for (let k = 0; k <= 3; k += 1) { const v = 10 ** (Math.log10(lo) + ((Math.log10(hi) - Math.log10(lo)) * k) / 3); const y = Y(v); ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(width - pad.r, y); ctx.stroke(); ctx.fillText(fmt(v, 3), pad.l - 6, y + 4); }
  ctx.textAlign = "center"; ctx.fillText(`epoch ${total.toLocaleString("en-US")}`, width - pad.r - 30, height - 10); ctx.fillText("0", pad.l, height - 10);
  for (const [i, color, dash] of [[1, COLORS.training, []], [2, COLORS.validation, [6, 4]]]) {
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.setLineDash(dash); ctx.beginPath();
    run.points.filter((p) => Number.isFinite(p[i]) && p[i] > 0).forEach((p, n) => (n ? ctx.lineTo(X(p[0]), Y(p[i])) : ctx.moveTo(X(p[0]), Y(p[i]))));
    ctx.stroke();
  }
  ctx.setLineDash([]);
  return true;
}

/** Earlier periods as each is scored: every forecast's LSTM and baseline average miss against the limit, and whether each passed (NFR-MOD-03). */
export function periodTable(periods, twinPeriods = []) {
  if (!periods.length) return '<p class="lab-note">No earlier periods scored yet. They are scored one at a time in testing step 3.</p>';
  const esc = (v) => String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const keys = periods[0].series.map((s) => s.key);
  const names = Object.fromEntries(periods[0].series.map((s) => [s.key, s.name]));
  const head = `<tr><th scope="col">Period</th>${keys.map((k) => `<th scope="col">${esc(names[k])}</th>`).join("")}</tr>`;
  const rows = periods.map((p) => `<tr><td>${esc(p.first)} to ${esc(p.last)}</td>${keys.map((k) => {
    const s = p.series.find((x) => x.key === k);
    if (!s || s.lstm === null || s.baseline === null) return "<td>—</td>";
    const u = s.unit === "pts" ? " pts" : "%";
    const limit = Number.isFinite(s.limit) ? s.limit : null;
    const lstmPass = s.better && (limit === null || s.lstm <= limit), basePass = limit === null || s.baseline <= limit;
    const verdict = lstmPass ? ["ok", "LSTM passes"] : basePass ? ["warn", "Baseline passes"] : ["bad", "Neither passes"];
    const tw = ((twinPeriods.find((t) => t.first === p.first) || { series: {} }).series[k]) || null;
    const twinLine = tw && Number.isFinite(tw.twin) ? `<br><small>Hybrid twin ${fmt(tw.twin, 2)}${u} <span class="tag ${tw.passed ? "ok" : "bad"}">${tw.passed ? "Passes" : "Fails"}</span></small>` : "";
    return `<td>${fmt(s.lstm, 2)}${u} vs ${fmt(s.baseline, 2)}${u}${limit === null ? "" : ` (limit ${fmt(limit, 1)}${u})`} <span class="tag ${verdict[0]}">${verdict[1]}</span>${twinLine}</td>`;
  }).join("")}</tr>`).join("");
  const passes = (s) => s && s.better && (!Number.isFinite(s.limit) || s.lstm <= s.limit);
  const wins = keys.map((k) => periods.filter((p) => passes(p.series.find((x) => x.key === k))).length);
  const total = `<tr><td><strong>LSTM passed in</strong></td>${wins.map((w) => `<td>${w} of ${periods.length}${w === periods.length ? "" : " (must be all)"}</td>`).join("")}</tr>`;
  const twinWins = keys.map((k) => periods.filter((p) => (((twinPeriods.find((t) => t.first === p.first) || { series: {} }).series[k]) || {}).passed).length);
  const twinTotal = twinPeriods.length ? `<tr><td><strong>Hybrid twin passed in</strong></td>${twinWins.map((w) => `<td>${w} of ${periods.length}</td>`).join("")}</tr>` : "";
  const left = periods[0].of && periods.length < periods[0].of ? `<p class="lab-note">${periods.length} of ${periods[0].of} periods scored; the rest follow.</p>` : "";
  return `${left}<div class="table-wrap" tabindex="0" role="region" aria-label="Earlier periods"><table><thead>${head}</thead><tbody>${rows}${total}${twinTotal}</tbody></table></div>`;
}

/** The hybrid twin's training: for each forecast, training loss (solid) and checking loss (dashed) by epoch, log scale. */
export function drawTwin(canvas, training) {
  const { ctx, width, height } = setup(canvas);
  const keys = Object.keys(training).filter((k) => (training[k] || []).length);
  if (!keys.length) { describe(canvas, "Hybrid twin training: none yet."); return empty(ctx, width, height, "The hybrid twin trains at the same time as the model, from the same seed and starting weights. Its loss appears here."); }
  const values = keys.flatMap((k) => training[k].flatMap((p) => [p[2], p[3]])).filter((v) => Number.isFinite(v) && v > 0);
  if (!values.length) { describe(canvas, "Hybrid twin training: no losses recorded."); return empty(ctx, width, height, "No losses recorded for the hybrid twin."); }
  const [lo, hi] = logRange(values);
  const most = Math.max(...keys.map((k) => training[k].length), 1);
  const keyItems = [...keys.map((k, i) => ({ label: SERIES_NAMES[k] || k, color: LINE_COLORS[i % LINE_COLORS.length], kind: "box" })),
    { label: "Training loss", color: COLORS.text }, { label: "Checking loss", color: COLORS.text, dash: [6, 4] }, { label: "Switch to fine-tuning", color: COLORS.muted, dash: [2, 3] }];
  const keyHeight = legend(ctx, keyItems, 58, 2, width - 10);
  const pad = { l: 58, r: 16, t: 12 + keyHeight, b: 40 }, W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  const X = (n) => pad.l + (most <= 1 ? 0 : ((n - 1) / (most - 1)) * W);
  const Y = (v) => pad.t + H - ((Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo) || 1)) * H;
  ctx.strokeStyle = COLORS.grid; ctx.lineWidth = 1; ctx.fillStyle = COLORS.muted; ctx.textAlign = "right";
  for (let k = 0; k <= 4; k += 1) { const v = Math.pow(10, Math.log10(lo) + (k / 4) * (Math.log10(hi) - Math.log10(lo))), y = Y(v); ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(width - pad.r, y); ctx.stroke(); ctx.fillText(fmt(v, 3), pad.l - 6, y + 4); }
  ctx.textAlign = "center"; ctx.fillText("epoch 1", pad.l + 24, height - 22); ctx.fillText(`epoch ${most}`, width - pad.r - 30, height - 22); ctx.fillText("Epoch", pad.l + W / 2, height - 6);
  keys.forEach((k, i) => {
    const points = training[k], color = LINE_COLORS[i % LINE_COLORS.length];
    for (const [column, dash] of [[2, []], [3, [6, 4]]]) {
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.setLineDash(dash); ctx.beginPath();
      let started = false;
      for (const p of points) { const v = p[column]; if (!Number.isFinite(v) || v <= 0) { started = false; continue; } started ? ctx.lineTo(X(p[0]), Y(v)) : ctx.moveTo(X(p[0]), Y(v)); started = true; }
      ctx.stroke();
    }
    const switchAt = points.find((p, j) => j > 0 && p[1] !== points[j - 1][1]);
    if (switchAt) { ctx.setLineDash([2, 3]); ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(X(switchAt[0]), pad.t); ctx.lineTo(X(switchAt[0]), pad.t + H); ctx.stroke(); }
    ctx.setLineDash([]);
  });
  const lastCheck = (k) => (training[k].filter((p) => Number.isFinite(p[3])).at(-1) || [])[3];
  describe(canvas, "Hybrid twin training loss and checking loss by epoch, log scale. Last checking loss: " + keys.map((k) => `${SERIES_NAMES[k] || k} ${fmt(lastCheck(k), 4)}`).join(", ") + ".");
  return true;
}

/** The model beside its hybrid twin: forecasts passing every period, and the average 12-month miss each way. */
export function twinTable(rows, model) {
  if (!rows.length) return '<p class="lab-note">The hybrid twin is tested at the same time as the model. Its result shows in each chart and table above as each period finishes; the totals come when both tests are done.</p>';
  const esc = (v) => String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const num = (v, u) => (Number.isFinite(v) ? `${fmt(v, 2)}${u === "pts" ? " pts" : "%"}` : "—");
  const body = rows.map((r) => {
    const smaller = Number.isFinite(r.twin_mean) && Number.isFinite(r.model_mean) ? (r.twin_mean < r.model_mean ? '<span class="tag ok">Hybrid twin</span>' : '<span class="tag neutral">This model</span>') : "—";
    return `<tr><td>${esc(r.name)}</td><td>${r.model_passed ?? 0} of ${r.periods ?? 0}</td><td>${r.twin_passed ?? 0} of ${r.periods ?? 0}</td><td>${num(r.model_mean, r.unit)}</td><td>${num(r.twin_mean, r.unit)}</td><td>${smaller}</td></tr>`;
  }).join("");
  const link = model && /^[0-9a-f]{32}$/.test(model) ? `<p class="lab-note"><a href="/admin/models/${model}/evidence#twin">Every period on Score check</a></p>` : "";
  return `<div class="table-wrap" tabindex="0" role="region" aria-label="Model and hybrid twin"><table><thead><tr><th scope="col">Forecast</th><th scope="col">This model passed</th><th scope="col">Hybrid twin passed</th><th scope="col">This model average miss</th><th scope="col">Hybrid twin average miss</th><th scope="col">Smaller average miss</th></tr></thead><tbody>${body}</tbody></table></div>${link}`;
}

/** What is running, by kind, and which of this page's kind is on screen: "2 running: 2 tests · showing test 1 of 2". */
export function jobMixText(live, kind) {
  const jobs = (live && live.jobs) || [], queue = (live && live.queue) || [];
  const kindOf = (j) => (j.phase === "testing" || /^testing model/i.test(j.title || "") ? "test" : j.phase === "data" ? "data" : "training");
  const counts = { training: 0, test: 0, data: 0 };
  for (const j of jobs) counts[kindOf(j)] += 1;
  const names = { training: ["training", "trainings"], test: ["test", "tests"], data: ["data update", "data updates"] };
  const parts = Object.entries(counts).filter(([, n]) => n).map(([k, n]) => `${n} ${names[k][n === 1 ? 0 : 1]}`);
  const waiting = queue.length ? ` · ${queue.length} waiting` : "";
  if (!jobs.length) return queue.length ? `${queue.length} waiting` : "Nothing running";
  const mine = (kind === "test" ? live.tests : live.trainings) || [];
  const at = mine.findIndex((j) => j.id === (kind === "test" ? live.test : live.job));
  const showing = mine.length > 1 && at >= 0 ? ` · showing ${kind === "test" ? "test" : "training"} ${at + 1} of ${mine.length}` : "";
  return `${jobs.length} running: ${parts.join(", ")}${waiting}${showing}`;
}

/** Stop training and Stop testing work only while that kind of job runs; otherwise they are off, with the reason under them. */
export function syncStop(doc, live) {
  const state = (live && live.stop) || {};
  // Stop, Pause and Continue act on the job shown in the Show list, not just the newest one.
  const shown = { train: live && live.job, test: live && live.test };
  for (const box of doc.querySelectorAll("[data-stop]")) {
    for (const input of box.querySelectorAll?.("input[name=job]") || []) input.value = shown[box.dataset.stop] || `kind:${box.dataset.stop}`;
  }
  // Pause and Continue: on only while there is something to pause or continue.
  for (const form of doc.querySelectorAll("[data-hold]")) {
    const button = form.querySelector("button"), why = form.querySelector(".why");
    if (button) button.disabled = !state[form.dataset.hold];
    if (why && button) why.hidden = !button.disabled;
  }
  for (const box of doc.querySelectorAll("[data-stop]")) {
    const kind = box.dataset.stop, button = box.querySelector("button"), form = box.querySelector("form");
    if (!button || !form) continue;
    const can = Boolean(state[kind]);
    let why = box.querySelector(".why");
    button.disabled = !can;
    if (can) { button.removeAttribute("aria-describedby"); if (why) why.hidden = true; continue; }
    if (!why) { why = doc.createElement("p"); why.className = "why"; why.id = `why-stop-${kind}`; form.append(why); }
    why.hidden = false; why.textContent = state[`${kind}_reason`] || (kind === "train" ? "No training is running." : "No test is running.");
    button.setAttribute("aria-describedby", why.id);
  }
}

/** "about 2 h 10 min left, done around 3:40 PM", with the day when it is not today; empty until the server has an estimate. */
export function etaWords(seconds, now = new Date()) {
  if (!Number.isFinite(seconds) || seconds < 0) return "";
  const mins = Math.max(1, Math.round(seconds / 60));
  const left = mins >= 60 ? `${Math.floor(mins / 60)} h${mins % 60 ? ` ${mins % 60} min` : ""}` : `${mins} min`;
  const at = new Date(now.getTime() + seconds * 1000);
  const day = at.toDateString() === now.toDateString() ? "" : `${at.toLocaleDateString("en-US", { weekday: "short" })} `;
  return `about ${left} left, done around ${day}${at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`;
}

/** Live server RAM against the ceiling, the slots in use, and each running or waiting job. */
export function renderMemory(doc, live) {
  const box = doc.getElementById("memoryMeter"); const ram = live && live.ram;
  if (!box || !ram) return false;
  const pct = Number(ram.percent) || 0;
  box.classList.remove("ok", "warn", "bad");
  box.classList.add(pct >= ram.ceiling ? "bad" : pct >= ram.pause_at ? "warn" : "ok");
  const fill = doc.getElementById("memoryFill"); if (fill) fill.style.width = `${Math.min(100, pct)}%`;
  setText(doc, "memoryText", `${Math.round(pct)}% in use (${Number(ram.used_mb || 0).toLocaleString("en-US")} of ${Number(ram.total_mb || 0).toLocaleString("en-US")} MB)`);
  setText(doc, "memorySlots", `${ram.in_use} of ${ram.slots} job slot${ram.slots === 1 ? "" : "s"} in use`);
  const list = doc.getElementById("memoryJobs");
  if (list) {
    const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
    const rows = (live.jobs || []).map((j) => `<li>${esc(j.title)}${j.state !== "running" ? ` · ${esc(j.state)} for memory` : ""}${j.mb ? ` · ${Number(j.mb).toLocaleString("en-US")} MB` : ""}${etaWords(j.eta_seconds) ? ` · ${etaWords(j.eta_seconds)}` : ""}</li>`)
      .concat((live.queue || []).map((q) => `<li>Waiting #${q.position}: ${esc(q.label)} · ${esc(q.reason)}</li>`));
    list.innerHTML = rows.join("");
  }
  return true;
}

/** The dropdown: what is running now (trainings on Train, tests on Test), then saved models on Train; the graph follows the one picked. */
export function renderJobPick(doc, live, kind) {
  const pick = doc.querySelector?.("[data-job-select]"); if (!pick) return false;
  const list = (live && (kind === "test" ? live.tests : live.trainings)) || [];
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // Saved models come from the page once and are kept below the running ones.
  if (pick.savedHtml === undefined) { const m = /<optgroup[^>]*data-saved[\s\S]*<\/optgroup>/.exec(pick.innerHTML || ""); pick.savedHtml = m ? m[0] : ""; }
  const before = pick.value || "";
  const shown = (live && (kind === "test" ? live.test : live.job)) || "";
  const keep = before.startsWith("model:");
  const running = list.length
    ? list.map((j, i) => `<option value="${esc(j.id)}"${!keep && j.id === shown ? " selected" : ""}>${list.length > 1 ? `${i + 1}. ` : ""}${esc(j.title)}</option>`).join("")
    : `<option value="">${kind === "test" ? "Last test" : "Last training"}</option>`;
  // A saved model that a running job is training or testing is that job: list it once, as the running one (its twin shows on the same charts).
  const busy = new Set(list.map((j) => j.model).filter(Boolean));
  const saved = busy.size ? pick.savedHtml.replace(/<option value="model:([0-9a-f]+)"[^>]*>[^<]*<\/option>/g, (whole, id) => (busy.has(id) ? "" : whole)) : pick.savedHtml;
  const keepSaved = /<option/.test(saved) ? saved : "";
  const html = keepSaved ? `<optgroup label="Running now">${running}</optgroup>${keepSaved}` : running;
  if (pick.innerHTML !== html) { pick.innerHTML = html; if (keep) pick.value = before; if (keep && !pick.value && pick.options.length) pick.value = pick.options[0].value; }
  pick.disabled = list.length < 2 && !keepSaved;
  const choices = [...(pick.options || [])].filter((o) => !o.disabled);
  return list.length;
}

/** When the training on screen moves on to testing its new model, open the Test page on that test (once per test in this tab).
    A saved model picked with the arrows stays on screen. Returns true when it moved. */
export function followTest(doc, live, pick) {
  const id = live && live.shown_testing;
  if (!id || (pick && String(pick.value || "").startsWith("model:"))) return false;
  const key = `mm-admin-followed-${id}`;
  try { if (globalThis.sessionStorage?.getItem(key)) return false; globalThis.sessionStorage?.setItem(key, "1"); } catch { return false; }
  const link = doc.createElement("a");
  link.href = `/admin/testing?test=${encodeURIComponent(id)}#test-model`;
  link.hidden = true;
  doc.body.appendChild(link);
  link.click();
  return true;
}

/** True when a test that was running has just finished, so the Test page's results table is out of date. */
export function testFinished(before, now) {
  const count = (live) => (live && Array.isArray(live.tests) ? live.tests.length : 0);
  return Boolean(before) && count(before) > 0 && count(now) < count(before);
}

/** Reload the page in place (same scroll spot) so the results table shows the new result. */
function refreshInPlace(doc, win = globalThis) {
  const panes = [doc.getElementById("main"), doc.scrollingElement].filter(Boolean);
  const page = win.mmAdminPage || win.location;  // on GitHub Pages: the admin screen shown inside the Pages admin page
  try { win.sessionStorage?.setItem("mm-admin-place", JSON.stringify({ path: page.pathname + page.search, tops: panes.map((p) => p.scrollTop) })); } catch { /* storage unavailable */ }
  page.reload();
}

export function start(doc = document, fetcher = fetch, schedule = setTimeout) {
  const root = doc.getElementById("lab") || doc.getElementById("testLab"); if (!root) return false;
  if (!root.dataset.url) root.dataset.url = "/admin/training/data";
  const kind = root.id === "testLab" ? "test" : "train";
  const pick = doc.querySelector("[data-job-select]");
  let latest = null, hover = null, timer = null, requestNumber = 0;
  // Watch on the job bar opens this page for one run (?job= or ?test=): show that run until another is picked.
  // The job picked in the Show list is remembered in this tab, so a refresh keeps showing it while it runs (the newest shows once it ends).
  const remember = `mm-admin-show-${kind}`;
  let stored = "";
  try { stored = globalThis.sessionStorage?.getItem(remember) || ""; } catch { /* storage unavailable */ }
  const wanted = new URLSearchParams((globalThis.mmAdminPage || globalThis.location)?.search ?? "").get(kind === "test" ? "test" : "job") || stored;
  const tick = async () => {
    const request = ++requestNumber;
    const chosen = (pick && pick.value) || wanted;
    // "model:<id>" shows a saved model; anything else is a running job.
    const query = chosen.startsWith("model:") ? `?model=${encodeURIComponent(chosen.slice(6))}` : chosen ? `?${kind === "test" ? "test" : "job"}=${encodeURIComponent(chosen)}` : "";
    try {
      const response = await fetcher(`${root.dataset.url}${query}`, { credentials: "same-origin", cache: "no-store" });
      if (response.ok) {
        const received = await response.json();
        if (request !== requestNumber) return;
        if (kind === "test" && testFinished(latest && latest.live, received.live)) return refreshInPlace(doc);
        latest = received;
        if (kind === "train" && followTest(doc, latest.live, pick)) return;
        render(doc, latest, hover);
        renderMemory(doc, latest.live);
        renderJobPick(doc, latest.live, kind);
        announce();
      }
    } catch { /* keep the last picture if the connection drops */ }
    if (request !== requestNumber) return;
    timer = schedule(tick, latest && latest.live && latest.live.running ? 2000 : 10000);
  };
  // The arrows under the header (the job bar) move through the hidden list, one step each way, wrapping around.
  if (pick) {
    const choices = () => [...pick.options].filter((o) => !o.disabled);
    doc.mmPageSteps = {
      total: () => choices().length,
      where: () => { const c = choices(); return c.length > 1 ? `${Math.max(0, c.findIndex((o) => o.value === pick.value)) + 1} of ${c.length}` : ""; },
      name: () => { const o = pick.options[pick.selectedIndex]; return o ? o.textContent.replace(/^\d+\. /, "") : ""; },
      step: (move) => {
        const c = choices();
        if (c.length < 2) return;
        const at = Math.max(0, c.findIndex((o) => o.value === pick.value));
        pick.value = c[(at + move + c.length) % c.length].value;
        pick.dispatchEvent(new (doc.defaultView?.Event || Event)("change"));
      },
    };
  }
  const announce = () => {
    const name = doc.querySelector?.("[data-job-name]"); if (name && doc.mmPageSteps) name.textContent = doc.mmPageSteps.name();
    // The arrows beside the name step through the same list as the arrows under the header, and the line under it says what is running.
    const arrows = doc.querySelector?.("[data-job-arrows]");
    if (arrows && doc.mmPageSteps) { arrows.hidden = doc.mmPageSteps.total() < 2; const where = arrows.querySelector("[data-job-where]"); if (where) where.textContent = doc.mmPageSteps.where(); }
    const mix = doc.querySelector?.("[data-job-mix]");
    if (mix) mix.textContent = latest && latest.live ? jobMixText(latest.live, kind) : "";
    doc.dispatchEvent?.(new (doc.defaultView?.Event || Event)("pagesteps"));
  };
  for (const button of doc.querySelectorAll?.("[data-job-move]") || []) {
    button.addEventListener("click", () => { if (doc.mmPageSteps) { doc.mmPageSteps.step(Number(button.dataset.jobMove) || 1); announce(); } });
  }
  if (pick) pick.addEventListener("change", () => {
    try { globalThis.sessionStorage?.setItem(remember, pick.value); } catch { /* storage unavailable */ }
    if (timer) clearTimeout(timer); tick();
  });
  for (const id of ["holdoutSeries", "trainSeries", "scoreSeries"]) {
    const chips = doc.getElementById(id);
    if (chips) chips.addEventListener("click", (event) => { const b = event.target.closest("button[data-key]"); if (!b) return; chips.dataset.chosen = b.dataset.key; if (latest) render(doc, latest, hover); });
  }
  // A picked chart is drawn as soon as it shows; hidden charts have no size to draw in.
  initPickers(doc, () => { if (latest) render(doc, latest, hover); });
  const canvas = doc.getElementById("lossChart");
  if (canvas) canvas.addEventListener("mousemove", (e) => { hover = e.offsetX; if (latest) drawLoss(canvas, latest, hover); });
  if (canvas) canvas.addEventListener("mouseleave", () => { hover = null; if (latest) drawLoss(canvas, latest, null); });
  globalThis.addEventListener?.("resize", () => latest && render(doc, latest, hover));
  // Charts in a tab that was hidden have no size; draw them when their tab opens.
  doc.addEventListener?.("click", (event) => { if (event.target.closest?.('[role="tab"]') && latest) setTimeout(() => render(doc, latest, hover), 0); });
  doc.addEventListener?.("themechange", () => latest && render(doc, latest, hover));
  tick();
  return true;
}

if (typeof document !== "undefined") start();
