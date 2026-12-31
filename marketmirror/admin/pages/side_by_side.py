# /marketmirror/admin/pages/side_by_side.py
"""Side by side: the hybrid forecaster tested beside a tested model on the same periods, by the same rules. Admin only; nothing is published."""
import re

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse

from marketmirror.admin import ui
from marketmirror.core.model_names import name_of

TESTED_STATES = ('approved', 'candidate', 'retired', 'rejected')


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


def register(router, ctx):

    def tested(repo):
        return [m for m in repo.models() if m['state'] in TESTED_STATES and m['metadata_json'].get('admin_tested')]

    def default_model(models):
        approved = [m for m in models if m['state'] == 'approved']
        return (approved or models or [None])[0]

    def summary_table(result):
        rows = []
        for s in result['summary'].values():
            n = s['periods']
            unit = 'points' if s['name'].startswith('Stock') else '%'
            better = (s['hybrid_mean'] is not None and s['current_mean'] is not None and s['hybrid_mean'] < s['current_mean'])
            rows.append([ui.escape(s['name']), f'{s["current_passed"]} of {n}', f'{s["hybrid_passed"]} of {n}', number(s['current_mean'], unit), number(s['hybrid_mean'], unit),
                         ui.status_tag('Hybrid', 'ok') if better else (ui.status_tag('Current model', 'neutral') if s['hybrid_mean'] is not None else '—')])
        return ui.table(['Forecast', 'Current model passed', 'Hybrid passed', 'Current model average miss', 'Hybrid average miss', 'Smaller average miss'],
                        rows, 'Side-by-side summary')

    def period_table(period):
        rows = []
        for s in period['series'].values():
            unit = s['unit']
            rows.append([ui.escape(s['name']), number(s['current'], unit) + ' ' + verdict(s['current_passed'], s['current']),
                         number(s['hybrid'], unit) + ' ' + verdict(s['hybrid_passed'], s['hybrid']), number(s['baseline'], unit),
                         number(s['limit'], unit), coverage(s.get('range')), ui.escape(', '.join(f'{w:.2f}' for w in s.get('weights') or []) or '—')])
        table = ui.table(['Forecast', 'Current model', 'Hybrid', 'Baseline', 'Limit', 'Hybrid range check', 'LSTM weight by month (1 to 12)'], rows, period['name'])
        near = period.get('neighbors') or []
        if near:
            table += '<p class="note">Closest metro areas (similarity to San Diego): ' + ui.escape(', '.join(near)) + (' and more.' if len(near) >= 10 else '.') + '</p>'
        return table

    @router.get('/admin/side-by-side')
    def side_by_side_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        from marketmirror.forecasting import hybrid
        t = row['csrf']
        models = tested(repo)
        body = ui.heading('Side by side', 'The hybrid forecaster tested beside a tested model, on the same months and by the same rules. '
                          'This is a test only: the hybrid is never published and nothing here changes the model in use. '
                          + ui.info('How the hybrid works', '<p>A damped-trend formula makes the steady part of each forecast. A small LSTM learns only the formula\'s '
                                    'misses: the gap between what the formula expected each month and what really happened.</p>'
                                    '<p>For home values, the LSTM first learns from the metro areas whose FHFA price history moves most like San Diego\'s, then '
                                    'is fine-tuned on San Diego. Older index history (FHFA before 2000, the BLS rent indexes before 2015) is used to learn from; '
                                    'every score is on real Zillow months.</p>'
                                    '<p>Each forecast month\'s correction is scaled by a weight set on validation months only, so the forecast falls back to the '
                                    'formula wherever the LSTM has not helped. Five copies with different seeds are combined by their median. The lower and upper '
                                    'home tiers are the middle tier times each tier\'s ratio to it.</p>'
                                    '<p>A period passes when the 12-month error is within the limit and smaller than the baseline\'s, the same rule as the Test page.</p>'))
        if not models:
            body += ui.card('No tested model yet', '<p>Test a model first: the side-by-side test uses its periods and its saved scores.</p>', 'none')
            return ctx.page('Side by side', body, row, active='compare')
        chosen = default_model(models)
        options = ''.join(f'<option value="{ui.escape(m["id"])}"{" selected" if m is chosen else ""}>{ui.escape(name_of(m))} ({ui.escape(m["state"])})</option>' for m in models)
        busy = ctx.model_lock_reason() if hasattr(ctx, 'model_lock_reason') else None
        pick = (f'<label class="field"><span class="field-label">Model to compare with</span><select name="version">{options}</select></label>')
        body += ui.card('Run the side-by-side test', ui.form('side-by-side/run', t, 'Run side-by-side test', pick, 'primary', disabled_reason=busy)
                        + '<p class="note">Runs as one job in the queue, one copy at a time. It retrains the hybrid for every test period, so it takes a while.</p>', 'run')
        result = hybrid.latest(ctx.root)
        if not result:
            body += ui.card('No results yet', '<p>Run the side-by-side test to see the two methods compared.</p>', 'results')
            return ctx.page('Side by side', body, row, active='compare')
        head = (f'<p>Compared with model <strong>{ui.escape(result.get("reference_name") or result["reference"][:8])}</strong> · '
                f'{ui.when(result["made_at"])} · {result["settings"]["copies"]} copies · {result.get("neighbors_used", 0)} neighbor metro areas</p>')
        notes = ''.join(ui.message(ui.escape(n), 'warn') for n in result.get('notes') or [])
        body += ui.card('Summary', head + notes + summary_table(result), 'summary',
                        note='Passed: the periods where the 12-month error was within the limit and smaller than the baseline\'s. Average miss: the mean '
                             '12-month error over the periods, in percent for home values and rent and in points for stock returns.')
        for n, period in enumerate(result['periods'], 1):
            body += ui.card(period['name'], period_table(period), f'period-{n}')
        return ctx.page('Side by side', body, row, active='compare')

    @router.post('/admin/side-by-side/run')
    async def side_by_side_run(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        version = str(data.get('version', ''))
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(422, 'Choose a tested model.')
        found = next((m for m in tested(repo) if m['id'] == version), None)
        if found is None:
            raise HTTPException(422, 'Choose a tested model.')
        ctx.start_job(f'Side-by-side test (model {version[:8]})', ['side-by-side', version], stoppable=True, repo=repo)
        repo.event('admin', f'Side-by-side test queued against model {version[:8]}')
        return RedirectResponse('/admin/side-by-side#run', 303)
