# /marketmirror/forecasting/standings.py
"""How every tested model (and each one's hybrid twin) stands against every other one: section by section, then overall, in plain words.

A section is one forecast in one test period: the newest held-out months, each earlier period, and the housing downturn. Only models
tested on the same months are compared in a section. Lower average miss is better; passing means within the limit and beating the baseline."""
from dataclasses import fields

from marketmirror.forecasting import test_settings as tests_config

NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}
KEYS = ('home', 'home_lower', 'home_upper', 'rent', 'stock')
KINDS = {'holdout': 'newest test months', 'earlier': 'earlier period', 'downturn': 'housing downturn'}


def rules(meta):
    known = {f.name for f in fields(tests_config.TestSettings)}
    saved = {k: v for k, v in (meta.get('test_settings') or {}).items() if k in known}
    try:
        return tests_config.TestSettings(**saved)
    except (TypeError, ValueError):
        return tests_config.TestSettings()


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float('inf') else None


def _passes(miss, base, limit, test):
    return miss is not None and base is not None and limit is not None and miss <= limit and test.beats(miss, base)


def model_sections(meta):
    """Each section's result for one model, from what its test saved."""
    test, out = rules(meta), {}
    methods = meta.get('methods') or {}
    split = meta.get('split_months') or {}
    for k in KEYS:
        m = methods.get(k) or {}
        miss, base, limit = _number(m.get('lstm_error')), _number(m.get('baseline_error')), _number(m.get('error_limit'))
        if miss is not None:
            out[(k, 'holdout', split.get('first') or '')] = {'miss': miss, 'limit': limit, 'passed': _passes(miss, base, limit, test), 'last': split.get('last') or ''}
    for p in (meta.get('past_periods') or {}).get('periods') or []:
        for k, v in (p.get('series') or {}).items():
            miss = _number(v.get('lstm'))
            if k in KEYS and miss is not None:
                limit = _number(v.get('limit'))
                out[(k, 'earlier', p.get('first') or '')] = {'miss': miss, 'limit': limit, 'passed': _passes(miss, _number(v.get('baseline')), limit, test), 'last': p.get('last') or ''}
    d = meta.get('downturn_evaluation') or {}
    for k, v in (d.get('series') or {}).items():
        miss = _number(v.get('lstm'))
        if k in KEYS and miss is not None:
            limit = _number((methods.get(k) or {}).get('error_limit'))
            out[(k, 'downturn', d.get('first') or '')] = {'miss': miss, 'limit': limit, 'passed': _passes(miss, _number(v.get('statistical')), limit, test), 'last': d.get('last') or ''}
    return out


def twin_sections(result):
    """Each section's result for a model's hybrid twin, from its saved side-by-side record."""
    out = {}
    for p in (result or {}).get('periods') or []:
        kind = p.get('kind')
        if kind not in KINDS:
            continue
        first = '' if kind == 'holdout' else (p.get('first') or '')
        for k, v in (p.get('series') or {}).items():
            miss = _number(v.get('hybrid'))
            if k in KEYS and miss is not None:
                out[(k, kind, first)] = {'miss': miss, 'limit': _number(v.get('limit')), 'passed': bool(v.get('hybrid_passed')), 'last': p.get('last') or ''}
    return out


def entries(models, twin_of):
    """Everyone in the comparison: each tested model, and its twin when it has one. models: (id, name, meta); twin_of(id) gives the saved twin record or None."""
    out, seen = [], set()
    for ident, name, meta in models:
        name = name if name not in seen else f'{name} ({ident[:6]})'
        seen.add(name)
        own = model_sections(meta)
        holdout_first = next((key[2] for key in own if key[1] == 'holdout'), '')
        out.append({'id': ident, 'name': name, 'twin': False, 'sections': own})
        twin = twin_sections(twin_of(ident))
        if twin:
            out.append({'id': ident, 'name': f'{name} (hybrid twin)', 'twin': True,
                        'sections': {((k, kind, holdout_first) if kind == 'holdout' else (k, kind, first)): v for (k, kind, first), v in twin.items()}})
    return out


def section_name(key, last=''):
    k, kind, first = key
    when = f' {first} to {last}' if first and last else (f' from {first}' if first else '')
    return f'{NAMES[k]}, {KINDS[kind]}{when}'


def _ordinal(n):
    return f'{n}{"th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")}'


def _miss(k, value):
    return f'{value:.2f} points' if k == 'stock' else f'{value:.2f}%'


def _list(names):
    names = list(names)
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def compare(people):
    """Ranks and plain-English lines. Returns {'order': [...], 'by': {name: {...}}} with each entry's sections, head-to-head record and overall place."""
    sections = {}
    for e in people:
        for key, r in e['sections'].items():
            sections.setdefault(key, []).append((e['name'], r))
    by = {e['name']: {'entry': e, 'lines': [], 'places': [], 'passed': 0, 'tested': 0, 'versus': {}, 'kinds': {k: [] for k in KINDS}} for e in people}
    for key in sorted(sections, key=lambda x: (KEYS.index(x[0]), list(KINDS).index(x[1]), x[2])):
        rows = sorted(sections[key], key=lambda x: x[1]['miss'])
        k = key[0]
        for place, (name, r) in enumerate(rows, 1):
            me = by[name]
            me['tested'] += 1
            me['passed'] += bool(r['passed'])
            me['places'].append((place, len(rows)))
            # Each category scores 0 to 100: half for passing, half for how many of the others it missed less than.
            me['kinds'][key[1]].append(50 * bool(r['passed']) + (50 * (len(rows) - place) / (len(rows) - 1) if len(rows) > 1 else 25))
            condition = 'passed' if r['passed'] else 'did not pass'
            limit = f' (limit {_miss(k, r["limit"])})' if r['limit'] is not None else ''
            better = [f'{n} ({_miss(k, o["miss"])})' for n, o in rows if o['miss'] > r['miss']]
            worse = [f'{n} ({_miss(k, o["miss"])})' for n, o in rows if o['miss'] < r['miss']]
            tied = [n for n, o in rows if o['miss'] == r['miss'] and n != name]
            if len(rows) == 1:
                standing = 'No other model was tested on these months.'
            else:
                standing = f'{_ordinal(place)} of {len(rows)}.'
                if better:
                    standing += f' Missed less than {_list(better)}.'
                if worse:
                    standing += f' Missed more than {_list(worse)}.'
                if tied:
                    standing += f' Tied with {_list(tied)}.'
            me['lines'].append({'section': section_name(key, r.get('last')), 'miss': r['miss'], 'passed': bool(r['passed']), 'place': place, 'of': len(rows),
                                'text': f'Missed by {_miss(k, r["miss"])} on average and {condition}{limit}. {standing}'})
            for other, o in rows:
                if other == name:
                    continue
                record = me['versus'].setdefault(other, [0, 0, 0])
                record[0 if r['miss'] < o['miss'] else 1 if r['miss'] > o['miss'] else 2] += 1
    for me in by.values():
        me['score'] = (sum((of - place) / (of - 1) for place, of in me['places'] if of > 1) / max(1, sum(1 for _, of in me['places'] if of > 1))) if me['places'] else 0.0
    for me in by.values():
        me['ratings'] = {k: (round(sum(v) / len(v)) if v else None) for k, v in me['kinds'].items()}
        rated = [v for v in me['ratings'].values() if v is not None]
        me['overall'] = round(sum(rated) / len(rated)) if rated else 0
    order = sorted(by, key=lambda n: (-by[n]['overall'], -by[n]['passed'], n))
    for place, name in enumerate(order, 1):
        me = by[name]
        me['overall_place'] = place
        heads = []
        for other in order:
            if other == name or other not in me['versus']:
                continue
            won, lost, tie = me['versus'][other]
            shared = won + lost + tie
            verdict = 'ahead of' if won > lost else 'behind' if lost > won else 'level with'
            heads.append({'other': other, 'won': won, 'lost': lost, 'tied': tie,
                          'text': f'{verdict.capitalize()} {other}: missed less in {won} of {shared} shared sections' + (f', more in {lost}' if lost else '') + (f', tied in {tie}' if tie else '') + '.'})
        me['head_to_head'] = heads
        ahead = sum(1 for h in heads if h['won'] > h['lost'])
        me['summary'] = (f'{_ordinal(place)} of {len(order)} overall. Passed {me["passed"]} of {me["tested"]} sections'
                         + (' (every one).' if me['tested'] and me['passed'] == me['tested'] else '.')
                         + (f' Ahead of {ahead} of the {len(heads)} others it shares sections with.' if heads else ' No other model shares its test months yet.')
                         + ('' if me['tested'] and me['passed'] == me['tested'] else ' A forecast is only used when it passes every one of its sections, so the ones it missed would fall back to the baseline or not be shown.'))
    return {'order': order, 'by': by}


def qualifying(meta):
    """How many forecasts a model can serve with its LSTM (they passed their test); the model in use is judged the same way."""
    return sum(1 for r in ((meta or {}).get('methods') or {}).values() if isinstance(r, dict) and r.get('method') == 'lstm')


def replacement_marks(result, metas, in_use):
    """Which models beat the model in use, best first: ** for the candidate for replacement, * for the runner-up. A model beats it when more of
    its forecasts qualify, or as many qualify and its overall rating is higher (when the model in use is rated on the same tests). Hybrid twins
    are compared too but never marked, because a twin is not a model that can be put in use. The marked models move to the top of the order."""
    if not result or not in_use:
        return result
    mine = metas.get(in_use, {})
    base_q = qualifying(mine)
    base_rating = next((me['overall'] for me in result['by'].values() if me['entry']['id'] == in_use and not me['entry']['twin']), None)
    better = []
    for name in result['order']:
        me = result['by'][name]
        entry = me['entry']
        if entry['twin'] or entry['id'] == in_use:
            continue
        q = qualifying(metas.get(entry['id'], {}))
        if q > base_q or (q == base_q and base_rating is not None and me['overall'] > base_rating):
            better.append((q, me['overall'], name))
    better.sort(key=lambda b: (-b[0], -b[1]))
    marks = {}
    for i, (_, _, name) in enumerate(better[:2]):
        marks[name] = '**' if i == 0 else '*'
        result['by'][name]['mark'] = marks[name]
        result['by'][name]['summary'] = ('Candidate for replacement: better than the model in use. ' if i == 0 else 'Runner-up: also better than the model in use. ') + result['by'][name]['summary']
    result['marks'] = marks
    result['in_use_rated'] = base_rating is not None
    result['order'] = [n for _, _, n in better[:2]] + [n for n in result['order'] if n not in marks]
    return result
