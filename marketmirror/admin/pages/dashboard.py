# /marketmirror/admin/pages/dashboard.py
"""Admin Dashboard: what needs attention, what is running and how things stand, then one card per Admin page."""
from datetime import datetime
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from marketmirror.operations import automation
from marketmirror.database import read
from marketmirror.admin import ui
from marketmirror.core.model_names import full_name


def register(router, ctx):
    @router.get('/admin')
    def dashboard(request: Request):
        row = ctx.session(request)
        if not row:
            return RedirectResponse('/admin/login', 303)
        repo = request.app.state.repo
        from sqlalchemy import select, func
        from marketmirror.database.schema import notifications, held_revisions, test_runs, visitor_reports
        from marketmirror.data.prepared_market import published
        from marketmirror.operations import notices
        models = repo.models()
        active = next((m for m in models if m['state'] == 'approved'), None)
        waiting = [m for m in models if m['state'] == 'candidate' and m['metadata_json'].get('protocol') == 'five-v1']
        count = lambda stmt: list(repo.rows(stmt)[0].values())[0]
        alerts = count(select(func.count()).select_from(notifications).where(notifications.c.acknowledged.is_(None)))
        held = count(select(func.count()).select_from(held_revisions).where(held_revisions.c.status == 'pending'))
        unread = count(select(func.count()).select_from(visitor_reports).where(visitor_reports.c.status == 'new'))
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
            ('Messages', f'{unread} new' if unread else 'No new reports', 'warn' if unread else 'neutral', '/admin/messages'),
            ('Settings', f"Monthly update on day {settings['month_day']}" if settings['download'] else 'Monthly update off', 'neutral', '/admin/settings'),
            ('Accounts', f'{accounts} administrator' + ('s' if accounts != 1 else ''), 'neutral', '/admin/accounts'),
            ('Backup and restore', ui.when(datetime.fromtimestamp(backups[0].stat().st_mtime).isoformat(), True) if backups else 'No backups yet', 'neutral', '/admin/backups'),
        ]
        if upcoming:
            cards.append(('Scheduled maintenance', f'{len(upcoming)} planned', 'neutral', '/admin/settings#notices'))
        from marketmirror.admin.pages.models import candidate_state
        ready = [m for m in waiting if candidate_state(m['metadata_json'])[0] == 'Ready to approve']
        open_alerts = repo.rows(select(notifications).where(notifications.c.acknowledged.is_(None)).order_by(notifications.c.id.desc()).limit(3))
        attention = []
        if held:
            attention.append(f'<li>{ui.status_tag("Blocks training", "warn")} {held} data revision{"s" if held != 1 else ""} held for review. '
                             '<a href="/admin/held">Review held revisions</a></li>')
        for m in ready:
            attention.append(f'<li>{ui.status_tag("Decision", "warn")} {ui.escape(full_name(m))} passed its tests and is ready to approve or reject. '
                             '<a href="/admin/testing#candidates">Open Testing</a></li>')
        for a in open_alerts:
            title = str(a['message']).split('. ')[0][:90]
            attention.append(f'<li>{ui.status_tag(ui.escape(str(a["category"]).replace("_", " ").capitalize()), "bad")} {ui.escape(title)} '
                             f'<span class="hint">{ui.when(a["created_at"])}</span> <a href="/admin/alerts">Open Alerts</a></li>')
        if alerts > len(open_alerts):
            attention.append(f'<li>{alerts - len(open_alerts)} more open alert{"s" if alerts - len(open_alerts) != 1 else ""}. <a href="/admin/alerts">See all alerts</a></li>')
        if unread:
            attention.append(f'<li>{ui.status_tag("Message", "warn")} {unread} new problem report{"s" if unread != 1 else ""} from visitors. <a href="/admin/messages">Open Messages</a></li>')
        if last_test and last_test['passed'] == 0:
            attention.append(f'<li>{ui.status_tag("Failed", "bad")} The last {ui.escape(last_test["kind"])} system test run failed. <a href="/admin/tests">Open Tests and logs</a></li>')
        try:
            stale = bool(prepared.get('created_at')) and (datetime.now() - datetime.fromisoformat(str(prepared['created_at'])[:19])).days > 45
        except ValueError:
            stale = False
        if stale or not prepared.get('created_at'):
            attention.append(f'<li>{ui.status_tag("Data", "warn")} ' + ('The published data is more than 45 days old.' if stale else 'No data has been published yet.')
                             + ' <a href="/admin/data">Open Data updates</a></li>')
        body = ui.heading('Dashboard', 'What needs attention first, then what is running and how things stand, then a card for each Admin page.')
        body += ui.card('Needs attention', f'<ul class="attention">{"".join(attention)}</ul>' if attention else ui.message('Nothing needs attention right now.', 'ok'), 'attention',
                        status=(f'{len(attention)} item{"s" if len(attention) != 1 else ""}', 'warn') if attention else ('All clear', 'ok'))
        job = ctx.job_status()
        methods = (active['metadata_json'].get('methods') or {}) if active else {}
        used = lambda name: sum(1 for v in methods.values() if isinstance(v, dict) and v.get('method') == name)
        try:
            due = automation.due_at(settings, state or {}, automation.utcnow())
        except (TypeError, ValueError):
            due = None
        from marketmirror.admin.pages.recovery import backup_check, created
        model_line = 'None approved yet'
        if active:
            model_line = (f'<a href="/admin/models/{ui.escape(active["id"])}">{ui.escape(full_name(active))}</a>: the LSTM qualified for {used("lstm")} of 5 forecasts'
                          + (f', {used("blend")} use a blend' if used('blend') else '') + (f', {used("statistical")} use the baseline' if used('statistical') else ''))
        facts = [['Running now', ui.escape(job['label']) if job['running'] else 'Nothing is running. <a href="/admin/data">Update data</a> · <a href="/admin/models#train-model">Train a model</a> · <a href="/admin/testing">Test and approve</a>'],
                 ['Model in use', model_line],
                 ['Latest published data', ui.when(prepared.get('created_at')) if prepared.get('created_at') else 'Not yet'],
                 ['Next scheduled update', ui.when(due.isoformat()) if due else 'Monthly update is off'],
                 ['Latest backup', (created(backups[0]) + ' ' + backup_check(backups[0])) if backups else 'No backups yet'],
                 ['Last system tests', f'{ui.escape(last_test["kind"].capitalize())} run, {ui.when(last_test["started_at"])}: {test_text}' if last_test
                  else 'No runs yet. <a href="/admin/tests">Run system tests</a>']]
        body += ui.card('Right now', ui.table(['Item', 'Now'], facts, 'Where things stand'), 'now')
        body += ui.card('Admin pages', '<div class="cards">' + ''.join(f'<a class="stat {kind}" href="{href}"><span class="stat-label">{label}</span><strong>{value}</strong></a>'
                                                                   for label, value, kind, href in cards) + '</div>'
                        + f'<p class="hint"><a href="{ui.escape(ui.public_site())}" data-keep-theme>Main site</a></p>', 'pages')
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
