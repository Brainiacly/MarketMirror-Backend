# /marketmirror/forecasting/blend.py
"""Manual blended forecast: tried by an administrator for a tested candidate when the LSTM did not qualify for a series.

The blend weights the LSTM most heavily and the baseline less (LSTM share 55% to 95%). The share is chosen on the validation
months only, then the blend is judged on the held-out test months by exactly the same rules as the LSTM: within the error
limit at the qualifying horizon and beating the baseline (or within the margin when that option is on), with the supported
period found the same way. A blend never counts as an LSTM pass, and the candidate still needs the administrator's approval.
"""
from datetime import datetime, timezone

import numpy as np

from marketmirror.forecasting import five_series as five
from marketmirror.forecasting.test_settings import HORIZONS, TestSettings

SHARES = tuple(round(x, 2) for x in np.arange(.55, .951, .05))
METHOD = 'blend'


def label(weight):
    """How a blend is named everywhere it is shown."""
    return f'Blend: {round(weight * 100):g}% LSTM, {round((1 - weight) * 100):g}% baseline'


def _mean(values):
    return float(np.mean(values)) if len(values) else None


def choose_share(net, a, settings, mean, sd, base, tr, va, key, horizon):
    """The LSTM share with the lowest error on the validation months at the qualifying horizon, and that error."""
    best = None
    for share in SHARES:
        found = five.recursive_errors(net, a, settings, mean, sd, base, tr, va, horizon, weights={key: share})[key]
        error = _mean(found[0])
        if error is not None and (best is None or error < best[1]):
            best = (share, error)
    return best


def judge(net, a, settings, mean, sd, base, va, key, share, rules, horizon, tol, enough_history):
    """Score the blend on the test months by the LSTM's rules; return its result and the supported period."""
    held = five.recursive_errors(net, a, settings, mean, sd, base, va, len(a), horizon, weights={key: share})[key]
    error, base_error = _mean(held[0]), _mean(held[1])
    limit = rules.effective_limit(key, horizon)
    eligible = bool(enough_history and error is not None and base_error is not None and five.within(error, limit, tol) and rules.beats(error, base_error))
    rows, supported, broken = [], 0, False
    for h in HORIZONS:
        found = five.recursive_errors(net, a, settings, mean, sd, base, va, len(a), h, weights={key: share})[key]
        e, b = _mean(found[0]), _mean(found[1])
        cap = rules.effective_limit(key, h)
        passed = bool(e is not None and e <= cap * rules.tolerance_factor and rules.beats(e, b))
        if passed and not broken:
            supported = h
        else:
            broken = True
        rows.append({'horizon_months': h, 'origins': int(len(found[0])), 'blend_error': e, 'baseline_error': b, 'limit': cap, 'tested': e is not None, 'passed': passed})
    return {'error': error, 'baseline_error': base_error, 'limit': limit, 'eligible': eligible, 'origins': int(len(held[0])), 'horizons': rows, 'supported_months': supported}


def candidates_for_blend(meta):
    """Series a blend can be tried for: tested, with enough data, and the LSTM did not qualify."""
    out = []
    for key in five.TARGETS:
        r = (meta.get('methods') or {}).get(key) or {}
        if r.get('error_limit') is not None and r.get('method') != 'lstm' and not r.get('lstm_eligible'):
            out.append(key)
    return out


def try_blend(repo, version, progress=print, stop_requested=None):
    """Try a blend for every series of a tested candidate whose LSTM did not qualify, and save the evidence."""
    from marketmirror.data import prepared_market
    from marketmirror.database import model_store
    record = next((m for m in repo.models() if m['id'] == version), None)
    if record is None or record['state'] != 'candidate':
        raise ValueError('Choose a tested candidate. A model in use or an earlier version cannot be changed.')
    meta = dict(record['metadata_json'])
    if not meta.get('admin_tested'):
        raise ValueError('Test this candidate first. A blend is tried only after the LSTM has been tested.')
    keys = candidates_for_blend(meta)
    if not keys:
        raise ValueError('Every series either uses the LSTM already or has too little data to test, so there is nothing to blend.')
    net, settings, frozen, a, tr, va, mean, sd, base = prepared_market.read_projection_model(record)
    rules = TestSettings(**{k: v for k, v in (meta.get('test_settings') or {}).items() if k in TestSettings.__dataclass_fields__})
    tol = rules.tolerance / 100
    methods = {k: dict(v) for k, v in (meta.get('methods') or {}).items()}
    progress('Blend: test rules are the ones saved with this model\'s test (' + rules.rule_text() + ')')
    for key in keys:
        if stop_requested and stop_requested():
            raise five.Canceled('Blend canceled. Nothing was saved; the candidate is as it was.')
        r = methods[key]
        horizon = int(r.get('horizon_months') or 12)
        chosen = choose_share(net, a, settings, mean, sd, base, tr, va, key, horizon)
        if chosen is None:
            r.update(blend_tried=True, blend_reason='No validation months to choose a blend share from.')
            progress(f'Blend {key}: no validation months')
            continue
        share, validation_error = chosen
        enough = len(frozen['series'].get(key, {})) >= 120 if key.startswith('home') else True
        result = judge(net, a, settings, mean, sd, base, va, key, share, rules, horizon, tol, enough)
        unit = 'points' if key == 'stock' else '%'
        r.update(blend_tried=True, blend_weight=share, blend_validation=validation_error, blend_error=result['error'], blend_eligible=result['eligible'],
                 blend_horizons=result['horizons'], blend_supported_months=result['supported_months'],
                 blend_residual_quantile=None if r.get('lstm_residual_quantile') is None or r.get('baseline_residual_quantile') is None
                 else share * r['lstm_residual_quantile'] + (1 - share) * r['baseline_residual_quantile'])
        if result['eligible']:
            r.update(method=METHOD, horizons=result['horizons'], supported_months=result['supported_months'], residual_quantile=r['blend_residual_quantile'],
                     reason=f'{label(share)} (chosen on validation months). Its {horizon}-month error {result["error"]:.2f} is within the {result["limit"]:g} {unit} limit '
                            f'and {rules.rule_text()} ({result["baseline_error"]:.2f}). This is a blend, not an LSTM pass.')
            r['blend_reason'] = 'Qualified'
        else:
            why = ('there were no test months to score it on' if result['error'] is None
                   else f'its {horizon}-month error {result["error"]:.2f} is not {rules.rule_text()} ({result["baseline_error"]:.2f})' if not rules.beats(result['error'], result['baseline_error'])
                   else f'its {horizon}-month error {result["error"]:.2f} is over the {result["limit"]:g} {unit} limit' if not five.within(result['error'], result['limit'], tol)
                   else 'home values need at least 120 verified months')
            r['blend_reason'] = f'{label(share)} did not qualify: {why}.'
        progress(f'Blend {key}: {r["blend_reason"]}')
    meta['methods'] = methods
    meta['blend_tried_at'] = datetime.now(timezone.utc).isoformat()
    meta['eligible'] = bool(meta.get('eligible') or (meta.get('artifact_reproduced') and (meta.get('input_tests') or {}).get('passed', True)
                                                     and any(v.get('method') == METHOD for v in methods.values())))
    with repo.engine.begin() as c:
        if model_store.set_meta(c, version, meta, state='candidate') != 1:
            raise ValueError('The candidate changed while the blend was being tried. Nothing was saved.')
    used = [k for k, v in methods.items() if v.get('method') == METHOD]
    progress('Blend finished: ' + (', '.join(used) + ' now use a blend' if used else 'no series qualified with a blend') + '. Approve the candidate on Testing to put it in use.')
    return meta
