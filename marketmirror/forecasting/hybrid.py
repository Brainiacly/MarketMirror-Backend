# /marketmirror/forecasting/hybrid.py
"""The hybrid twin: every model trains and tests with a twin at the same time. Admin only and never published.

The twin is the same network as the model: same inputs, size, settings, epochs and seed, so it starts from exactly the same weights and
biases. The one difference is what it learns. A damped-trend formula makes a guess for each forecast from the same input months (the
training average for stock returns), and the twin's forecast is that guess plus what its network adds, so the network learns the formula's
misses. Both are tested on the same held-out months, earlier periods and downturn with the same 12-month errors, baseline and limits, so
the two columns on Score check, Train and Test are measured the same way.

This module holds the formula, builds the side-by-side record from the two tests, and saves it in runtime/hybrid/<version>.json.
"""
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ALPHAS = (0.1, 0.2, 0.35, 0.5, 0.7)
BETAS = (0.01, 0.05, 0.1, 0.2)
PHIS = (0.8, 0.9, 0.95, 0.98)
NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}
KEYS = ('home', 'rent', 'stock', 'home_lower', 'home_upper')


def folder(root):
    path = Path(root) / 'runtime' / 'hybrid'
    path.mkdir(parents=True, exist_ok=True)
    return path


def damped_run(g, alpha, beta, phi):
    """Damped-trend exponential smoothing over a monthly change array. Returns the one-step guesses and each month's level and trend after it.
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


def passes(error, base, limit, test, ties=True):
    """The hybrid's rule: within the limit and no worse than the baseline (a tie passes). The model in use keeps the strict rule (ties=False)."""
    return error is not None and base is not None and limit is not None and error <= limit and test.beats(error, base, ties=ties)


def _row(key, twin, model, base, model_base, limit, origins, test, rng=None):
    return {'name': NAMES[key], 'hybrid': twin, 'baseline': base, 'current': model, 'current_baseline': model_base, 'limit': limit, 'origins': origins,
            'hybrid_passed': bool(passes(twin, base, limit, test)), 'current_passed': bool(passes(model, model_base, limit, test, ties=False)),
            'unit': 'points' if key == 'stock' else '%', 'weights': [], 'range': rng}


def side_by_side(version, meta, twin, test, months, va, model_folder):
    """The model's test (meta) and its twin's test (twin: methods, periods, downturn) as one record, period by period."""
    out = []
    methods, tmethods = meta.get('methods') or {}, twin.get('methods') or {}
    series = {}
    for k in KEYS:
        m, t = methods.get(k) or {}, tmethods.get(k) or {}
        series[k] = _row(k, t.get('lstm_error'), m.get('lstm_error'), t.get('baseline_error'), m.get('baseline_error'), m.get('error_limit', t.get('error_limit')), 1 if t.get('lstm_error') is not None else 0,
                         test, t.get('range_check'))
    out.append({'name': f'Newest held-out months {months[va]} to {months[-1]}', 'kind': 'holdout', 'first': months[va], 'last': months[-1], 'series': series, 'neighbors': []})
    mine = {p['first']: p for p in (meta.get('past_periods') or {}).get('periods', [])}
    for p in (twin.get('periods') or {}).get('periods', []):
        mp = mine.get(p['first']) or {'series': {}}
        series = {}
        for k in KEYS:
            t, m = p['series'].get(k) or {}, mp['series'].get(k) or {}
            series[k] = _row(k, t.get('lstm'), m.get('lstm'), t.get('baseline'), m.get('baseline'), m.get('limit', t.get('limit')), t.get('origins', 0), test)
        out.append({'name': f'Earlier period {p["first"]} to {p["last"]}', 'kind': 'earlier', 'first': p['first'], 'last': p['last'], 'series': series, 'neighbors': []})
    d, md = twin.get('downturn'), meta.get('downturn_evaluation') or {}
    if d:
        series = {}
        for k in KEYS:
            t, m = d['series'].get(k) or {}, (md.get('series') or {}).get(k) or {}
            limit = (methods.get(k) or {}).get('error_limit')
            series[k] = _row(k, t.get('lstm'), m.get('lstm'), t.get('statistical'), m.get('statistical'), limit, 1 if t.get('coverage_passed') else 0, test)
        out.append({'name': f'Housing downturn {d["first"]} to {d["last"]}', 'kind': 'downturn', 'first': d['first'], 'last': d['last'], 'series': series, 'neighbors': []})
    summary = {}
    for k in KEYS:
        rows = [p['series'][k] for p in out if p['series'][k]['origins'] and p['series'][k]['hybrid'] is not None]
        model_rows = [r['current'] for r in rows if r['current'] is not None]
        summary[k] = {'name': NAMES[k], 'periods': len(rows), 'hybrid_passed': sum(r['hybrid_passed'] for r in rows), 'current_passed': sum(r['current_passed'] for r in rows),
                      'hybrid_mean': float(np.mean([r['hybrid'] for r in rows])) if rows else None, 'current_mean': float(np.mean(model_rows)) if model_rows else None}
    training, notes = {}, []
    try:
        trained = json.loads((Path(model_folder) / 'twin-training.json').read_text(encoding='utf-8'))
        training = trained.get('training') or {}
        notes.append('The twin started from exactly the same weights and biases as the model.' if trained.get('same_starting_weights')
                     else 'The twin\'s starting weights did not match the model\'s, so this is not a one-change comparison.')
    except (OSError, ValueError):
        notes.append('The twin\'s training record was not found.')
    return {'made_at': datetime.now(timezone.utc).isoformat(), 'reference': version, 'reference_name': meta.get('display_name') or version[:8],
            'seeds': [meta.get('seed')], 'neighbors_used': 0, 'notes': notes, 'periods': out, 'summary': summary, 'training': training,
            'settings': {'copies': 1, 'design': 'same network, seed and starting weights; learns the formula\'s misses'}}


def _clean(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.generic):
        return _clean(value.item())
    return value


def save(root, version, result):
    text = json.dumps(_clean(result), indent=1, allow_nan=False, default=lambda v: None)
    tmp = folder(root) / f'{version}.tmp'
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(folder(root) / f'{version}.json')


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
