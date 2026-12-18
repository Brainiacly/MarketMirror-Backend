# /marketmirror/admin/pages/dashboard.py
"""DASHBOARD: system conditions, current operation, data, the approved model, maintenance, tests and alerts.
Also the job controls shared by Data management and Model management."""
from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse
from marketmirror.operations import automation
from marketmirror.database import read
from marketmirror.admin import ui


def register(router, ctx):
    @router.get('/admin')
    def dashboard(request: Request):
        row = ctx.session(request)
        if not row:
            return RedirectResponse('/admin/login', 303)
        repo = request.app.state.repo
        from sqlalchemy import select, func
        from marketmirror.database.schema import notifications, held_revisions, test_runs
        from marketmirror.data.prepared_market import published
        from marketmirror.operations import notices
        models = repo.rows(read.model_rows())
        active = next((m for m in models if m['state'] == 'approved'), None)
        waiting = [m for m in models if m['state'] == 'candidate' and m['metadata_json'].get('protocol') == 'five-v1']
        count = lambda stmt: list(repo.rows(stmt)[0].values())[0]
        alerts = count(select(func.count()).select_from(notifications).where(notifications.c.acknowledged.is_(None)))
        held = count(select(func.count()).select_from(held_revisions).where(held_revisions.c.status == 'pending'))
        last_test = next(iter(repo.rows(select(test_runs).order_by(test_runs.c.id.desc()).limit(1))), None)
        state = automation.load(repo, 'state')
        prepared = published(repo)
        upcoming = notices.upcoming(repo)
        test_text, test_kind = ('No runs yet', 'neutral') if not last_test else ('Running', 'neutral') if last_test['passed'] is None else \
            ('Passed', 'ok') if last_test['passed'] else ('Failed', 'bad')
        cards = [
            ('Approved model', ui.escape(active['id'][:8]) if active else 'None approved', 'ok' if active else 'warn', '/admin/models'),
            ('Candidates to review', str(len(waiting)), 'warn' if waiting else 'neutral', '/admin/models'),
            ('Open alerts', str(alerts), 'bad' if alerts else 'ok', '/admin/alerts'),
            ('Held data revisions', str(held), 'warn' if held else 'ok', '/admin/data'),
            ('Published data', ui.when(prepared.get('created_at'), True), 'neutral', '/admin/data'),
            ('Last scheduled check', ui.when(state.get('checked_at'), True), 'neutral', '/admin/data'),
            ('Latest system tests', test_text, test_kind, '/admin/tests'),
            ('Scheduled maintenance', f'{len(upcoming)} planned' if upcoming else 'None', 'neutral', '/admin/settings#notices'),
        ]
        body = ui.heading('Dashboard', 'System conditions at a glance. Select a card to open its section.')
        body += '<div class="cards">' + ''.join(f'<a class="stat {kind}" href="{href}"><span class="stat-label">{label}</span><strong>{value}</strong></a>'
                                              for label, value, kind, href in cards) + '</div>'
        t = row['csrf']
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body += ui.card('Operations', ui.actions(
            ui.form('job/update', t, 'Update data', disabled_reason=locked),
            ui.form('job/train', t, 'Train model', style='secondary', disabled_reason=locked)),
            note='Update data downloads and checks every source, backs up the database and republishes the data. '
                 'Train model creates a candidate; the approved model stays in use until you review and approve it.')
        body += ctx.job_panel(row)
        return ctx.page('Dashboard', body, row, active='dashboard')

    @router.get('/admin/job')
    def job(request: Request):
        ctx.require(request)
        return JSONResponse(ctx.job_status(), headers={'Cache-Control': 'no-store'})

    @router.post('/admin/job/update')
    async def job_update(request: Request):
        await ctx.protected(request)
        ctx.start_job('Data update', ['update'], stoppable=True)
        return ctx.back(ctx.same_site(request, '/admin') + '#job')

    @router.post('/admin/job/train')
    async def job_train(request: Request):
        await ctx.protected(request)
        ctx.start_job('Model training (new candidate)', ['train'], stoppable=True)
        return ctx.back('/admin/models#job')

    @router.post('/admin/job/stop')
    async def job_stop(request: Request):
        await ctx.protected(request)
        ctx.stop_job()
        return ctx.back('/admin#job')
