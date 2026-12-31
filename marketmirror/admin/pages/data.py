# /marketmirror/admin/pages/data.py
"""DATA UPDATES and HELD REVISIONS (Figure 22)."""
from fastapi import HTTPException, Request
from marketmirror.data import gap_policy
from marketmirror.database import read
from marketmirror.admin import ui

SERIES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent',
          'stock': 'Stock returns', 'rate30': '30-year mortgage rate', 'rate15': '15-year mortgage rate', 'cpi': 'Consumer Price Index',
          'fhfa': 'FHFA House Price Index'}
RESULTS = {'loaded': ('Downloaded, checked and loaded', 'ok'), 'unchanged': ('Checked; no new data', 'ok'), 'review': ('Revision held for review', 'warn'),
           'skipped': ('Skipped; downloaded in the last 24 hours', 'neutral'), 'failed': ('Failed', 'bad')}


FORCE_BOX = ui.check('force', 'Download again even if downloaded in the last 24 hours', False)


def result_cell(last):
    """The latest result for one source, with the reason when it failed."""
    if not last:
        return ui.status_tag('No result yet')
    tag = ui.status_tag(*RESULTS[last['status']])
    if last['status'] != 'failed':
        return tag
    message = str(last.get('message') or '')
    for marker in ('Error: ', 'error: '):
        if marker in message:
            message = message.split(marker, 1)[1]
            break
    message = message.replace('; retained verified data', '').replace('; stored data kept', '')
    return f'{tag}<br><small class="hint">{ui.escape(message[:300])}</small>'


UPDATE_WORDS = {'loaded': 'New data downloaded, checked and loaded', 'unchanged': 'Checked; no new data', 'failed': 'Failed; the earlier data was kept',
                'held': 'Changes held for review'}
NEXT_STEP = {'failed': 'try Update data again later; if it keeps failing, check Sources and rules', 'held': 'review it in Held revisions'}


def latest_attempts(repo):
    """{series: newest data_updates row (any outcome)}."""
    from sqlalchemy import select, func
    from marketmirror.database.design import data_updates as du
    newest = select(du.c.source_id, func.max(du.c.update_id).label('n')).group_by(du.c.source_id).subquery()
    return {r['source_id']: r for r in repo.rows(select(du).join(newest, du.c.update_id == newest.c.n))}


def latest_events(repo, limit=200):
    from sqlalchemy import select
    from marketmirror.database.design import events
    from marketmirror.database.repository import series_key
    found = repo.rows(select(events.c.event_id.label('id'), events.c.occurred_at.label('created_at'), events.c.category.label('status'),
                             events.c.description.label('message')).where(events.c.category.in_(tuple(RESULTS))).order_by(events.c.event_id.desc()).limit(limit))
    # Results saved before every message carried its series name are matched by the message itself.
    return [dict(e, source=e.get('source') or series_key(e.get('message'))) for e in found]


from marketmirror.data.public_data import SERIES as _PUBLIC
PROVIDERS = {key: (provider, url, area) for key, _, area, provider, url in _PUBLIC}


def coverage_chart(verified, estimates):
    """Horizontal bars: real months and estimated months for each series."""
    rows = [(SERIES[k], len(verified.get(k, {})), len(estimates.get(k, {}))) for k in SERIES]
    most = max([real + est for _, real, est in rows] + [1])
    bars = ''.join(f'<div class="cov-row"><span class="cov-name">{ui.escape(name)}</span><span class="cov-bar">'
                   f'<span class="cov-real" style="width:{real / most * 100:.1f}%" title="{real} historical months"></span>'
                   f'<span class="cov-est" style="width:{est / most * 100:.1f}%" title="{est} estimated months"></span></span>'
                   f'<span class="cov-num">{real:,} historical · {est:,} est.</span></div>' for name, real, est in rows)
    about = ui.info('About this chart', '<p>Each bar is one data series, drawn to the same scale, so a longer bar means more months of history.</p>'
                    '<ul><li><strong>Green (historical):</strong> months with a real published value from the source.</li>'
                    '<li><strong>Amber (estimated):</strong> months with no published value, filled in so comparisons can start earlier. '
                    'Estimates are used only in comparisons, never to train or test the model.</li></ul>'
                    '<p>Why the lengths differ: stock returns start in 1871, mortgage rates in 1971, Zillow home values in 2000 and Zillow rent in 2015. '
                    'Home values before 2000 are estimated from the FHFA index, and rent before 2015 from the rent-to-home-value ratio. Point at a bar for exact counts.</p>')
    return (f'<div class="coverage" role="img" aria-label="Historical and estimated months by series">{bars}</div>'
            f'<p class="note cov-legend"><span class="cov-key cov-real"></span> Historical (real data) &nbsp; <span class="cov-key cov-est"></span> Estimated (filled in) {about}</p>'
            '<p class="note">Longer green bars mean more real history. Amber is filled in for comparisons only.</p>')


def indicators_tab(repo, t, events, sources, locked):
    """Economic indicators: optional extra inputs for training. Downloaded on their own; never used in a comparison's calculations."""
    from marketmirror.data import indicators
    have = indicators.available(repo)
    chosen = set(indicators.chosen(repo))
    mine = [e for e in events if e.get('source') in indicators.BY_KEY]
    rows = []
    for i in indicators.INDICATORS:
        if i.retired:
            continue
        info = have.get(i.key)
        last = next((e for e in mine if e.get('source') == i.key), None)
        result = result_cell(last) if last else ui.status_tag('Not downloaded yet')
        rows.append([f'<strong>{ui.escape(i.name)}</strong><br><small>{ui.escape(i.what)}</small>', ui.escape(i.why),
                     f'<a href="{ui.escape(i.page)}" target="_blank" rel="noopener">{"Shiller data" if i.source == "shiller" else "FRED " + ui.escape(i.fred_id)}</a><br><small>{ui.escape(i.area)}; {ui.escape(i.unit)}</small>',
                     ui.when(info['retrieved_at']) if info else 'Not downloaded',
                     f"{info['months']:,} months<br><small>{ui.when(info['first'])} to {ui.when(info['last'])}</small>" if info else 'No data', result,
                     ('Yes' if i.key in chosen else 'No'),
                     f'<a href="/admin/data/indicators/{i.key}.csv" download>CSV</a>' if info else '—'])
    newest = mine[0]['created_at'] if mine else None
    last_check = f'<p class="last-check"><strong>Last check:</strong> {ui.when(newest) if newest else "not run yet"}</p>'
    body = last_check + ui.card('Indicators', ui.table(['Indicator', 'Why it may help', 'Source', 'Latest download', 'Data', 'Latest check', 'Used for training', 'Download'], rows, 'Economic indicators'),
                    note='These are optional inputs for training the forecasting model. Once an indicator is downloaded you can choose it in '
                         '<a href="/admin/models#train">Training</a> under Advanced settings &gt; Model inputs; indicators that have not been downloaded cannot be chosen. '
                         '<strong>Changing the inputs means training a completely new model</strong>: a saved model always keeps the inputs it was trained with.')
    body += ui.message('Indicators are context for the forecasts only. They are never part of a comparison\'s own calculations, and they do not replace the inflation (CPI) or mortgage rate data the calculator uses. '
                       'San Diego unemployment is a metro-area figure; the Treasury yield is national and gas prices cover the West Coast.', 'info')
    return body


def limits_form(repo, t):
    """FR-ADM-07: the hold limits for revisions (Settings, Schedules and limits)."""
    from marketmirror.data.maintenance import revision_limits
    limits = revision_limits(repo)
    return ui.form('held/limits', t, 'Save hold limits',
                   '<div class="fields two">' + ui.field('Hold a change larger than (% of the old value)', ui.number('share_percent', 1, 500, ui.exact(limits['share'], 100), 'any'))
                   + ui.field('For stock returns, hold a change larger than (percentage points)', ui.number('stock_points', .1, 100, ui.exact(limits['stock_points'], 100), 'any')) + '</div>')


def register(router, ctx):
    def revision_rows(held, t):
        out = []
        for h in held:
            ident = ui.hidden(id=int(h['id']))
            filled = h['old_value'] is None
            name = SERIES.get(h['source'], h['source'])
            reason = str(h.get('reason') or '')
            checked = filled and reason and not reason.startswith('Filled in')
            if checked:
                what = f"{name}, {h['month']}: {reason}"
                yes = (f'{what}. Accept loads it as reported.', 'Accept')
                no = (f'{what}. Reject keeps it out of the data; this value is not held again.', 'Reject')
            elif filled:
                what = f"{name}, {h['month']}: a missing month now reported as {h['new_value']:,.4g}"
                yes = (f'{what}. It replaces the estimate for that month.', 'Accept')
                no = (f'{what}. The month stays missing and keeps its estimate; this value is not held again.', 'Reject')
            else:
                what = f"{name}, {h['month']}: {h['old_value']:,.4g} → {h['new_value']:,.4g}"
                yes = (f'{what}. The new value replaces the verified value. The previous value is kept in the record.', 'Accept')
                no = (f'{what}. The verified value is kept and the new value is discarded.', 'Reject')
            decide = ui.actions(
                ui.form('revision-decision', t, 'Accept', ident + ui.hidden(decision='accept'), 'primary', confirm=('Accept this value?', yes[0], 'Accept', False)),
                ui.form('revision-decision', t, 'Reject', ident + ui.hidden(decision='reject'), 'danger', confirm=('Reject this value?', no[0], 'Reject', True)))
            change = (h['new_value'] - h['old_value']) / h['old_value'] * 100 if h['old_value'] else None
            out.append([ui.escape(name), ui.escape(h['month']), 'Not loaded' if checked else 'Missing (estimated)' if filled else f'{h["old_value"]:,.4g}', f'{h["new_value"]:,.4g}',
                        f'Failed a check: {ui.escape(reason)}' if checked else 'Filled in' if filled else f'{change:+.1f}%' if change is not None else '—', decide])
        return out

    @router.get('/admin/data')
    def data_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from marketmirror.data.maintenance import pending_revisions
        from marketmirror.data.prepared_market import published
        prepared = published(repo)
        verified, estimates = prepared.get('verified', {}), prepared.get('estimates', {})
        sources = {s['key']: s for s in repo.rows(read.source_rows())}
        held = pending_revisions(repo)
        everything = latest_events(repo, 400)
        events = [e for e in everything if e.get('source') in SERIES]
        attempts = latest_attempts(repo)
        rows = []
        for key, name in SERIES.items():
            values = verified.get(key, {})
            last = next((e for e in events if e.get('source') == key), None)
            result = result_cell(last)
            waiting = sum(1 for h in held if h['source'] == key)
            info = PROVIDERS.get(key)
            where = (f'<a href="{ui.escape(info[1])}" target="_blank" rel="noopener">{ui.escape(info[0])}</a><br><small>{ui.escape(info[2])}</small>') if info else '—'
            tried = attempts.get(key)
            attempted = (f'{ui.when(tried["checked_at"])}<br><small>{ui.escape(UPDATE_WORDS.get(tried["result"], tried["result"]))}</small>'
                         + (f'<br><small class="hint">Next: {ui.escape(NEXT_STEP[tried["result"]])}</small>' if tried['result'] in NEXT_STEP else '')) if tried else 'Not yet'
            rows.append([f'<a href="/admin/data/{key}">{ui.escape(name)}</a>', where, attempted,
                         ui.when(sources[key]['retrieved_at']) if key in sources else 'Not downloaded',
                         ui.when(max(values)) if values else 'No data', result,
                         str(len(estimates.get(key, {}))), f'<a href="/admin/held">{ui.status_tag(f"{waiting} held", "warn")}</a>' if waiting else '0'])
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body = ui.heading('Data updates', f'Pick the data to download, then select Update. Data in use is from {ui.when(prepared.get("created_at"))}.')
        # When the last check ran, right beside the button: the newest per-source result and how the sources came out.
        if events:
            newest = events[0]['created_at']
            same_run = [e for e in events if abs((e['created_at'] - newest).total_seconds()) < 3600]
            counts = {k: sum(1 for e in same_run if e['status'] == k) for k in RESULTS}
            parts = [f'{n} {RESULTS[k][0].lower()}' for k, n in counts.items() if n]
            last_check = (f'<p class="last-check"><strong>Last check:</strong> {ui.when(newest)}'
                          + (f' <span class="hint">({ui.escape(", ".join(parts))})</span>' if parts else '') + '</p>')
        else:
            last_check = '<p class="last-check"><strong>Last check:</strong> not run yet</p>'
        from marketmirror.data import fred_usage, indicators
        from marketmirror.data.maintenance import active_adapters
        def column(title, boxes):
            return f'<fieldset class="pick-column"><legend>{title}</legend>{boxes}</fieldset>'
        have = indicators.available(repo)
        def line(name, key, label, latest):
            return (f'<label class="check pick"><input type="checkbox" name="{name}" value="1" checked> <span>{ui.escape(label)}'
                    f'<small>{ui.escape(latest)}</small></span></label>')
        left = ''.join(line('m_' + a.key, a.key, SERIES.get(a.key, a.key),
                            f'Data to {ui.when(max(verified[a.key]))}' if verified.get(a.key) else 'No data yet') for a in active_adapters())
        right = ''.join(line('i_' + i.key, i.key, i.name, f'Data to {ui.when(have[i.key]["last"])}' if have.get(i.key) else 'Not downloaded yet')
                        for i in indicators.INDICATORS if not i.retired)
        picker = (f'<div class="pick-columns">{column("Market data", left)}{column("Economic indicators", right)}</div>'
                  + ui.hidden(picked='1') + FORCE_BOX)
        body += ui.card('Update data', ui.form('job/update', t, 'Update', picker, disabled_reason=locked) + last_check, 'update',
                        note='Tick what to download, then select Update. Each source is checked before it is used, and big changes to past numbers wait in '
                             '<a href="/admin/held">Held revisions</a>. ' + ui.escape(fred_usage.summary()))
        market = ui.card('Market data sources', ui.table(['Series', 'Where it comes from', 'Last attempted', 'Last successful download', 'Latest month of data', 'Latest check', 'Estimated months', 'Held revisions'], rows, 'Market data sources'),
                        note='Last attempted is the newest try and its outcome; last successful download is when the file in use was fetched; latest month is the newest observation it holds. Select a series for its details.')
        market += ('<details class="review"><summary>Real and estimated months</summary>' + coverage_chart(verified, estimates)
                   + '<p class="note">Green months are real published numbers; amber months are filled in (estimated).</p></details>')
        body += ui.card('Details for each source', '<details class="review"><summary>Source details</summary><p class="note">Where each source comes from, when it was last checked, and which months are estimated.</p>'
                        + ui.tabs('dataTabs', [('tab-market', 'Market data', market), ('tab-indicators', 'Economic indicators', indicators_tab(repo, t, everything, sources, locked))], 'Data')
                        + '</details>', 'have')
        from marketmirror.admin.pages.settings import schedule_form, gaps_form
        body += '<p class="note">When updates run is set in <a href="/admin/settings#tab-schedule">Settings, Schedules and jobs</a>; how missing months are filled is in <a href="/admin/sources">Sources and rules</a>.</p>'
        body += ctx.job_panel(row)
        return ctx.page('Data updates', body, row, active='data')

    @router.get('/admin/data/indicators/{key}.csv')
    def indicator_csv(key: str, request: Request):
        ctx.require(request)
        from marketmirror.data import indicators
        from fastapi.responses import Response
        from sqlalchemy import select
        from marketmirror.database.read import observation_view as observations
        if key not in indicators.BY_KEY:
            raise HTTPException(404, 'Unknown indicator')
        info = indicators.BY_KEY[key]
        rows = request.app.state.repo.rows(select(observations).where(observations.c.source == key).order_by(observations.c.month))
        lines = [f'# {info.name} ({info.unit}); {info.area}; source {info.page}', 'month,value'] + [f"{r['month']},{float(r['value'])!r}" for r in rows]
        return Response('\n'.join(lines) + '\n', media_type='text/csv', headers={'Content-Disposition': f'attachment; filename="{key}.csv"', 'Cache-Control': 'no-store'})

    @router.get('/admin/held')
    def held_page(request: Request):
        row = ctx.require(request)
        from marketmirror.data.maintenance import pending_revisions
        held = pending_revisions(request.app.state.repo)
        body = ui.heading('Held revisions', 'New data that looks wrong waits here for you. '
                          + ui.info('What is held', '<p>Big changes to past values, values that fail a range or jump check, and months that were missing but a later update filled in.</p>')
                          + ' '
                          'Nothing here is used until you select Accept. <a href="/admin/learn#revisions">Learn more</a>')
        if held:
            body += ui.message(f'{len(held)} to review. Training waits until each one is accepted or rejected; the model in use keeps serving visitors meanwhile.', 'warn')
        else:
            body += ui.message('Nothing to review. You can train a model on <a href="/admin/models#train-model">Train</a>.', 'ok')
        held_help = ui.info('About held revisions', '<p>When a source changes a number it published before, the change waits here if it is large '
                            '(over the hold limit). <strong>Verified value</strong> is the number in use now; <strong>New value</strong> is what the source sent; '
                            '<strong>Change</strong> is the difference.</p><p><strong>Accept</strong> uses the new value and keeps the old one in the history; '
                            '<strong>Reject</strong> keeps the verified value. Training waits until nothing is held, so a model never learns from unsettled data.</p>')
        body += ui.card('Waiting for review',
                        ui.table(['Source', 'Month', 'Verified value', 'New value', 'Change', 'Actions'], revision_rows(held, row['csrf']), 'Held revisions')
                        if held else ui.message('No revisions are waiting for review.', 'ok'), 'held',
                        note='After accepting a revision, run Update data in Data updates to publish it. ' + held_help)
        body += '<p class="note">How big a change must be to wait here is set in <a href="/admin/sources">Sources and rules</a>.</p>'
        from marketmirror.data.prepared_market import published
        prepared = published(request.app.state.repo)
        body += ui.card('Missing months', coverage_chart(prepared.get('verified', {}), prepared.get('estimates', {})),
                        note='Amber months are missing and filled in by estimate. If a later update reports one of them, it shows in the list above as Filled in. '
                             'How estimates are made is set in <a href="/admin/sources">Sources and rules</a>.')
        return ctx.page('Held revisions', body, row, active='held')

    @router.post('/admin/held/limits')
    async def save_limits(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.data.maintenance import save_revision_limits
        try:
            limits = save_revision_limits(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', f"Revision hold limits set to {limits['share'] * 100:g}% and {limits['stock_points'] * 100:g} points for stock returns")
        return ctx.back('/admin/sources#limits')

    @router.get('/admin/data/{key}')
    def source_page(key: str, request: Request):
        row = ctx.require(request)
        if key not in SERIES:
            raise HTTPException(404, 'Unknown data source')
        repo = request.app.state.repo
        from marketmirror.data.maintenance import pending_revisions
        from marketmirror.data.prepared_market import published
        prepared = published(repo)
        values = prepared.get('verified', {}).get(key, {})
        estimated = prepared.get('estimates', {}).get(key, {})
        source = next((s for s in repo.rows(read.source_rows()) if s['key'] == key), None)
        methods = {}
        for info in estimated.values():
            method = info.get('method', 'Estimated')
            methods[method] = methods.get(method, 0) + 1
        facts = [['Address', ui.escape(source['url']) if source else '—'], ['Latest download', ui.when(source['retrieved_at']) if source else 'Not downloaded'],
                 ['File checksum (SHA-256)', f'<code>{ui.escape(source["sha256"][:16])}…</code>' if source else '—'],
                 ['Verified months', f'{len(values)} ({ui.when(min(values))} to {ui.when(max(values))})' if values else '0'],
                 ['Estimated months', str(len(estimated))]] + [[f'Estimated by {ui.escape(m)}', str(n)] for m, n in sorted(methods.items())]
        held = [h for h in pending_revisions(repo) if h['source'] == key]
        history = [e for e in latest_events(repo) if e.get('source') == key][:20]
        body = ui.heading(SERIES[key], '<a href="/admin/data">Back to Data updates</a>')
        body += ui.card('Details', ui.table(['Item', 'Value'], facts, 'Source details'))
        body += ui.card('Held revisions', ui.table(['Source', 'Month', 'Verified value', 'New value', 'Change', 'Actions'], revision_rows(held, row['csrf']), 'Held revisions')
                        if held else ui.message('No revisions are waiting for this source.', 'ok'))
        # Every month this source has, verified or estimated, so the counts above can be checked value by value.
        def show(v):
            return f'{v:,.4f}' if abs(v) < 100 else f'{v:,.2f}'
        months = sorted(set(values) | set(estimated), reverse=True)
        table = [[ui.when(m), show(values[m]) if m in values else show(estimated[m]['value']) if isinstance(estimated.get(m), dict) else '—',
                  ui.status_tag('Verified', 'ok') if m in values else ui.status_tag('Estimated', 'warn'),
                  'Published value' if m in values else ui.escape(str(estimated[m].get('method', 'Estimated'))) if isinstance(estimated.get(m), dict) else 'Estimated'] for m in months]
        body += ui.card('Values by month', (f'<details class="review"><summary>Show all {len(months):,} months</summary>' + ui.table(['Month', 'Value', 'Type', 'How it was found'], table, 'Values by month') + '</details>')
                        if months else '<p>No values yet. Run Update data to download this source.</p>', 'values',
                        note='Verified values are published by the source. Estimated values fill gaps for comparisons only and are never used to train the model.')
        body += ui.card('Recent results', ui.table(['Time', 'Result', 'Details'], [[ui.when(e['created_at']), ui.status_tag(*RESULTS[e['status']]), ui.escape(e['message'])] for e in history], 'Recent results')
                        if history else '<p>No results recorded yet.</p>')
        return ctx.page(SERIES[key], body, row, active='data')

    @router.post('/admin/revision-decision')
    async def revision_decision(request: Request):
        row, data = await ctx.protected(request)
        from marketmirror.data.maintenance import decide
        try:
            decide(request.app.state.repo, int(data.get('id', '0')), data.get('decision') == 'accept', row['username'])
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back(ctx.same_site(request, '/admin/held') + '#held')
