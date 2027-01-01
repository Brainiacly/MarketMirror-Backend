# /marketmirror/admin/pages/audit.py
"""Score check: every number behind each tested model's scores, shown on screen and recomputed from the model's frozen files."""
import csv
import io
import re

from fastapi import HTTPException, Request
from fastapi.responses import Response

from marketmirror.admin import ui
from marketmirror.core.model_names import name_of

TESTED_STATES = ('approved', 'candidate', 'retired', 'rejected')


def number(value, places=2, unit=''):
    if value is None:
        return '—'
    return f'{value:,.{places}f}{unit}'


def money(value):
    return '—' if value is None else f'${value:,.0f}'


def tick(ok):
    return ui.status_tag('Matches', 'ok') if ok else ui.status_tag('Different', 'bad')


def method_name(method):
    return {'lstm': 'LSTM', 'statistical': 'Baseline', 'none': 'Not forecast'}.get(method, method or '—')


def checked(root, record):
    from marketmirror.forecasting import evidence
    return evidence.cached(root, record)


def against_baseline(f):
    """The LSTM's average miss compared with the baseline's, in plain words."""
    b = f.get('better_by')
    if b is None:
        return '—'
    return ui.status_tag(f'{b:.1f}% smaller miss', 'ok') if b > 0 else ui.status_tag(f'{-b:.1f}% larger miss', 'neutral') if b < 0 else ui.status_tag('Same miss', 'neutral')


def earlier(f):
    p = f.get('periods') or {}
    return f'{p["beaten"]} of {p["tested"]}' if p.get('tested') else '—'


def downturn_cell(f):
    d = f.get('downturn_passed')
    return '—' if d is None else ui.status_tag('Pass', 'ok') if d else ui.status_tag('Miss', 'bad')


def summary_table(result):
    rows = []
    for f in result['forecasts'].values():
        unit = ' pts' if f['unit'] == 'points' else '%'
        rows.append([ui.escape(f['name']), f'{f["forecasts"]}',
                     f'{number(f["lstm"], 4, unit)}<br><span class="hint">saved {number(f["stored_lstm"], 4, unit)}</span>',
                     f'{number(f["baseline"], 4, unit)}<br><span class="hint">saved {number(f["stored_baseline"], 4, unit)}</span>',
                     number(f['limit'], 2, unit), f'{f["lstm_closer"]} of {f["forecasts"]}', against_baseline(f), earlier(f), downturn_cell(f),
                     f'{method_name(f["method"])}<br><span class="hint">saved {method_name(f["stored_method"])}</span>',
                     tick(f['lstm_matches'] and f['baseline_matches'] and f['method_matches'])])
    return ui.table(['Forecast', 'Forecasts checked', 'LSTM average miss', 'Baseline average miss', 'Limit', 'LSTM closer', 'LSTM vs baseline', 'Earlier periods won', 'Downturn', 'Method used', 'Check'], rows, 'Recomputed scores')


def data_table(result):
    from marketmirror.data import indicators
    rows = []
    for key, d in result['data'].items():
        if not d.get('months'):
            rows.append([ui.escape(indicators.names([key])[0] if key not in ('home', 'rent', 'stock', 'home_lower', 'home_upper') else key), '0', '—', '—', '—', '—', '—'])
            continue
        name = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}.get(key) or (indicators.names([key]) or [key])[0]
        gaps = d['gaps']
        rows.append([ui.escape(name), f'{d["months"]:,}', f'{ui.escape(d["first"])} to {ui.escape(d["last"])}',
                     ui.status_tag('None', 'ok') if not gaps else ui.status_tag(f'{len(gaps)} missing', 'warn') + f'<br><span class="hint">{ui.escape(", ".join(gaps[:6]))}{" …" if len(gaps) > 6 else ""}</span>',
                     f'{ui.escape(", ".join(d["types"]))}, up to {d["most_decimals"]} decimals', f'{d["lowest"]:,.6g} to {d["highest"]:,.6g}',
                     tick(d['matches_record'] and not d['non_finite'])])
    return ui.table(['Series', 'Months', 'From – to', 'Gaps', 'Stored as', 'Lowest to highest', 'Check'], rows, 'Frozen data')


def rows_table(key, rows):
    level = key != 'stock'
    out = []
    for r in rows:
        if level:
            out.append([ui.escape(r['forecast_made_after']), ui.escape(r['target_month']), money(r['start_value']), money(r['actual_value']), money(r['lstm_value']),
                        money(r['baseline_value']), number(r['lstm_miss'], 2, '%'), number(r['baseline_miss'], 2, '%'),
                        ui.status_tag('LSTM', 'ok') if r['lstm_closer'] else ui.status_tag('Baseline', 'neutral')])
        else:
            out.append([ui.escape(r['forecast_made_after']), ui.escape(r['target_month']), '—', number(r['actual_value'] * 100, 2, '%'), number(r['lstm_value'] * 100, 2, '%'),
                        number(r['baseline_value'] * 100, 2, '%'), number(r['lstm_miss'], 2, ' pts'), number(r['baseline_miss'], 2, ' pts'),
                        ui.status_tag('LSTM', 'ok') if r['lstm_closer'] else ui.status_tag('Baseline', 'neutral')])
    heads = (['Made after', 'Forecast for', 'Start value', 'Real value', 'LSTM guess', 'Baseline guess', 'LSTM miss', 'Baseline miss', 'Closer']
             if level else ['Made after', 'Forecast for', '—', 'Real return', 'LSTM guess', 'Baseline guess', 'LSTM miss', 'Baseline miss', 'Closer'])
    return ui.table(heads, out, 'Each forecast')


def worked_example(result):
    """One forecast worked through in plain numbers, so anyone can check the formula by hand."""
    rows = (result['rows'] or {}).get('home') or []
    if not rows:
        return ''
    r = rows[0]
    return (f'<p><strong>Worked example, home values (middle).</strong> After {ui.escape(r["forecast_made_after"])} the value was {money(r["start_value"])}. '
            f'Twelve months later ({ui.escape(r["target_month"])}) it was really {money(r["actual_value"])}. '
            f'The LSTM guessed {money(r["lstm_value"])}: a miss of |{money(r["lstm_value"])} − {money(r["actual_value"])}| ÷ {money(r["actual_value"])} = {number(r["lstm_miss"], 2, "%")}. '
            f'The baseline guessed no change ({money(r["baseline_value"])}): a miss of {number(r["baseline_miss"], 2, "%")}. '
            f'The score is the average of all {len(rows)} such misses.</p>')


def standings_for(root, models, in_use=None):
    """The comparison of the tested models. in_use: the record of the model in use, so models that beat it are marked and brought to the top."""
    from marketmirror.forecasting import hybrid, standings
    people = standings.entries([(m['id'], name_of(m), m['metadata_json']) for m in models], lambda i: hybrid.for_model(root, i))
    result = standings.compare(people) if people else None
    if result and in_use:
        metas = {m['id']: m['metadata_json'] for m in models}
        metas[in_use['id']] = in_use['metadata_json']
        result = standings.replacement_marks(result, metas, in_use['id'])
    return result


def in_use_of(repo):
    return next((m for m in repo.models() if m['state'] == 'approved'), None)


def _sections_list(me):
    items = ''.join(f'<li><strong>{ui.escape(line["section"])}</strong> {ui.status_tag("Pass", "ok") if line["passed"] else ui.status_tag("Miss", "bad")} '
                    f'{ui.escape(line["text"])}</li>' for line in me['lines'])
    heads = ''.join(f'<li>{ui.escape(h["text"])}</li>' for h in me['head_to_head'])
    return (f'<p>{ui.escape(me["summary"])}</p>'
            + (f'<h4>Against each other model</h4><ul class="standing-list">{heads}</ul>' if heads else '')
            + f'<h4>Section by section</h4><ul class="standing-list">{items}</ul>')


def standings_card(result, only=None):
    """How the models compare: the overall order, then for each model (or only one) its place in every section and against every other model."""
    if not result or not result['order']:
        return ''
    rows = []
    for name in result['order']:
        me = result['by'][name]
        r = me['ratings']
        cell = lambda v: '—' if v is None else f'{v}'
        mark = me.get('mark')
        label = (f'<strong class="replace-mark" title="{"Candidate for replacement" if mark == "**" else "Runner-up"}">{mark}</strong> ' if mark else '') + ui.escape(name)
        rows.append([f'{me["overall_place"]}', label, f'<strong>{me["overall"]}</strong>', cell(r['holdout']), cell(r['earlier']), cell(r['downturn']),
                     f'{me["passed"]} of {me["tested"]}', ui.escape(me['summary'])])
    table = ui.table(['Place', 'Model', 'Overall (0–100)', 'Newest test', 'Earlier periods', 'Downturn', 'Sections passed', 'In plain words'], rows, 'How the models compare')
    note = ('A section is one forecast in one test period: the newest test months, each earlier period and the housing downturn. '
            'Each category is rated 0 to 100: half for passing its sections, half for missing less than the other models in them. Overall is the average of the three, and sets the order. '
            'Only models tested on the same months are compared in a section. A hybrid twin counts as its own entry. '
            '** marks the candidate for replacement and * the runner-up: models better than the one in use (more forecasts that qualify, or as many and a higher overall rating). '
            'They are listed first. A hybrid twin is never marked, because it cannot be put in use.')
    if only:
        names = [n for n in result['order'] if result['by'][n]['entry']['id'] == only]
        detail = ''.join(f'<h3>{ui.escape(n)}</h3>' + _sections_list(result['by'][n]) for n in names)
        return ui.card('How this model compares', table + detail, 'standing', note=note)
    detail = ''.join(f'<details class="review"><summary>{ui.escape(n)}: {result["by"][n]["overall_place"]} of {len(result["order"])}</summary>'
                     f'{_sections_list(result["by"][n])}</details>' for n in result['order'])
    return ui.card('How the models compare', table + detail, 'standing', note=note)


def register(router, ctx):

    def tested_models(repo):
        return [m for m in repo.models() if m['state'] in TESTED_STATES and m['metadata_json'].get('admin_tested') and m['metadata_json'].get('protocol') == 'five-v1']

    def find(repo, version):
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(404, 'Model not found')
        m = next((x for x in repo.models() if x['id'] == version), None)
        if m is None:
            raise HTTPException(404, 'Model not found')
        if not m['metadata_json'].get('admin_tested'):
            raise HTTPException(404, 'This model has not been tested yet, so it has no scores to check.')
        return m

    @router.get('/admin/audit')
    def audit_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        body = ui.heading('Score check', 'Every tested model\'s scores, worked out again from its saved files and compared with what the test saved. '
                          + ui.info('How the check works', '<p>When a model is trained, its exact data and weights are frozen with checksums. This page reloads them, '
                                    'makes every 12-month forecast again month by month, turns each one back into a price, and measures the miss against the real price.</p>'
                                    '<p>The averages are then compared with the saved scores. "Matches" means they agree to at least 9 decimal places.</p>'
                                    '<p>The downturn test and earlier periods retrain the model, so their saved numbers are shown but not retrained here.</p>'))
        from marketmirror.admin.pages import hybrid_view
        from marketmirror.forecasting import hybrid
        rows = []
        for m in tested_models(repo):
            twin = hybrid_view.cell(hybrid.for_model(ctx.root, m['id']))
            try:
                result = checked(ctx.root, m)
            except Exception as exc:  # a broken file shows as a problem on this row, never as a broken page
                rows.append([f'<a href="/admin/models/{m["id"]}/evidence">{ui.escape(name_of(m))}</a>', ui.when(m['metadata_json'].get('tested_at')), '—', '—',
                             ui.status_tag('Could not check', 'bad') + f'<br><span class="hint">{ui.escape(type(exc).__name__)}</span>', twin])
                continue
            different = [f['name'] for f in result['forecasts'].values() if not (f['lstm_matches'] and f['baseline_matches'] and f['method_matches'])]
            files = ui.status_tag('Unchanged', 'ok') if not result['problems'] else ui.status_tag('Changed', 'bad')
            lstm = sum(1 for f in result['forecasts'].values() if f['stored_method'] == 'lstm')
            rows.append([f'<a href="/admin/models/{m["id"]}/evidence">{ui.escape(name_of(m))}</a>', ui.when(m['metadata_json'].get('tested_at')), files,
                         f'{lstm} of 5', ui.status_tag('All match', 'ok') if result['all_match'] else ui.status_tag(f'{len(different) or len(result["problems"])} different', 'bad'), twin])
        body += ui.card(f'Tested models ({len(rows)})', ui.table(['Model', 'Tested', 'Saved files', 'LSTM used for', 'Scores', 'Hybrid twin (forecasts passing every period)'], rows, 'Tested models')
                        if rows else '<p>No tested models yet.</p>', 'models', note='Select a model to see every forecast behind its scores and the side-by-side comparison with its hybrid twin.')
        body += standings_card(standings_for(ctx.root, tested_models(repo), in_use_of(repo)))
        return ctx.page('Score check', body, row, active='audit')

    @router.get('/admin/models/{version}/evidence')
    def evidence_page(version: str, request: Request):
        row = ctx.require(request)
        m = find(request.app.state.repo, version)
        result = checked(ctx.root, m)
        body = ui.heading(f'Score check: {name_of(m)}', f'<a href="/admin/audit">All models</a> · <a href="/admin/models/{m["id"]}">Model page</a> · <a href="#twin">Side by side with the hybrid twin</a> · <a href="#standing">How it compares</a>')
        if result['problems']:
            body += ui.card('Saved files', ''.join(ui.message(ui.escape(p), 'error') for p in result['problems']), 'files')
        from marketmirror.admin.pages import hybrid_view
        from marketmirror.forecasting import hybrid
        twin = hybrid_view.card(hybrid.for_model(ctx.root, m['id']))
        if not result['forecasts']:
            return ctx.page('Score check', body + twin, row, active='audit')
        verdict = ('Every score was worked out again and matches the saved score.' if result['all_match']
                   else 'Some recomputed numbers differ from the saved ones. The rows marked Different show where.')
        body += ui.card('Result', ui.message(verdict, 'ok' if result['all_match'] else 'error') + summary_table(result) + worked_example(result)
                        + ui.actions(f'<a class="btn btn-secondary" href="/admin/models/{m["id"]}/evidence.csv">Download</a>'), 'result',
                        note='Averages over every 12-month forecast in the test months. Home values and rent: percent miss of the price. Stock returns: miss in percentage points.')
        body += twin
        body += standings_card(standings_for(ctx.root, tested_models(request.app.state.repo), in_use_of(request.app.state.repo)), only=m['id'])
        split = result.get('split') or {}
        facts = [['Fit months', ' to '.join(split.get('fit', ['—']))], ['Checking months', ' to '.join(split.get('validation', ['—']))],
                 ['Test months', ' to '.join(split.get('holdout', ['—']))], ['Number precision', ui.escape(result.get('precision', '—'))],
                 ['Saved files', ui.status_tag('Unchanged since training', 'ok') if not result['problems'] else ui.status_tag('Changed', 'bad')]]
        body += ui.card('Data used', ui.table(['Item', 'Value'], facts, 'Periods') + data_table(result), 'data',
                        note='The exact values the model was trained and tested on, frozen when it was trained.')
        for key, f in result['forecasts'].items():
            rows = result['rows'].get(key) or []
            if not rows:
                continue
            body += ui.card(f['name'], rows_table(key, rows), 'f-' + key,
                            note=f'{len(rows)} forecasts, each 12 months ahead. Largest miss: LSTM {number(f["largest_lstm_miss"], 2)}, baseline {number(f["largest_baseline_miss"], 2)}.')
        stored = m['metadata_json']
        down = (stored.get('downturn_evaluation') or {})
        if down:
            drows = [[ui.escape(f['name']), number(f['downturn_lstm'], 2, '%'), number(f['downturn_baseline'], 2, '%')] for k, f in result['forecasts'].items() if k.startswith('home')]
            body += ui.card('Downturn test (saved numbers)', ui.table(['Forecast', 'LSTM miss', 'Baseline miss'], drows, 'Downturn test'), 'downturn',
                            note=f'{ui.escape(str(down.get("first")))} to {ui.escape(str(down.get("last")))}. This test retrains a copy of the model, so its numbers are shown as saved.')
        prows = []
        for k, f in result['forecasts'].items():
            for p in (f.get('periods') or {}).get('rows', []):
                unit = ' pts' if f['unit'] == 'points' else '%'
                prows.append([ui.escape(f['name']), f'{ui.escape(p["first"])} to {ui.escape(p["last"])}', number(p['lstm'], 2, unit), number(p['baseline'], 2, unit),
                              ui.status_tag('LSTM', 'ok') if p['lstm_better'] else ui.status_tag('Baseline', 'neutral')])
        if prows:
            body += ui.card('Earlier periods (saved numbers)', ui.table(['Forecast', 'Test months', 'LSTM average miss', 'Baseline average miss', 'Better'], prows, 'Earlier periods'), 'periods',
                            note='The model retrained on older data for each period, from its own starting weights, and tested the same way. One period can be luck; several show whether the model really helps.')
        return ctx.page('Score check', body, row, active='audit')

    @router.get('/admin/models/{version}/evidence.csv')
    def evidence_csv(version: str, request: Request):
        ctx.require(request)
        from marketmirror.forecasting import evidence
        m = find(request.app.state.repo, version)
        result = checked(ctx.root, m)
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=list(evidence.CSV_FIELDS))
        writer.writeheader()
        for r in evidence.csv_rows(result):
            writer.writerow({k: (repr(v) if isinstance(v, float) else v) for k, v in r.items()})
        return Response(out.getvalue(), media_type='text/csv', headers={'Content-Disposition': f'attachment; filename="model-{version[:8]}-score-check.csv"', 'Cache-Control': 'no-store'})
