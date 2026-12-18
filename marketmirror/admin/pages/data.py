# /marketmirror/admin/pages/data.py
"""DATA UPDATES and HELD REVISIONS (Figure 22).

Data updates: each source's latest download, date range, check result and estimated months; UPDATE DATA with its output.
Held revisions: large changes to past values wait here; ACCEPT or REJECT after confirmation."""
from fastapi import HTTPException, Request
from marketmirror.data import gap_policy
from marketmirror.database import read
from marketmirror.admin import ui

SERIES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent',
          'stock': 'Stock returns', 'rate30': '30-year mortgage rate', 'rate15': '15-year mortgage rate', 'cpi': 'Consumer Price Index',
          'fhfa': 'FHFA House Price Index'}
RESULTS = {'loaded': ('Downloaded, checked and loaded', 'ok'), 'unchanged': ('Checked; no new data', 'ok'), 'review': ('Revision held for review', 'warn'),
           'failed': ('Failed', 'bad')}


def latest_events(repo, limit=200):
    from sqlalchemy import select
    from marketmirror.database.schema import events
    return repo.rows(select(events).where(events.c.status.in_(tuple(RESULTS))).order_by(events.c.id.desc()).limit(limit))


def register(router, ctx):
    def revision_rows(held, t):
        out = []
        for h in held:
            ident = ui.hidden(id=int(h['id']))
            what = f"{SERIES.get(h['source'], h['source'])}, {h['month']}: {h['old_value']:,.4g} → {h['new_value']:,.4g}"
            decide = ui.actions(
                ui.form('revision-decision', t, 'Accept', ident + ui.hidden(decision='accept'), 'primary',
                        confirm=('Accept this revision?', f'{what}. The new value replaces the verified value. The previous value is kept in the record.', 'Accept', False)),
                ui.form('revision-decision', t, 'Reject', ident + ui.hidden(decision='reject'), 'danger',
                        confirm=('Reject this revision?', f'{what}. The verified value is kept and the new value is discarded.', 'Reject', True)))
            change = (h['new_value'] - h['old_value']) / h['old_value'] * 100 if h['old_value'] else None
            out.append([ui.escape(SERIES.get(h['source'], h['source'])), ui.escape(h['month']), f'{h["old_value"]:,.4g}', f'{h["new_value"]:,.4g}',
                        f'{change:+.1f}%' if change is not None else '—', decide])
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
        events = latest_events(repo)
        rows = []
        for key, name in SERIES.items():
            values = verified.get(key, {})
            last = next((e for e in events if key in e['message'].split(':')[0].split()), None)
            result = ui.status_tag(*RESULTS[last['status']]) if last else ui.status_tag('No result yet')
            waiting = sum(1 for h in held if h['source'] == key)
            rows.append([f'<a href="/admin/data/{key}">{ui.escape(name)}</a>', ui.when(sources[key]['retrieved_at']) if key in sources else 'Not downloaded',
                         f'{ui.when(min(values))} to {ui.when(max(values))}' if values else 'No data', result,
                         str(len(estimates.get(key, {}))), f'<a href="/admin/held">{ui.status_tag(f"{waiting} held", "warn")}</a>' if waiting else '0'])
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body = ui.heading('Data updates', f'Published data version: {ui.when(prepared.get("created_at"))}. {ui.escape(gap_policy.load(repo).text())} <a href="/admin/learn#estimates">Learn more</a>')
        body += ui.card('Start a data update', ui.actions(ui.form('job/update', t, 'Update data', disabled_reason=locked)),
                        note='Downloads and checks every source, backs up the database and republishes the data. '
                             'Large changes to past values are held for review in <a href="/admin/held">Held revisions</a>.')
        body += ctx.job_panel(row)
        body += ui.card('Market data sources', ui.table(['Source', 'Latest download', 'Date range', 'Latest check', 'Estimated months', 'Held revisions'], rows, 'Market data sources'),
                        note='Select a source for its details.')
        return ctx.page('Data updates', body, row, active='data')

    @router.get('/admin/held')
    def held_page(request: Request):
        row = ctx.require(request)
        from marketmirror.data.maintenance import pending_revisions
        held = pending_revisions(request.app.state.repo)
        body = ui.heading('Held revisions', 'Large changes to past values wait here until you accept or reject them. The verified value stays in use until you decide. <a href="/admin/learn#revisions">Learn more</a>')
        body += ui.card('Revisions waiting for review',
                        ui.table(['Source', 'Month', 'Verified value', 'New value', 'Change', 'Actions'], revision_rows(held, row['csrf']), 'Held revisions')
                        if held else ui.message('No revisions are waiting for review.', 'ok'), 'held',
                        note='After accepting a revision, run Update data in Data updates to publish it.')
        return ctx.page('Held revisions', body, row, active='held')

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
            method = info.get('method', 'Estimated') if isinstance(info, dict) else 'Estimated'
            methods[method] = methods.get(method, 0) + 1
        facts = [['Address', ui.escape(source['url']) if source else '—'], ['Latest download', ui.when(source['retrieved_at']) if source else 'Not downloaded'],
                 ['File checksum (SHA-256)', f'<code>{ui.escape(source["sha256"][:16])}…</code>' if source else '—'],
                 ['Verified months', f'{len(values)} ({ui.when(min(values))} to {ui.when(max(values))})' if values else '0'],
                 ['Estimated months', str(len(estimated))]] + [[f'Estimated by {ui.escape(m)}', str(n)] for m, n in sorted(methods.items())]
        held = [h for h in pending_revisions(repo) if h['source'] == key]
        history = [e for e in latest_events(repo) if key in e['message'].split(':')[0].split()][:20]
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
                        note='Verified values are published by the source. Estimated values fill gaps for comparisons only (Table 15) and are never used to train the model.')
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
