# /marketmirror/admin/pages/dashboard.py
"""ADMIN DASHBOARD (Figure 22): one card per window with its current condition, the two background jobs (UPDATE DATA, TRAIN MODEL) and their live output."""
from datetime import datetime
from fastapi import HTTPException, Request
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
        models = repo.models()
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
        from marketmirror.operations import backup_tools
        from marketmirror.security import enrollment
        backups = backup_tools.available_backups()
        accounts = len(list(enrollment.overview(repo)))
        settings = automation.policy(repo)
        model_text = (ui.escape(active['id'][:8]) if active else 'None approved') + (f' · {len(waiting)} to review' if waiting else '')
        cards = [
            ('Data updates', ui.when(prepared.get('created_at'), True) if prepared.get('created_at') else 'Not yet', 'neutral', '/admin/data'),
            ('Held revisions', f'{held} waiting', 'warn' if held else 'ok', '/admin/held'),
            ('Models', model_text, 'ok' if active and not waiting else 'warn', '/admin/model-library'),
            ('Tests and logs', test_text, test_kind, '/admin/tests'),
            ('Alerts', f'{alerts} open', 'bad' if alerts else 'ok', '/admin/alerts'),
            ('Settings', f"Monthly update on day {settings['month_day']}" if settings['download'] else 'Monthly update off', 'neutral', '/admin/settings'),
            ('Accounts', f'{accounts} administrator' + ('s' if accounts != 1 else ''), 'neutral', '/admin/accounts'),
            ('Backup and restore', ui.when(datetime.fromtimestamp(backups[0].stat().st_mtime).isoformat(), True) if backups else 'No backups yet', 'neutral', '/admin/backups'),
        ]
        if upcoming:
            cards.append(('Scheduled maintenance', f'{len(upcoming)} planned', 'neutral', '/admin/settings#notices'))
        body = ui.heading('Dashboard', 'What needs attention, what is running, and a way into each Admin page. Open an Admin page from a card or the menu.')
        body += '<div class="cards">' + ''.join(f'<a class="stat {kind}" href="{href}"><span class="stat-label">{label}</span><strong>{value}</strong></a>'
                                              for label, value, kind, href in cards) + '</div>'
        # The dashboard only shows where things stand; operations are run on their own pages. Jobs show in the bar at the top.
        body += ui.card('Go to', '<div class="quick-links">'
                        '<a class="btn btn-secondary" href="/admin/data">⇅ Update data</a>'
                        '<a class="btn btn-secondary" href="/admin/models#train-model">◈ Train a model</a>'
                        '<a class="btn btn-secondary" href="/admin/testing">◎ Test and approve</a>'
                        '<a class="btn btn-secondary" href="/admin/tests">▤ Tests and logs</a>'
                        '<a class="btn btn-secondary" href="/admin/backups">⟲ Backups</a>'
                        f'<a class="btn btn-secondary" href="{ui.escape(ui.public_site())}" data-keep-theme>⌂ Main site</a></div>')
        return ctx.page('Dashboard', body, row, active='dashboard')

    # Addresses used before the sections matched Figure 22.
    for old, new in (('/admin/recovery', '/admin/backups'),):
        router.add_api_route(old, (lambda target: lambda: RedirectResponse(target, 308))(new), methods=['GET'], include_in_schema=False)

    @router.get('/admin/job')
    def job(request: Request):
        ctx.require(request)
        return JSONResponse(ctx.job_status(), headers={'Cache-Control': 'no-store'})

    @router.post('/admin/job/update')
    async def job_update(request: Request):
        _, data = await ctx.protected(request)
        force = data.get('force') == '1'
        ctx.start_job('Data update' + (' (download again)' if force else ''), ['update', 'force'] if force else ['update'], stoppable=True)
        return ctx.back(ctx.same_site(request, '/admin/data') + '#job')

    @router.post('/admin/job/indicators')
    async def job_indicators(request: Request):
        _, data = await ctx.protected(request)
        force = data.get('force') == '1'
        ctx.start_job('Economic indicators download', ['indicators', 'force'] if force else ['indicators'], stoppable=True)
        return ctx.back(ctx.same_site(request, '/admin/data') + '#job')

    @router.post('/admin/job/train')
    async def job_train(request: Request):
        await ctx.protected(request)
        from marketmirror.operations.pipeline import held_message
        waiting = held_message(request.app.state.repo)
        if waiting:
            raise HTTPException(409, waiting)
        ctx.start_job('Model training (new candidate)', ['train'], stoppable=True)
        return ctx.back(ctx.same_site(request, '/admin/models') + '#job')

    @router.post('/admin/job/stop')
    async def job_stop(request: Request):
        await ctx.protected(request)
        ctx.stop_job()
        return ctx.back(ctx.same_site(request, '/admin') + '#job')
