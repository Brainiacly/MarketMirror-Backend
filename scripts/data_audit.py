# /scripts/data_audit.py
"""Read-only audit of every stored value, saved download and model's frozen training data; run: .venv/bin/python -m scripts.data_audit"""
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Plausible ranges by series, in the units the database stores (dollars, percent points, index levels, monthly return as a fraction).
RANGES = {'home': (30_000, 5_000_000), 'home_lower': (20_000, 4_000_000), 'home_upper': (40_000, 10_000_000), 'rent': (200, 20_000),
          'rate30': (1, 25), 'rate15': (1, 25), 'cpi': (5, 1_000), 'stock': (-.6, .6), 'fhfa': (10, 2_000),
          'yield10': (-1, 20), 'unemployment_sd': (0, 40), 'gas_west': (.2, 10), 'treasury_long': (0, 20), 'cape': (1, 100), 'dividend_yield': (0, 20)}
# Stock returns allow +/-60% because August 1932 really rose about 51%.
# Known gaps in the real data: FHFA San Diego is quarterly, and BLS published no October 2025 figures (government shutdown).
QUARTERLY = {'fhfa'}
# Prices really jumped over 5% a month during World War I and its aftermath, so CPI jumps are checked from 1921 on.
JUMPS_FROM = {'cpi': '1921-01'}
# Single months with real jumps: July 1946, when wartime price controls ended (CPI 18.7 to 19.8).
KNOWN_JUMPS = {('cpi', '1946-07')}
KNOWN_MISSING = {'2025-10'}
# A month-to-month change bigger than this share is flagged as a possible jump or unit mix-up (stock returns are not checked this way).
JUMP = {'home': .08, 'home_lower': .08, 'home_upper': .08, 'rent': .10, 'cpi': .05, 'fhfa': .08}
MONTH = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')
counts = defaultdict(int)


def say(level, text):
    counts[level] += 1
    print(f'{level:4} {text}')


def months_between(a, b):
    ya, ma = map(int, a.split('-'))
    yb, mb = map(int, b.split('-'))
    return (yb - ya) * 12 + mb - ma


def check_values(key, rows):
    """Every value is a finite number in its range, months are YYYY-MM, one per month and region, and no sudden jumps or gaps."""
    bad_type = [r for r in rows if isinstance(r['value'], (str, bool)) or not isinstance(r['value'], (int, float))]
    bad_num = [r for r in rows if r not in bad_type and not math.isfinite(float(r['value']))]
    bad_month = [r for r in rows if not MONTH.match(str(r['month']))]
    seen = defaultdict(int)
    for r in rows:
        seen[(r['region'], r['month'])] += 1
    dupes = [k for k, n in seen.items() if n > 1]
    for name, found in (('values that are not numbers', bad_type), ('values that are not finite', bad_num), ('months not written YYYY-MM', bad_month)):
        if found:
            say('FAIL', f'{key}: {len(found)} {name}, first: {found[0]["month"]} = {found[0]["value"]!r}')
    if dupes:
        say('FAIL', f'{key}: {len(dupes)} months stored twice, first: {dupes[0]}')
    good = sorted((r for r in rows if r not in bad_type and r not in bad_num and r not in bad_month), key=lambda r: (r['region'], r['month']))
    low, high = RANGES.get(key, (-math.inf, math.inf))
    out = [r for r in good if not low <= float(r['value']) <= high]
    if out:
        say('FAIL', f'{key}: {len(out)} values outside {low:g} to {high:g} (wrong units?), first: {out[0]["month"]} = {out[0]["value"]:g}')
    jumps, gaps = [], []
    for a, b in zip(good, good[1:]):
        if a['region'] != b['region']:
            continue
        step = months_between(a['month'], b['month'])
        skipped = {f'{int(a["month"][:4]) + (int(a["month"][5:]) + i - 1) // 12}-{(int(a["month"][5:]) + i - 1) % 12 + 1:02}' for i in range(1, step)}
        if step > 1 and not (key in QUARTERLY and step == 3) and not skipped <= KNOWN_MISSING:
            gaps.append((a['month'], b['month'], step - 1))
        if key in JUMP and step == 1 and b['month'] >= JUMPS_FROM.get(key, '') and (key, b['month']) not in KNOWN_JUMPS and float(a['value']) > 0 and abs(float(b['value']) / float(a['value']) - 1) > JUMP[key]:
            jumps.append((b['month'], float(a['value']), float(b['value'])))
    if gaps:
        say('WARN', f'{key}: {len(gaps)} gaps, {sum(g[2] for g in gaps)} missing months in all; first after {gaps[0][0]} ({gaps[0][2]} missing)')
    if jumps:
        m, a, b = jumps[0]
        say('WARN', f'{key}: {len(jumps)} month-to-month changes over {JUMP[key]:.0%}; first {m}: {a:,.6g} to {b:,.6g}')
    if key == 'stock' and good and abs(sum(float(r['value']) for r in good) / len(good)) > .05:
        say('FAIL', f'stock: the average monthly return is over 5%; returns may be stored as percent instead of a fraction')
    if good and not (out or bad_type or bad_num or bad_month or dupes):
        say('OK', f'{key}: {len(good):,} values, {good[0]["month"]} to {good[-1]["month"]}, all numbers within {low:g} to {high:g}')
    return {(r['region'], r['month']): float(r['value']) for r in good}


def check_download(key, adapter, sha, stored, root):
    """Re-read the saved download for this source and compare every value with what is stored."""
    raw = root / 'runtime' / 'raw' / f'{sha}.bin'
    if not sha or not raw.is_file():
        say('WARN', f'{key}: the saved download ({str(sha)[:12]}) is not on disk, so it cannot be re-read')
        return
    try:
        rows = adapter.parse(raw.read_bytes())
    except Exception as exc:
        say('FAIL', f'{key}: the saved download no longer parses: {type(exc).__name__}: {exc}')
        return
    parsed = {(r['region'], r['month']): float(r['value']) for r in rows if r['source'] == key}
    missing = [k for k in parsed if k not in stored]
    differ = [(k, parsed[k], stored[k]) for k in parsed if k in stored and not math.isclose(parsed[k], stored[k], rel_tol=1e-9, abs_tol=1e-12)]
    if differ:
        (region, month), a, b = differ[0]
        say('WARN', f'{key}: {len(differ)} stored values differ from the saved download (revisions held or accepted?); first {month}: file {a:,.6g}, stored {b:,.6g}')
    if missing:
        say('FAIL', f'{key}: {len(missing)} months in the download are not stored; first {missing[0][1]}')
    if not differ and not missing:
        say('OK', f'{key}: all {len(parsed):,} values in the saved download match the database')


def check_model(m, verified, root):
    """The model's frozen training file: the same values as the verified data, no estimated months, and the test months last and untouched."""
    meta = m['metadata_json']
    name = meta.get('display_name') or m['id'][:8]
    path = meta.get('training_data_path')
    if not path or not (root / path).is_file():
        say('WARN', f'model {name} ({m["state"]}): no frozen training file on disk')
        return
    frozen = json.loads((root / path).read_text(encoding='utf-8'))
    months, series, features = frozen.get('months', []), frozen.get('series', {}), frozen.get('features', [])
    tr, va = (frozen.get('split') or [None, None])
    if not months or tr is None:
        say('FAIL', f'model {name}: the frozen file has no months or no split')
        return
    texts = [(k, mo, v) for k, s in series.items() for mo, v in s.items() if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)]
    if texts:
        say('FAIL', f'model {name}: {len(texts)} frozen values are not finite numbers; first {texts[0]}')
    differ, extra = [], []
    for k, s in series.items():
        region = 'San Diego, CA' if k in ('home', 'home_lower', 'home_upper', 'rent') else 'US'
        for mo, v in s.items():
            have = verified.get(k, {}).get((region, mo))
            if have is None:
                extra.append((k, mo))
            elif isinstance(v, (int, float)) and not math.isclose(v, have, rel_tol=1e-9, abs_tol=1e-12):
                differ.append((k, mo, v, have))
    if extra:
        say('FAIL', f'model {name}: {len(extra)} frozen values have no verified value (estimated or deleted data used for training?); first {extra[0]}')
    if differ:
        k, mo, v, have = differ[0]
        say('WARN', f'model {name}: {len(differ)} frozen values differ from today\'s verified data (later revisions); first {k} {mo}: frozen {v:,.6g}, now {have:,.6g}')
    test = months[va:]
    order_ok = 0 < tr < va < len(months) and months == sorted(months)
    test_meta = (meta.get('evaluation_policy') or {}).get('test_months')
    if not order_ok:
        say('FAIL', f'model {name}: the training, checking and test months are not in time order ({tr}, {va}, {len(months)})')
    elif test_meta is not None and list(test_meta) != list(test):
        say('FAIL', f'model {name}: the recorded test months do not match the frozen split')
    else:
        say('OK', f'model {name} ({m["state"]}): learns from {months[0]} to {months[tr - 1]}, checks on {months[tr]} to {months[va - 1]}, '
                  f'tested on {test[0]} to {test[-1]} ({len(test)} months); inputs: {", ".join(features)}')
    if not extra and not texts:
        say('OK', f'model {name}: every frozen value is a verified number ({sum(len(s) for s in series.values()):,} values)')


def main():
    from marketmirror.core.config import database_url, ROOT
    from marketmirror.database.repository import Repository
    from marketmirror.database import read
    from marketmirror.data.providers import adapters as market_adapters
    from marketmirror.data import indicators
    repo = Repository.connect(database_url())
    rows = repo.rows(read.all_observations())
    by_key = defaultdict(list)
    for r in rows:
        by_key[r['source']].append(r)
    print(f'Data audit: {len(rows):,} stored values in {len(by_key)} series. Nothing is changed.')
    verified = {key: check_values(key, found) for key, found in sorted(by_key.items())}
    shas = {s['key']: s['sha256'] for s in repo.rows(read.source_rows())}
    for adapter in list(market_adapters()) + list(indicators.adapters()):
        if adapter.key in verified:
            check_download(adapter.key, adapter, shas.get(adapter.key), verified[adapter.key], ROOT)
        else:
            say('WARN', f'{adapter.key}: nothing stored yet')
    for m in repo.models():
        check_model(m, verified, ROOT)
    print(f'Done: {counts["OK"]} OK, {counts["WARN"]} WARN, {counts["FAIL"]} FAIL')
    repo.engine.dispose()
    return 1 if counts['FAIL'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
