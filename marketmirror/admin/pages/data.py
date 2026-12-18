# /marketmirror/admin/pages/data.py
"""DATA MANAGEMENT: each source's latest download, date range, check result, estimated months and held revisions;
UPDATE DATA with its output; REVIEW REVISION with APPROVE REVISION or REJECT REVISION after confirmation."""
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
                ui.form('revision-decision', t, 'Approve revision', ident + ui.hidden(decision='accept'), 'primary',
                        confirm=('Approve this revision?', f'{what}. The revised value replaces the verified value; the old value stays in the revision history.', 'Approve revision', False)),
                ui.form('revision-decision', t, 'Reject revision', ident + ui.hidden(decision='reject'), 'danger',
                        confirm=('Reject this revision?', f'{what}. The verified value stays in use and the revision is discarded.', 'Reject revision', True)))
            out.append([ui.escape(SERIES.get(h['source'], h['source'])), ui.escape(h['month']), f'{h["old_value"]:,.4g}', f'{h["new_value"]:,.4g}', ui.when(h['detected_at']), decide])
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
                         str(len(estimates.get(key, {}))), ui.status_tag(f'{waiting} held', 'warn') if waiting else '0'])
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body = ui.heading('Data management', f'Published data version: {ui.when(prepared.get("created_at"))}. {ui.escape(gap_policy.load(repo).text())}')
        body += ui.card('Market data sources', ui.table(['Source', 'Latest download', 'Date range', 'Latest check', 'Estimated months', 'Held revisions'], rows, 'Market data sources')
                        + ui.actions(ui.form('job/update', t, 'Update data', disabled_reason=locked)),
                        note='Select a source for its details. Update data downloads every source, checks it, backs up the database, loads verified data and republishes it.')
        body += ctx.job_panel(row)
        body += ui.card('Held data revisions', ui.table(['Source', 'Month', 'Verified value', 'Revised value', 'Detected', 'Decision'], revision_rows(held, t), 'Held data revisions')
                        if held else ui.message('No revisions are waiting for review.', 'ok'), 'held',
                        note='A change to a past value larger than the limit is held here, and the verified value stays in use until you decide. Run Update data afterward to publish an approved revision.')
        return ctx.page('Data management', body, row, active='data')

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
        body = ui.heading(SERIES[key], '<a href="/admin/data">Back to Data management</a>')
        body += ui.card('Details', ui.table(['Item', 'Value'], facts, 'Source details'))
        body += ui.card('Held revisions', ui.table(['Source', 'Month', 'Verified value', 'Revised value', 'Detected', 'Decision'], revision_rows(held, row['csrf']), 'Held revisions')
                        if held else ui.message('No revisions are waiting for this source.', 'ok'))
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
        return ctx.back(ctx.same_site(request, '/admin/data') + '#held')
