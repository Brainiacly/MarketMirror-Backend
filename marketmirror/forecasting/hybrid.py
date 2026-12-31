# /marketmirror/forecasting/hybrid.py
"""The hybrid twin: every tested model is also trained the hybrid way and scored beside it. Admin only and never published.

The hybrid is the plan written up on December 30, 2026: a damped-trend formula carries the steady part of each forecast, and a small LSTM
learns only the formula's misses. The home-value LSTM first learns from the metro areas whose FHFA house price history moves most like
San Diego's, then is fine-tuned on San Diego. Each forecast month's correction is scaled by a weight set on validation months only, so the
forecast falls back to the formula wherever the LSTM has not helped. Several copies with different seeds are combined by their median, and
each range is set from validation misses so that about nine in ten real values should land inside it.

The twin uses the model's own frozen data and its seed, and is scored on the same held-out months, earlier test periods and downturn with
the same 12-month errors, baseline and limits, so the two columns on the Test page are measured the same way. Older history (FHFA before
Zillow's home values, the BLS rent indexes before Zillow's rent) is used only to learn from; every score is on real Zillow months.
"""
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
from torch import nn

from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting.test_settings import TestSettings

SEEDS = 1
LOOKBACK = 24
HORIZON = 12
NEIGHBORS = 40
HIDDEN = 16
EPOCHS = 60
FINE_EPOCHS = 30
PATIENCE = 8
BATCH = 256
COVERAGE = 0.9
METRO_URL = 'https://www.fhfa.gov/hpi/download/quarterly_datasets/hpi_at_metro.csv'
SAN_DIEGO_CBSA = '41740'
METRO_FILE = 'hpi_at_metro.csv'
REFRESH_DAYS = 30
FIRST_YEAR = 1954
TIERS = ('home_lower', 'home_upper')
NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}
ALPHAS = (0.1, 0.2, 0.35, 0.5, 0.7)
BETAS = (0.01, 0.05, 0.1, 0.2)
PHIS = (0.8, 0.9, 0.95, 0.98)


def folder(root):
    path = Path(root) / 'runtime' / 'hybrid'
    path.mkdir(parents=True, exist_ok=True)
    return path


def ordinal(month):
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def month_of(n):
    return f'{n // 12:04d}-{n % 12 + 1:02d}'


def parse_metros(text):
    """The FHFA all-transactions metro file: no header; metro name, CBSA code, year, quarter, index, standard error; '-' where there is no index.
    Returns {cbsa: (name, {first month of quarter: index})}. Refuses a file that does not look like it."""
    import csv
    out = {}
    rows = 0
    for parts in csv.reader(io.StringIO(text)):
        if not parts:
            continue
        if len(parts) < 5:
            raise ValueError('The FHFA metro file has a row with fewer than five columns')
        name, code, year, quarter, value = (p.strip() for p in parts[:5])
        if not (code.isdigit() and year.isdigit() and quarter in ('1', '2', '3', '4')):
            raise ValueError(f'The FHFA metro file has an unexpected row: {",".join(parts[:5])[:80]}')
        rows += 1
        if value in ('-', '', '.'):
            continue
        number = float(value)
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f'The FHFA metro file has an index that is not a positive number for {name}')
        out.setdefault(code, (name, {}))[1][f'{int(year):04d}-{(int(quarter) - 1) * 3 + 1:02d}'] = number
    if rows == 0 or len(out) < 100:
        raise ValueError(f'The FHFA metro file has only {len(out)} metro areas with data; at least 100 were expected')
    if SAN_DIEGO_CBSA not in out:
        raise ValueError('The FHFA metro file has no San Diego (CBSA 41740) index')
    return out


def load_metros(root, progress=print, fetch=None):
    """The FHFA metro file kept in runtime/hybrid, downloaded again when it is missing or older than 30 days. A failed download keeps the copy
    already there; with no copy at all the twin is trained without neighbor metros and says so."""
    import time
    path = folder(root) / METRO_FILE
    stale = not path.exists() or time.time() - path.stat().st_mtime > REFRESH_DAYS * 86400
    if stale:
        try:
            text = (fetch or download_metros)()
            parse_metros(text)
            tmp = path.with_suffix('.tmp')
            tmp.write_text(text, encoding='utf-8')
            tmp.replace(path)
            progress('FHFA metro house price indexes downloaded and checked')
        except Exception as exc:
            progress(f'FHFA metro file not downloaded: {type(exc).__name__}: {str(exc)[:200]}' + ('; the copy already saved is used' if path.exists() else ''))
    if not path.exists():
        return {}
    return parse_metros(path.read_text(encoding='utf-8'))


def download_metros():
    import requests
    from marketmirror.data.providers import HEADERS
    response = requests.get(METRO_URL, headers=HEADERS, timeout=(10, 90))
    response.raise_for_status()
    return response.text


def quarterly_growth(levels):
    """Monthly growth from a quarterly index: each quarter's change spread evenly over its three months."""
    out = {}
    quarters = sorted(levels)
    for left, right in zip(quarters, quarters[1:]):
        a, b = ordinal(left), ordinal(right)
        if b - a != 3:
            continue
        g = (levels[right] / levels[left]) ** (1 / 3) - 1
        for n in range(a + 1, b + 1):
            out[month_of(n)] = g
    return out


def level_growth(levels):
    """Monthly growth from monthly levels, only between back-to-back months."""
    months = sorted(levels)
    return {b: levels[b] / levels[a] - 1 for a, b in zip(months, months[1:]) if ordinal(b) - ordinal(a) == 1 and levels[a] > 0}


def damped_run(g, alpha, beta, phi):
    """Damped-trend exponential smoothing over a monthly growth array. Returns the one-step guesses and each month's level and trend after it.
    A missing month is forecast, not learned from."""
    n = len(g)
    guess = np.full(n, np.nan)
    level = np.full(n, np.nan)
    trend = np.full(n, np.nan)
    lv = bt = None
    for t in range(n):
        if lv is not None:
            guess[t] = lv + phi * bt
        if np.isfinite(g[t]):
            if lv is None:
                lv, bt = float(g[t]), 0.0
            else:
                new = alpha * g[t] + (1 - alpha) * (lv + phi * bt)
                bt = beta * (new - lv) + (1 - beta) * phi * bt
                lv = new
        elif lv is not None:
            lv, bt = lv + phi * bt, phi * bt
        if lv is not None:
            level[t], trend[t] = lv, bt
    return guess, level, trend


def fit_formula(g, fit_end, constant=False):
    """The formula's settings, chosen on months before fit_end only. Stock returns use their training average (the report's baseline)."""
    if constant:
        past = g[:fit_end][np.isfinite(g[:fit_end])]
        return {'kind': 'mean', 'mean': float(past.mean()) if len(past) else 0.0}
    best = None
    for alpha in ALPHAS:
        for beta in BETAS:
            for phi in PHIS:
                guess, _, _ = damped_run(g[:fit_end], alpha, beta, phi)
                ok = np.isfinite(guess) & np.isfinite(g[:fit_end])
                ok[:12] = False
                if ok.sum() < 24:
                    continue
                sse = float(np.sum((guess[ok] - g[:fit_end][ok]) ** 2))
                if best is None or sse < best[0]:
                    best = (sse, alpha, beta, phi)
    if best is None:
        return {'kind': 'damped', 'alpha': 0.35, 'beta': 0.05, 'phi': 0.9}
    return {'kind': 'damped', 'alpha': best[1], 'beta': best[2], 'phi': best[3]}


def formula_paths(g, formula, horizon=HORIZON):
    """For every origin t: the one-step guess for month t and the guesses for months t..t+horizon-1 made with data through month t-1."""
    n = len(g)
    if formula['kind'] == 'mean':
        one = np.full(n, formula['mean'])
        return one, np.full((n, horizon), formula['mean'])
    guess, level, trend = damped_run(g, formula['alpha'], formula['beta'], formula['phi'])
    phi = formula['phi']
    steps = np.cumsum(phi ** np.arange(1, horizon + 1))
    paths = np.full((n, horizon), np.nan)
    for t in range(1, n):
        if np.isfinite(level[t - 1]):
            paths[t] = level[t - 1] + steps * trend[t - 1]
    return guess, paths


class Corrector(nn.Module):
    def __init__(self, inputs, hidden=HIDDEN, horizon=HORIZON):
        super().__init__()
        self.lstm = nn.LSTM(inputs, hidden, batch_first=True, dtype=torch.float64)
        self.head = nn.Linear(hidden, horizon, dtype=torch.float64)

    def forward(self, x):
        out, _ = self.lstm(x)
        return self.head(out[:, -1])


def build(g, tag, extra, formula, horizon=HORIZON, lookback=LOOKBACK):
    """One series' rows: the inputs for each month (growth, the formula's miss and guess, the national inputs, the source tag) and,
    for each origin, the formula's path and the misses the LSTM should learn."""
    one, paths = formula_paths(g, formula, horizon)
    miss = g - one
    columns = [np.where(np.isfinite(g), g, 0.0), np.where(np.isfinite(miss), miss, 0.0), np.where(np.isfinite(one), one, 0.0), tag.astype(float)]
    columns += [np.asarray(c, float) for c in extra]
    x = np.stack(columns, axis=1)
    known = np.isfinite(g) & np.isfinite(one) & np.all(np.isfinite(np.stack(extra, axis=1)), axis=1) if extra else np.isfinite(g) & np.isfinite(one)
    n = len(g)
    target = np.full((n, horizon), np.nan)
    for k in range(horizon):
        target[:n - k, k] = g[k:] - paths[:n - k, k]
    return {'x': x, 'known': known, 'paths': paths, 'target': target, 'g': g}


def origins(rows, first, last, lookback=LOOKBACK):
    """Origins whose whole input window is known, with targets counted only in [first, last)."""
    out = []
    for t in range(max(lookback, 1), len(rows['g'])):
        if rows['known'][t - lookback:t].all():
            out.append(t)
    return [t for t in out if t < last and t + HORIZON > first]


def samples(rows, ts, first, last, lookback=LOOKBACK):
    if not ts:
        return None
    x = np.stack([rows['x'][t - lookback:t] for t in ts])
    y = np.stack([rows['target'][t] for t in ts])
    month = np.array(ts)[:, None] + np.arange(HORIZON)[None, :]
    mask = np.isfinite(y) & (month >= first) & (month < last)
    return x, np.where(mask, y, 0.0), mask


def train_corrector(train_sets, check_set, fine_sets, seed, progress=lambda _: None, stop_requested=None, report=None):
    """Learn the misses from every training set (neighbors and San Diego), stop on San Diego's validation misses, then fine-tune on San Diego.
    report(stage, epoch, training loss, checking loss) is called after each epoch when given."""
    torch.manual_seed(seed)
    np.random.seed(seed % (2 ** 32))
    usable = [s for s in train_sets if s is not None and s[2].any()]
    if not usable:
        return None
    x = np.concatenate([s[0] for s in usable])
    y = np.concatenate([s[1] for s in usable])
    m = np.concatenate([s[2] for s in usable])
    mean, sd = x.reshape(-1, x.shape[2]).mean(0), x.reshape(-1, x.shape[2]).std(0)
    sd[sd < 1e-9] = 1.0
    ys = float(np.sqrt((y[m] ** 2).mean())) or 1.0
    net = Corrector(x.shape[2])

    def tensors(s):
        return torch.as_tensor((s[0] - mean) / sd), torch.as_tensor(s[1] / ys), torch.as_tensor(s[2].astype(float))

    def loss_of(s):
        if s is None or not s[2].any():
            return None
        with torch.no_grad():
            a, b, c = tensors(s)
            return float((((net(a) - b) ** 2) * c).sum() / c.sum())

    def run(sets, epochs, rate, stage):
        nonlocal net
        xs = np.concatenate([s[0] for s in sets])
        all_y = np.concatenate([s[1] for s in sets])
        all_m = np.concatenate([s[2] for s in sets])
        a, b, c = tensors((xs, all_y, all_m))
        opt = torch.optim.Adam(net.parameters(), lr=rate)
        best, best_state, wait = loss_of(check_set), {k: v.clone() for k, v in net.state_dict().items()}, 0
        for epoch in range(epochs):
            if stop_requested and stop_requested():
                raise fs.Canceled('Hybrid twin stopped. Nothing was saved for the twin.')
            order = torch.randperm(len(a))
            total, count = 0.0, 0.0
            for i in range(0, len(a), BATCH):
                idx = order[i:i + BATCH]
                opt.zero_grad()
                weight = c[idx]
                if float(weight.sum()) == 0:
                    continue
                loss = (((net(a[idx]) - b[idx]) ** 2) * weight).sum() / weight.sum()
                loss.backward()
                opt.step()
                total += float(loss) * float(weight.sum())
                count += float(weight.sum())
            now = loss_of(check_set)
            if report:
                report(stage, epoch + 1, total / count if count else None, now)
            if now is None:
                best_state = {k: v.clone() for k, v in net.state_dict().items()}
                continue
            if best is None or now < best - 1e-9:
                best, best_state, wait = now, {k: v.clone() for k, v in net.state_dict().items()}, 0
            else:
                wait += 1
                if wait >= PATIENCE:
                    break
        net.load_state_dict(best_state)

    run(usable, EPOCHS, 3e-3, 'neighbors and San Diego' if len(usable) > 1 else 'San Diego')
    fine = [s for s in fine_sets if s is not None and s[2].any()]
    if fine and len(usable) > len(fine):
        run(fine, FINE_EPOCHS, 1e-3, 'fine-tuned on San Diego')

    def predict(xw):
        with torch.no_grad():
            return net(torch.as_tensor((xw - mean) / sd)).numpy() * ys
    return predict


def safety_weights(correction, target, mask):
    """Per forecast month, the share of the LSTM's correction that helped on validation months (0 to 1); 0 where it never helped."""
    w = np.zeros(correction.shape[1])
    for k in range(correction.shape[1]):
        c, y = correction[mask[:, k], k], target[mask[:, k], k]
        denom = float((c * c).sum())
        if denom > 0:
            w[k] = min(1.0, max(0.0, float((c * y).sum()) / denom))
    return w


def cumulative(path, key, h):
    """The forecast measured like the report's test: change over h months for home values and rent; month h's own return for stocks."""
    if key == 'stock':
        return path[:, h - 1]
    return np.prod(1 + path[:, :h], axis=1) - 1


class Axis:
    """One monthly axis from the oldest month any series needs to the reference model's last month."""

    def __init__(self, first, months):
        self.first = min(ordinal(first), ordinal(months[0]))
        self.offset = ordinal(months[0]) - self.first
        self.length = self.offset + len(months)

    def array(self, values):
        out = np.full(self.length, np.nan)
        for m, v in values.items():
            i = ordinal(m) - self.first
            if 0 <= i < self.length and v is not None and math.isfinite(v):
                out[i] = v
        return out

    def month(self, i):
        return month_of(self.first + i)


def national_inputs(rows):
    """The national inputs by month: 30-year rate, inflation over 12 months, the inflation-adjusted mortgage rate, the 10-year Treasury,
    CAPE (logged) and the dividend yield. Missing months carry the last known value forward."""
    series = {}
    for r in rows:
        if r['region'] != fs.CITY:
            try:
                v = float(r['value'])
            except (TypeError, ValueError):
                continue
            if math.isfinite(v):
                series.setdefault(r['source'], {})[r['month']] = v
    cpi = series.get('cpi', {})
    inflation = {m: v / cpi[month_of(ordinal(m) - 12)] - 1 for m, v in cpi.items() if month_of(ordinal(m) - 12) in cpi and cpi[month_of(ordinal(m) - 12)] > 0}
    rate = series.get('rate30', {})
    real = {m: rate[m] / 100 - inflation[m] for m in rate if m in inflation}
    cape = {m: math.log(v) for m, v in series.get('cape', {}).items() if v > 0}
    return {'rate30': rate, 'inflation': inflation, 'real_rate': real, 'yield10': series.get('yield10', {}), 'cape': cape, 'dividend_yield': series.get('dividend_yield', {})}


def carried(axis, values):
    a = axis.array(values)
    last = np.nan
    for i in range(len(a)):
        if np.isfinite(a[i]):
            last = a[i]
        else:
            a[i] = last
    return a


INPUTS = {'home': ('rate30', 'real_rate', 'inflation', 'yield10'), 'rent': ('rate30', 'real_rate', 'inflation', 'home_growth'), 'stock': ('inflation', 'yield10', 'cape', 'dividend_yield')}


def history(rows):
    """San Diego history from before the reference data: FHFA home growth, BLS rent index growth, Shiller stock returns. Each is tagged as index data."""
    from marketmirror.data import estimates
    data = estimates.observed_maps(rows)
    fhfa = {m: v for m, v in data.get('fhfa', {}).items() if int(m[5:7]) in (1, 4, 7, 10)}
    rent_levels = {m: d['value'] for m, d in estimates.rent_from_indexes(data.get('rent', {}), data.get('rent_cpi_sd', {}), data.get('rent_cpi_us', {})).items()}
    stock = {m: v for m, v in data.get('stock', {}).items() if int(m[:4]) >= FIRST_YEAR}
    return {'home': quarterly_growth(fhfa), 'rent': level_growth(rent_levels), 'stock': stock}


def neighbors(metros, axis, san_diego, fit_end, count=None):
    """The metro areas whose monthly FHFA growth moved most like San Diego's on months before fit_end only (nearest by correlation)."""
    found = []
    sd = san_diego[:fit_end]
    for code, (name, levels) in metros.items():
        if code == SAN_DIEGO_CBSA:
            continue
        g = axis.array(quarterly_growth(levels))
        both = np.isfinite(sd) & np.isfinite(g[:fit_end])
        if both.sum() < 120:
            continue
        r = np.corrcoef(sd[both], g[:fit_end][both])[0, 1]
        if np.isfinite(r):
            found.append((float(r), code, name, g))
    found.sort(key=lambda f: -f[0])
    return found[:count or NEIGHBORS]


def series_growth(a, axis, j, old):
    """A target's growth on the whole axis: real data from the reference model where it has it, index history before that."""
    g = axis.array(old)
    real = np.full(axis.length, False)
    for i in range(len(a)):
        if np.isfinite(a[i, j]):
            g[axis.offset + i] = a[i, j]
            real[axis.offset + i] = True
    first_real = int(np.argmax(real)) if real.any() else axis.length
    g[first_real:][~real[first_real:]] = np.nan
    return g, real


def forecast_series(key, g, real, inputs, fit_end, check_end, last, seeds, neighbor_rows=(), progress=lambda _: None, stop_requested=None, report=None):
    """One series in one test period: the formula fitted before fit_end, the LSTM trained on misses before fit_end and checked on
    [fit_end, check_end), safety weights from those validation months, then forecasts from every origin up to last."""
    formula = fit_formula(g, fit_end, constant=(key == 'stock'))
    tag = real.astype(float)
    rows = build(g, tag, inputs, formula)
    train = samples(rows, origins(rows, 0, fit_end), 0, fit_end)
    check = samples(rows, origins(rows, fit_end, check_end), fit_end, check_end)
    others = []
    for g2, inputs2 in neighbor_rows:
        f2 = fit_formula(g2, fit_end)
        r2 = build(g2, np.zeros(len(g2)), inputs2, f2)
        others.append(samples(r2, origins(r2, 0, fit_end), 0, fit_end))
    every = [o for o in origins(rows, 0, last) if np.isfinite(rows['paths'][o]).all()]
    windows = np.stack([rows['x'][o - LOOKBACK:o] for o in every]) if every else None
    corrections = []
    for n, seed in enumerate(seeds, 1):
        progress(f'Hybrid twin, {NAMES[key]}: training' + (f' copy {n} of {len(seeds)}' if len(seeds) > 1 else ''))
        predict = train_corrector(others + [train], check, [train], seed, progress, stop_requested, report if n == 1 else None)
        if predict is not None and windows is not None:
            corrections.append(predict(windows))
    correction = np.median(np.stack(corrections), axis=0) if corrections else np.zeros((len(every), HORIZON))
    paths = np.full((len(g), HORIZON), np.nan)
    raw = np.full((len(g), HORIZON), 0.0)
    for i, o in enumerate(every):
        paths[o] = rows['paths'][o]
        raw[o] = correction[i]
    vt = [o for o in every if fit_end <= o and o + HORIZON <= check_end]
    vmask = np.isfinite(rows['target'][vt]) if vt else np.zeros((0, HORIZON), bool)
    weights = safety_weights(raw[vt], np.where(vmask, rows['target'][vt], 0.0), vmask) if vt else np.zeros(HORIZON)
    return {'paths': paths + raw * weights[None, :], 'formula_paths': paths, 'weights': weights, 'formula': formula, 'copies': len(corrections)}


def tier_paths(g_tier, g_home, home_paths, fit_end):
    """A home-value tier: the middle tier's forecast times the tier's ratio to it, the ratio's growth forecast by the formula."""
    ratio = (1 + g_tier) / (1 + g_home) - 1
    formula = fit_formula(ratio, fit_end)
    _, rpaths = formula_paths(ratio, formula)
    return (1 + home_paths) * (1 + rpaths) - 1


def score(key, paths, a, axis, j, base, start, end, h):
    """The report's test, on real months only: rolling origins inside [start, end), h-month errors for the hybrid and the baseline."""
    hyb, ref = [], []
    for i in range(start, end - h + 1):
        o = axis.offset + i
        if o >= len(paths) or not np.isfinite(paths[o, :h]).all():
            continue
        window = a[i:i + h, j]
        if key == 'stock':
            actual = a[i + h - 1, j]
            reference = base[j]
        else:
            actual = float(np.prod(1 + window) - 1) if np.isfinite(window).all() else np.nan
            reference = (1 + base[j]) ** h - 1
        if not np.isfinite(actual) or not np.isfinite(reference):
            continue
        predicted = float(cumulative(paths[o:o + 1], key, h)[0])
        hyb.append(float(fs.errors(np.array([predicted]), np.array([actual]), j)[0]))
        ref.append(float(fs.errors(np.array([reference]), np.array([actual]), j)[0]))
    return (float(np.mean(hyb)) if hyb else None), (float(np.mean(ref)) if ref else None), len(hyb)


def range_check(key, paths, a, axis, j, check, test, h):
    """Each range is the forecast plus or minus the size of miss that 90% of validation forecasts stayed within; the share of test
    forecasts whose real value landed inside is the check."""
    def misses(first, last):
        out = []
        for i in range(first, last - h + 1):
            o = axis.offset + i
            if not (0 <= o < len(paths)) or not np.isfinite(paths[o, :h]).all():
                continue
            window = a[i:i + h, j]
            actual = a[i + h - 1, j] if key == 'stock' else (float(np.prod(1 + window) - 1) if np.isfinite(window).all() else np.nan)
            if np.isfinite(actual):
                out.append(abs(float(cumulative(paths[o:o + 1], key, h)[0]) - actual))
        return out
    seen = misses(*check)
    if len(seen) < 3:
        return {'inside': 0, 'checked': 0, 'share': None, 'target': COVERAGE, 'half_width': None}
    half = float(np.quantile(seen, COVERAGE))
    tested = misses(*test)
    inside = sum(m <= half for m in tested)
    return {'inside': int(inside), 'checked': len(tested), 'share': (inside / len(tested)) if tested else None, 'target': COVERAGE,
            'half_width': half * 100}


def reference_periods(meta, months, tr, va):
    """The reference model's test periods: the newest held-out months, each earlier test period and the housing downturn, with the
    fit, validation and test months each one used."""
    index = {m: i for i, m in enumerate(months)}
    periods = [{'name': f'Newest held-out months {months[va]} to {months[-1]}', 'kind': 'holdout', 'fit_end': tr, 'check_end': va, 'start': va, 'end': len(months)}]
    for p in (meta.get('past_periods') or {}).get('periods', []):
        c = index.get(p.get('first'))
        if c is not None and c - fs.PERIOD_MONTHS > 0:
            periods.append({'name': f'Earlier period {p["first"]} to {p["last"]}', 'kind': 'earlier', 'fit_end': c - fs.PERIOD_MONTHS, 'check_end': c,
                            'start': c, 'end': min(len(months), c + fs.PERIOD_MONTHS), 'record': p})
    d = meta.get('downturn_evaluation') or {}
    i = index.get(d.get('first'))
    if i is not None and i - 12 > 0:
        periods.append({'name': f'Housing downturn {d["first"]} to {d.get("last", "")}', 'kind': 'downturn', 'fit_end': i - 12, 'check_end': i,
                        'start': i, 'end': min(len(months), i + 12), 'record': d})
    return periods


def current_result(meta, period, key):
    """The reference model's own error, baseline and pass for one period, as its test saved them."""
    record = (meta.get('methods') or {}).get(key) or {}
    if period['kind'] == 'holdout':
        return record.get('lstm_error'), record.get('baseline_error'), record.get('error_limit')
    s = ((period.get('record') or {}).get('series') or {}).get(key) or {}
    if period['kind'] == 'downturn':
        return s.get('lstm'), s.get('statistical'), record.get('error_limit')
    return s.get('lstm'), s.get('baseline'), s.get('limit', record.get('error_limit'))


def passes(error, base, limit, test):
    return error is not None and base is not None and limit is not None and error <= limit and test.beats(error, base)


def run(repo, version, progress=print, stop_requested=None, root=None, seeds=None, fetch=None):
    """The hybrid twin of one tested model: trained with the model's seed (or the seeds given) and scored on its test periods.
    Saves runtime/hybrid/<version>.json; changes nothing else."""
    from marketmirror.core.config import ROOT
    from marketmirror.forecasting.artifact_paths import model_path
    from marketmirror.forecasting import test_settings as tests_config
    root = Path(root or ROOT)
    torch.set_num_threads(1)
    record = next((m for m in repo.models() if m['id'] == version), None)
    if record is None:
        raise ValueError('That model is not saved.')
    meta = record['metadata_json']
    if not meta.get('admin_tested'):
        raise ValueError('Test this model first: the hybrid twin uses its test periods.')
    frozen = model_path(root, meta['training_data_path']) if meta.get('training_data_path') else root / 'runtime' / 'models' / (version + '-five.json')
    if fs.sha(frozen) != meta['training_data_sha256']:
        raise ValueError('The model\'s frozen training data does not match its checksum.')
    data = json.loads(frozen.read_text())
    frozen_rows = [{'source': k, 'region': fs.CITY if k in ('home', 'home_lower', 'home_upper', 'rent') else 'US', 'month': m, 'value': v}
                   for k, s in data['series'].items() for m, v in s.items()]
    months, a, _, _ = fs.prepare(frozen_rows, ())
    tr, va = data.get('split') or fs.split(a, 24)
    test = tests_config.load(repo)
    _, live = repo.snapshot()
    old = history(live)
    national = national_inputs(live)
    notes = []
    metros = load_metros(root, progress, fetch)
    first = min([min(v) for v in old.values() if v] + [months[0]] + ([min(metros[SAN_DIEGO_CBSA][1])] if metros else []))
    axis = Axis(first, months)
    if not metros:
        notes.append('The FHFA metro file could not be downloaded, so the home-value LSTM learned from San Diego only.')
    if not old['rent']:
        notes.append('The BLS rent indexes are not downloaded yet, so rent before Zillow (2015) was not used. Run Update data with both BLS rent indexes ticked.')
    nat = {k: carried(axis, v) for k, v in national.items()}
    j = {k: i for i, k in enumerate(fs.TARGETS)}
    growth = {k: series_growth(a, axis, j[k], old.get(k, {}) if k in ('home', 'rent', 'stock') else {}) for k in fs.TARGETS}
    home_g = growth['home'][0]
    nat['home_growth'] = np.where(np.isfinite(home_g), home_g, 0.0)
    own = (meta.get('training_summary') or {}).get('seed')
    seed_list = [int(x) for x in seeds] if seeds else [int(own) if isinstance(own, int) else 1000]
    periods = reference_periods(meta, months, tr, va)
    out = []
    most = 0
    training = {}

    def reporter(key):
        def report(stage, epoch, train_loss, check_loss):
            points = training.setdefault(key, [])
            clean = [v if v is not None and math.isfinite(v) else None for v in (train_loss, check_loss)]
            point = [len(points) + 1, stage, *clean]
            points.append(point)
            progress('TwinEpoch ' + json.dumps({'series': key, 'n': point[0], 'stage': stage, 'epoch': epoch, 'train': point[2], 'check': point[3]}))
        return report
    for p_number, period in enumerate(periods, 1):
        progress(f'Hybrid twin {p_number} of {len(periods)}: {period["name"]}')
        fit_end, check_end = axis.offset + period['fit_end'], axis.offset + period['check_end']
        last = axis.offset + period['end']
        base = fs.baseline(a, period['fit_end'])
        made = {}
        near = neighbors(metros, axis, axis.array(quarterly_growth(metros[SAN_DIEGO_CBSA][1])), fit_end) if metros else []
        most = max(most, len(near))
        neighbor_rows = [(g2, [nat[n] for n in INPUTS['home'] if np.isfinite(nat[n]).any()]) for _, _, _, g2 in near]
        for key in ('home', 'rent', 'stock'):
            g, real = growth[key]
            made[key] = forecast_series(key, g, real, [nat[n] for n in INPUTS[key] if np.isfinite(nat[n]).any()], fit_end, check_end, last, seed_list,
                                        neighbor_rows if key == 'home' else (), progress, stop_requested, reporter(key) if p_number == 1 else None)
        for key in TIERS:
            g_t, _ = growth[key]
            made[key] = {'paths': tier_paths(g_t, home_g, made['home']['paths'], fit_end), 'weights': made['home']['weights'], 'formula': {'kind': 'ratio to the middle tier'}, 'copies': made['home']['copies']}
        series = {}
        for key in fs.TARGETS:
            h, _ = test.acceptance(key)
            hyb, ref, count = score(key, made[key]['paths'], a, axis, j[key], base, period['start'], period['end'], h)
            cur, cur_base, limit = current_result(meta, period, key)
            if limit is None:
                limit = test.effective_limit(key, h)
            series[key] = {'name': NAMES[key], 'hybrid': hyb, 'baseline': ref, 'current': cur, 'current_baseline': cur_base, 'limit': limit, 'origins': count,
                           'hybrid_passed': bool(passes(hyb, ref, limit, test)), 'current_passed': bool(passes(cur, cur_base, limit, test)),
                           'unit': 'points' if key == 'stock' else '%', 'weights': [round(float(w), 3) for w in made[key]['weights']],
                           'range': range_check(key, made[key]['paths'], a, axis, j[key], (period['fit_end'], period['check_end']), (period['start'], period['end']), h)}
        out.append({'name': period['name'], 'kind': period['kind'], 'first': months[period['start']], 'last': months[period['end'] - 1], 'series': series,
                    'neighbors': [f'{name} ({r:.2f})' for r, _, name, _ in near][:10]})
    summary = {}
    for key in fs.TARGETS:
        rows = [p['series'][key] for p in out if p['series'][key]['origins']]
        summary[key] = {'name': NAMES[key], 'periods': len(rows),
                        'hybrid_passed': sum(r['hybrid_passed'] for r in rows), 'current_passed': sum(r['current_passed'] for r in rows),
                        'hybrid_mean': float(np.mean([r['hybrid'] for r in rows])) if rows else None,
                        'current_mean': float(np.mean([r['current'] for r in rows if r['current'] is not None])) if any(r['current'] is not None for r in rows) else None}
    result = {'made_at': datetime.now(timezone.utc).isoformat(), 'reference': version, 'reference_name': meta.get('display_name') or version[:8],
              'seeds': seed_list, 'neighbors_used': most, 'notes': notes, 'periods': out, 'summary': summary,
              'settings': {'lookback': LOOKBACK, 'horizon': HORIZON, 'hidden': HIDDEN, 'copies': len(seed_list), 'neighbors': NEIGHBORS, 'coverage': COVERAGE},
              'history_starts': {k: (min(v) if v else None) for k, v in old.items()}, 'training': training}
    progress('TwinResult ' + json.dumps({'version': version, 'summary': summary,
                                         'periods': [{'kind': p['kind'], 'first': p['first'], 'last': p['last'],
                                                      'series': {k: {'hybrid': v['hybrid'], 'passed': v['hybrid_passed']} for k, v in p['series'].items()}} for p in out]},
                                        default=lambda v: None))
    text = json.dumps(result, indent=1, allow_nan=False, default=lambda v: None)
    tmp = folder(root) / f'{version}.tmp'
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(folder(root) / f'{version}.json')
    return result


def for_model(root, version):
    """The hybrid twin saved for a model, or None."""
    if not isinstance(version, str) or not version.isalnum():
        return None
    path = folder(root) / f'{version}.json'
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
