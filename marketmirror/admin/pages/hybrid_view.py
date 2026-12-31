# /marketmirror/admin/pages/hybrid_view.py
"""The hybrid twin beside its model on Score check: each forecast's result in every test period, both measured the same way."""
from marketmirror.admin import ui


def number(value, unit):
    if value is None:
        return '—'
    return f'{value:.2f}{" pts" if unit == "points" else "%"}'


def verdict(passed, error):
    if error is None:
        return ui.status_tag('No result', 'neutral')
    return ui.status_tag('Passes', 'ok') if passed else ui.status_tag('Fails', 'bad')


def coverage(r):
    if not r or r.get('share') is None:
        return '—'
    return f'{r["inside"]} of {r["checked"]} ({r["share"]:.0%}; aim 90%)'


def counts(result):
    """How many forecasts passed every test period: (this model, its hybrid twin, forecasts with periods)."""
    rows = [s for s in result['summary'].values() if s['periods']]
    return sum(s['current_passed'] == s['periods'] for s in rows), sum(s['hybrid_passed'] == s['periods'] for s in rows), len(rows)


def short(result, version):
    """One line for the Test page, linking to the side-by-side view on Score check."""
    if not result:
        return ''
    model, twin, n = counts(result)
    return (f'<br><small>Hybrid twin: {twin} of {n} forecasts passed every period; this model {model} of {n}. '
            f'<a href="/admin/models/{ui.escape(version)}/evidence#twin">See side by side</a></small>')


def cell(result):
    """The Score check list's Hybrid twin column."""
    if not result:
        return ui.status_tag('Not made', 'neutral')
    model, twin, n = counts(result)
    kind = 'ok' if twin > model else ('bad' if twin < model else 'neutral')
    return ui.status_tag(f'Twin {twin} of {n}, model {model} of {n}', kind)


def summary(result):
    rows = []
    for s in result['summary'].values():
        unit = 'points' if s['name'].startswith('Stock') else '%'
        n = s['periods']
        smaller = s['hybrid_mean'] is not None and s['current_mean'] is not None and s['hybrid_mean'] < s['current_mean']
        rows.append([ui.escape(s['name']), f'{s["current_passed"]} of {n}', f'{s["hybrid_passed"]} of {n}', number(s['current_mean'], unit), number(s['hybrid_mean'], unit),
                     ui.status_tag('Hybrid twin', 'ok') if smaller else (ui.status_tag('This model', 'neutral') if s['current_mean'] is not None else '—')])
    return ui.table(['Forecast', 'This model passed', 'Hybrid twin passed', 'This model average miss', 'Hybrid twin average miss', 'Smaller average miss'], rows, 'Model and hybrid twin')


def period(p):
    rows = []
    for s in p['series'].values():
        unit = s['unit']
        rows.append([ui.escape(s['name']), number(s['current'], unit) + ' ' + verdict(s['current_passed'], s['current']),
                     number(s['hybrid'], unit) + ' ' + verdict(s['hybrid_passed'], s['hybrid']), number(s['baseline'], unit), number(s['limit'], unit),
                     coverage(s.get('range')), ui.escape(', '.join(f'{w:.2f}' for w in s.get('weights') or []) or '—')])
    out = ui.table(['Forecast', 'This model', 'Hybrid twin', 'Baseline', 'Limit', 'Twin range check', 'Twin LSTM weight by month (1 to 12)'], rows, p['name'])
    near = p.get('neighbors') or []
    if near:
        out += '<p class="note">Closest metro areas (similarity to San Diego): ' + ui.escape(', '.join(near)) + (' and more.' if len(near) >= 10 else '.') + '</p>'
    return out


def card(result):
    """Score check's side-by-side card for one model."""
    if not result:
        return ui.card('Side by side with the hybrid twin', '<p>No hybrid twin yet. Test this model again to make one: every test now trains the same model the hybrid '
                       'way too and scores both on the same periods.</p>', 'twin')
    notes = ''.join(ui.message(ui.escape(n), 'warn') for n in result.get('notes') or [])
    intro = (f'<p class="note">Made {ui.when(result["made_at"])} with the same data and seed as this model, scored on the same periods by the same rule: '
             'a period passes when the 12-month error is within the limit and smaller than the baseline\'s. The hybrid twin is for comparison only and is never '
             'used for the forecasts visitors see.</p>')
    body = intro + notes + summary(result) + ''.join(f'<h3>{ui.escape(p["name"])}</h3>' + period(p) for p in result['periods'])
    return ui.card('Side by side with the hybrid twin', body, 'twin',
                   note='Passed: the periods where the 12-month error was within the limit and smaller than the baseline\'s. Average miss: the mean 12-month error '
                        'over the periods, in percent for home values and rent and in points for stock returns.')
