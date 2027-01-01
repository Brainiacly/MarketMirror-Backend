# /marketmirror/forecasting/evidence.py
"""Every number behind a tested model's scores, recomputed independently from its frozen files.

The test (five_series.score) works on monthly changes. This module starts again from the raw values in the
model's frozen training-data.json: it rebuilds the inputs, runs the saved weights forward month by month,
turns each forecast back into a price level, and measures the miss against the real level. Its averages are
then compared with the scores the test saved, so a reviewer can see that the stored numbers are right.
It changes nothing that is scored.
"""
import hashlib
import json
import math

import numpy as np

TARGETS = ('home', 'rent', 'stock', 'home_lower', 'home_upper')
NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}
LEVELS = ('home', 'rent', 'home_lower', 'home_upper')
VERSION = 2  # a new number recomputes every saved check
SAME = 1e-9  # relative difference counted as the same number (64-bit floats agree to about 15 digits)
CSV_FIELDS = ('forecast', 'unit', 'forecast_made_after', 'first_month', 'target_month', 'start_value', 'actual_value', 'lstm_value', 'baseline_value',
              'lstm_miss', 'baseline_miss', 'lstm_closer')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def months_between(first, last):
    y, m = map(int, first.split('-'))
    out = []
    while f'{y:04}-{m:02}' <= last:
        out.append(f'{y:04}-{m:02}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def feature_table(data):
    """The model's input table rebuilt from raw values: monthly change for home values and rent, the value itself for stock returns and extra inputs."""
    series, features = data['series'], data['features']
    months = data['months']
    table = np.full((len(months), len(features)), np.nan, dtype=np.float64)
    for j, key in enumerate(features):
        values = series.get(key, {})
        for i, month in enumerate(months):
            v = values.get(month)
            if v is None:
                continue
            if key in LEVELS:
                before = values.get(months[i - 1]) if i else None
                if before:
                    table[i, j] = float(v) / float(before) - 1
            else:
                table[i, j] = float(v)
    return table


def model_step(net, window, mean, sd):
    """One month ahead from a lookback window (rows x features): the five outputs in real units."""
    import torch
    present = np.isfinite(window)
    x = np.concatenate((np.where(present, (window - mean) / sd, 0), present.astype(np.float64)), axis=1)
    dtype = next(net.parameters()).dtype
    with torch.no_grad():
        out = net(torch.as_tensor(x[None], dtype=dtype)).numpy().astype(np.float64)[0]
    out = out * sd[:5] + mean[:5]
    return np.where(np.isfinite(out) & (out > -1), out, np.nan)


def walk(net, table, origin, horizon, lookback, mean, sd):
    """The model's own month-by-month forecasts for the `horizon` months starting at `origin`, each fed back in as the next month's input."""
    window = table[origin - lookback:origin].copy()
    steps = []
    for _ in range(horizon):
        step = model_step(net, window, mean, sd)
        steps.append(step)
        window = np.vstack((window[1:], np.concatenate((step, window[-1, 5:]))))
    return np.array(steps)


def stock_baseline(table, train_end):
    v = table[:train_end, 2]
    v = v[np.isfinite(v)]
    return float(v.mean()) if len(v) else math.nan


def walk_all(net, table, origins, horizon, lookback, mean, sd):
    """walk() for many starting months at once (same numbers, one batch per month ahead): array [origin, month ahead, output]."""
    import torch
    windows = np.stack([table[o - lookback:o] for o in origins]).astype(np.float64)
    dtype = next(net.parameters()).dtype
    steps = []
    for _ in range(horizon):
        present = np.isfinite(windows)
        x = np.concatenate((np.where(present, (windows - mean) / sd, 0), present.astype(np.float64)), axis=2)
        with torch.no_grad():
            out = net(torch.as_tensor(x, dtype=dtype)).numpy().astype(np.float64) * sd[:5] + mean[:5]
        out = np.where(np.isfinite(out) & (out > -1), out, np.nan)
        steps.append(out)
        windows = np.concatenate((windows[:, 1:, :], np.concatenate((out, windows[:, -1, 5:]), axis=1)[:, None, :]), axis=1)
    return np.stack(steps, axis=1)


def rows_for(net, data, mean, sd, start, end, horizon=12):
    """Every 12-month forecast made inside [start, end): one row per forecast per output, with the real value and both guesses."""
    months, series = data['months'], data['series']
    lookback = data['settings']['lookback']
    table = feature_table(data)
    train_end = data['split'][0]
    stock_base = stock_baseline(table, train_end)
    out = {k: [] for k in TARGETS}
    origins = list(range(max(start, lookback), end - horizon + 1))
    if not origins:
        return out
    paths = walk_all(net, table, origins, horizon, lookback, mean, sd)
    for n, origin in enumerate(origins):
        path = paths[n]
        target = origin + horizon - 1
        for j, key in enumerate(TARGETS):
            values = series.get(key, {})
            if key == 'stock':
                actual = values.get(months[target])
                guess = path[-1, j]
                if actual is None or not math.isfinite(guess):
                    continue
                actual = float(actual)
                lstm_miss, base_miss = abs(guess - actual) * 100, abs(stock_base - actual) * 100
                out[key].append(dict(forecast=NAMES[key], unit='points', forecast_made_after=months[origin - 1], first_month=months[origin], target_month=months[target],
                                     start_value=None, actual_value=actual, lstm_value=float(guess), baseline_value=stock_base,
                                     lstm_miss=lstm_miss, baseline_miss=base_miss, lstm_closer=lstm_miss < base_miss))
                continue
            start_value = values.get(months[origin - 1])
            actual = values.get(months[target])
            # The test needs every month in between (it multiplies the monthly changes); a gap leaves this forecast out.
            gap = any(values.get(m) is None for m in months[origin - 1:target + 1])
            growth = path[:, j]
            if start_value is None or actual is None or gap or not np.isfinite(growth).all():
                continue
            start_value, actual = float(start_value), float(actual)
            guess = start_value * float(np.prod(1 + growth))
            base = start_value  # the baseline carries the last known value forward
            lstm_miss, base_miss = abs(guess - actual) / actual * 100, abs(base - actual) / actual * 100
            out[key].append(dict(forecast=NAMES[key], unit='%', forecast_made_after=months[origin - 1], first_month=months[origin], target_month=months[target],
                                 start_value=start_value, actual_value=actual, lstm_value=guess, baseline_value=base,
                                 lstm_miss=lstm_miss, baseline_miss=base_miss, lstm_closer=lstm_miss < base_miss))
    return out


def same(a, b, close=SAME):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= close * max(1.0, abs(a), abs(b))


def decide(lstm, base, limit, beat=True):
    """The holdout rule (Table 10) applied to recomputed numbers: LSTM if it beats the baseline and is within the limit, else the baseline if within the limit."""
    if lstm is None or base is None or limit is None:
        return 'none'
    if lstm <= limit and (lstm < base or not beat):
        return 'lstm'
    if base <= limit:
        return 'statistical'
    return 'none'


def load(root, record):
    """The model's frozen files, checked against the checksums saved when it was trained. Returns (data, weights path, problems)."""
    from marketmirror.forecasting.artifact_paths import model_path
    meta = record['metadata_json']
    problems = []
    weights = model_path(root, record['artifact'])
    frozen = model_path(root, meta['training_data_path']) if meta.get('training_data_path') else None
    if frozen is None or not frozen.exists() or not weights.exists():
        return None, weights, ['The frozen model files are missing, so the scores cannot be recomputed.']
    if sha(weights) != meta.get('artifact_sha256'):
        problems.append('The weights file does not match the checksum saved at training.')
    if sha(frozen) != meta.get('training_data_sha256'):
        problems.append('The frozen data file does not match the checksum saved at training.')
    return json.loads(frozen.read_text(encoding='utf8')), weights, problems


def audit(root, record):
    """Everything a reviewer needs: data checks, each forecast's rows, recomputed averages beside the stored scores, and whether they match."""
    import torch
    from marketmirror.forecasting.five_series import restore_net
    from marketmirror.forecasting.training_settings import TrainingSettings
    meta = record['metadata_json']
    data, weights, problems = load(root, record)
    result = {'version': record['id'], 'problems': problems, 'tested': bool(meta.get('admin_tested')), 'forecasts': {}, 'data': {}, 'rows': {}}
    if data is None:
        return result
    settings = TrainingSettings(**data['settings'])
    net = restore_net(len(data['features']), settings, torch.load(weights, map_location='cpu', weights_only=True))
    mean, sd = np.asarray(meta['mean'], np.float64), np.asarray(meta['sd'], np.float64)
    tr, va = data['split']
    months = data['months']
    result['data'] = data_checks(data, meta)
    result['split'] = {'fit': [months[settings.lookback], months[tr - 1]], 'validation': [months[tr], months[va - 1]], 'holdout': [months[va], months[-1]]}
    result['precision'] = str(next(net.parameters()).dtype).replace('torch.', '')
    close = SAME if result['precision'] == 'float64' else 1e-5  # old 32-bit models agree to about 7 digits
    rows = rows_for(net, data, mean, sd, va, len(months))
    result['rows'] = rows
    rules = meta.get('test_settings') or {}
    methods = meta.get('methods') or {}
    for key in TARGETS:
        stored = methods.get(key) or {}
        r = rows[key]
        lstm = float(np.mean([x['lstm_miss'] for x in r])) if r else None
        base = float(np.mean([x['baseline_miss'] for x in r])) if r else None
        limit = stored.get('error_limit')
        recomputed = decide(lstm, base, limit, True)
        # Home values may move from LSTM to the baseline after the downturn test; that step uses a separate refit and is checked against its stored numbers.
        expected = stored.get('method', 'none')
        downturn = ((meta.get('downturn_evaluation') or {}).get('series') or {}).get(key) or {}
        after_downturn = recomputed
        checks = stored.get('period_checks')
        if checks is not None:
            # NFR-MOD-03, every test period: the LSTM must pass each earlier period and the downturn, or the baseline must, or nothing is used.
            if key.startswith('home') and not any(c.get('downturn') for c in checks):
                after_downturn = 'none'
            elif recomputed == 'lstm' and not all(c.get('lstm_passed') for c in checks):
                after_downturn = 'statistical' if base is not None and limit is not None and base <= limit and all(c.get('baseline_passed') for c in checks) else 'none'
            elif recomputed == 'statistical' and not all(c.get('baseline_passed') for c in checks):
                after_downturn = 'none'
        elif key.startswith('home') and recomputed == 'lstm' and downturn.get('lstm') is not None and downturn.get('statistical') is not None:
            if downturn['lstm'] > downturn['statistical']:
                after_downturn = 'statistical' if base is not None and limit is not None and base <= limit else 'none'
        result['forecasts'][key] = {
            'name': NAMES[key], 'unit': 'points' if key == 'stock' else '%', 'forecasts': len(r), 'stored_forecasts': stored.get('test_origins'),
            'lstm': lstm, 'stored_lstm': stored.get('lstm_error'), 'baseline': base, 'stored_baseline': stored.get('baseline_error'), 'limit': limit,
            'lstm_matches': same(lstm, stored.get('lstm_error'), close), 'baseline_matches': same(base, stored.get('baseline_error'), close),
            'method': after_downturn, 'stored_method': expected, 'method_matches': after_downturn == expected or (expected == 'none' and stored.get('reason', '').startswith('Insufficient')),
            'downturn_lstm': downturn.get('lstm'), 'downturn_baseline': downturn.get('statistical'),
            'lstm_closer': sum(1 for x in r if x['lstm_closer']), 'better_by': better_by(lstm, base),
            'periods': periods_of(meta, key), 'downturn_passed': downturn_passed(key, downturn, rules, stored),
            'range_check': stored.get('range_check'),
            'largest_lstm_miss': max((x['lstm_miss'] for x in r), default=None), 'largest_baseline_miss': max((x['baseline_miss'] for x in r), default=None)}
    result['all_match'] = not problems and all(f['lstm_matches'] and f['baseline_matches'] and f['method_matches'] for f in result['forecasts'].values() if f['stored_lstm'] is not None or f['lstm'] is not None)
    return result


def better_by(lstm, base):
    """How much smaller the LSTM's average miss is than the baseline's, as a percent of the baseline's miss (negative: the LSTM missed more)."""
    if lstm is None or base is None or base <= 0:
        return None
    return (base - lstm) / base * 100


def periods_of(meta, key):
    """The earlier test periods (each a separate refit on older data): how many the LSTM beat the baseline in, and each period's numbers."""
    past = meta.get('past_periods') or {}
    rows = [{'first': p['first'], 'last': p['last'], 'lstm': (p['series'].get(key) or {}).get('lstm'), 'baseline': (p['series'].get(key) or {}).get('baseline'),
             'lstm_better': (p['series'].get(key) or {}).get('lstm_better')} for p in past.get('periods') or [] if key in (p.get('series') or {})]
    tested = [r for r in rows if r['lstm'] is not None and r['baseline'] is not None]
    return {'beaten': sum(1 for r in tested if r['lstm_better']), 'tested': len(tested), 'rows': rows}


def downturn_passed(key, downturn, rules, stored=None):
    """Home values only: whether the method in use passed the downturn test (within the limit, and for the LSTM below the baseline);
    None when it does not apply. Models tested before the every-period rule: the LSTM missed no more than the baseline."""
    if not key.startswith('home') or downturn.get('lstm') is None or downturn.get('statistical') is None:
        return None
    check = next((c for c in (stored or {}).get('period_checks') or [] if c.get('downturn')), None)
    if check is not None:
        return bool(check['baseline_passed'] if (stored or {}).get('method') == 'statistical' else check['lstm_passed'])
    return downturn['lstm'] <= downturn['statistical']


def saved_record(root, version):
    """The newest Score check saved for a model (runtime/audit), with the test time from its file name. Its files may be gone; this copy is what is left."""
    folder = root / 'runtime' / 'audit'
    found = sorted(folder.glob(f'{version}-*.json')) if folder.is_dir() else []
    for path in reversed(found):
        try:
            result = json.loads(path.read_text(encoding='utf8'))
        except (OSError, ValueError):
            continue
        if result.get('forecasts'):
            stamp = path.stem[len(version) + 1:].rsplit('-v', 1)[0]
            tested = f'{stamp[:13]}:{stamp[13:15]}:{stamp[15:]}' if len(stamp) > 17 and stamp[10] == 'T' else stamp
            return dict(result, saved_as=path.name, tested_at=tested)
    return None


def cached(root, record):
    """audit(), kept on disk until the model is tested again (its frozen files never change)."""
    folder = root / 'runtime' / 'audit'
    meta = record['metadata_json']
    path = folder / f'{record["id"]}-{(meta.get("tested_at") or "untested").replace(":", "")}-v{VERSION}.json'
    if path.exists():
        try:
            return json.loads(path.read_text(encoding='utf8'))
        except ValueError:
            pass
    result = audit(root, record)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, default=str), encoding='utf8')
    except OSError:
        pass
    return result


def data_checks(data, meta):
    """What the frozen data holds, per series: months, gaps, types and value ranges, so nothing was lost or rounded on the way in."""
    out = {}
    for key in data['features']:
        values = data['series'].get(key, {})
        if not values:
            out[key] = {'months': 0}
            continue
        ordered = sorted(values)
        span = months_between(ordered[0], ordered[-1])
        nums = [values[m] for m in ordered]
        decimals = max((len(repr(float(v)).split('.')[1]) if '.' in repr(float(v)) else 0) for v in nums)
        out[key] = {'months': len(ordered), 'first': ordered[0], 'last': ordered[-1], 'gaps': [m for m in span if m not in values],
                    'types': sorted({type(v).__name__ for v in nums}), 'lowest': min(nums), 'highest': max(nums), 'most_decimals': decimals,
                    'non_finite': sum(1 for v in nums if not math.isfinite(float(v))),
                    'matches_record': (meta.get('data_coverage') or {}).get(key, {}).get('verified_months') in (None, len(ordered))}
    return out


def csv_rows(result):
    for key in TARGETS:
        for row in result['rows'].get(key, []):
            yield {k: row[k] for k in CSV_FIELDS}
