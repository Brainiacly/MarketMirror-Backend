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
        from marketmirror.database.design import alerts as notifications, observation_revisions as held_revisions, problem_reports as visitor_reports
        from marketmirror.data.prepared_market import published
        from marketmirror.operations import notices
        models = repo.models()
        active = next((m for m in models if m['state'] == 'approved'), None)
        waiting = [m for m in models if m['state'] == 'candidate' and m['metadata_json'].get('protocol') == 'five-v1']
        count = lambda stmt: list(repo.rows(stmt)[0].values())[0]
        alerts = count(select(func.count()).select_from(notifications).where(notifications.c.cleared_at.is_(None)))
        held = count(select(func.count()).select_from(held_revisions).where(held_revisions.c.outcome == 'pending'))
        unread = count(select(func.count()).select_from(visitor_reports).where(visitor_reports.c.status == 'new'))
        from marketmirror.operations import test_record
        last_test = next(iter(test_record.runs(repo, 1)), None)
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
        from marketmirror.admin.pages.models import candidate_state
        from marketmirror.admin.pages.recovery import backup_check
        ready = [m for m in waiting if candidate_state(m['metadata_json'])[0] == 'Ready to approve']
        open_alerts = repo.rows(select(notifications).where(notifications.c.cleared_at.is_(None)).order_by(notifications.c.alert_id.desc()).limit(3))
        methods = (active['metadata_json'].get('methods') or {}) if active else {}
        used = lambda name: sum(1 for v in methods.values() if isinstance(v, dict) and v.get('method') == name)
        try:
            due = automation.due_at(settings, state or {}, automation.utcnow())
        except (TypeError, ValueError):
            due = None
        try:
            stale = bool(prepared.get('created_at')) and (datetime.now() - datetime.fromisoformat(str(prepared['created_at'])[:19])).days > 45
        except ValueError:
            stale = False
        job = ctx.job_status()

        def tile(label, value, kind, href, detail='', dismiss=None):
            card = (f'<a class="stat {kind}" href="{href}"><span class="stat-label">{ui.escape(label)}</span><strong>{value}</strong>'
                    + (f'<span class="stat-detail">{detail}</span>' if detail else '') + '</a>')
            if not dismiss:
                return card
            # A dismissible message keeps its own small × beside the link, so it can be cleared here without opening it.
            close = (f'<form method="post" action="/admin/dashboard/dismiss" class="stat-dismiss"><input type="hidden" name="token" value="{ui.escape(row["csrf"])}">'
                     f'{ui.hidden(**dismiss)}<button type="submit" aria-label="Dismiss: {ui.escape(label)}" title="Dismiss">×</button></form>')
            return f'<div class="stat-wrap">{card}{close}</div>'

        # 1. Needs attention: only what asks for a decision or a fix, each tile opening the page that handles it.
        attention = []
        if held:
            attention.append(tile('Held revisions', f'{held} to review', 'warn', '/admin/held', 'Training waits until they are decided'))
        for m in ready:
            attention.append(tile('Ready to approve', ui.escape(full_name(m)), 'warn', '/admin/testing#candidates', 'Passed its tests'))
        for a in open_alerts:
            attention.append(tile(str(a['category']).replace('_', ' ').capitalize() + ' alert', ui.escape(str(a['message']).split('. ')[0][:60]), 'bad', '/admin/alerts',
                                  ui.when(a['created_at']), dismiss={'kind': 'alert', 'id': a['alert_id']}))
        if alerts > len(open_alerts):
            attention.append(tile('More alerts', f'{alerts - len(open_alerts)} open', 'bad', '/admin/alerts'))
        newest_report = count(select(func.max(visitor_reports.c.report_id)).where(visitor_reports.c.status == 'new')) or 0
        hidden_through = int((automation.load(repo, 'dashboard_dismissed') or {}).get('reports_through') or 0)
        if unread and newest_report > hidden_through:
            attention.append(tile('Messages', f'{unread} new report{"s" if unread != 1 else ""}', 'warn', '/admin/messages', 'From Report a problem',
                                  dismiss={'kind': 'messages', 'id': newest_report}))
        if last_test and last_test['passed'] is False:
            attention.append(tile('System tests', 'Last run failed', 'bad', '/admin/tests', f'{ui.escape(last_test["kind"].capitalize())} run, {ui.when(last_test["started_at"])}'))
        if stale or not prepared.get('created_at'):
            attention.append(tile('Data', 'More than 45 days old' if stale else 'Not published yet', 'warn', '/admin/data', 'Update data'))

        # 2. Model and data, in workflow order.
        model_value = ui.escape(full_name(active)) if active else 'None approved'
        model_detail = (f'LSTM qualified for {used("lstm")} of 5' + (f', {used("blend")} blend' if used('blend') else '') + (f', {used("statistical")} baseline' if used('statistical') else '')) if active else 'Train, test and approve one'
        workflow = [
            tile('Data updates', ui.when(prepared.get('created_at'), True) if prepared.get('created_at') else 'Not yet', 'warn' if stale else 'neutral', '/admin/data', 'Latest published data'),
            tile('Held revisions', f'{held} waiting', 'warn' if held else 'ok', '/admin/held'),
            tile('Running now', ui.escape(job.get('title') or 'Working') if job['running'] else 'Nothing', 'warn' if job['running'] else 'neutral', '/admin/models#train-model',
                 ui.escape(job['label']) if job['running'] else 'Train a model'),
            tile('Testing', f'{len(waiting)} to review' if waiting else 'No candidates', 'warn' if ready else 'neutral', '/admin/testing', 'Test and approve'),
            tile('Model in use', model_value, 'ok' if active else 'warn', '/admin/model-library', model_detail),
            tile('Next update', ui.when(due.isoformat()) if due else 'Off', 'neutral', '/admin/data#schedule', 'Monthly schedule, local time'),
        ]
        # 3. Site and system.
        system = [
            tile('Alerts', f'{alerts} open', 'bad' if alerts else 'ok', '/admin/alerts',
                 (ui.escape(str(open_alerts[0]['category']).replace('_', ' ').capitalize()) + ': ' + ui.escape(str(open_alerts[0]['message']).split('. ')[0][:50])) if open_alerts else ''),
            tile('Messages', f'{unread} new' if unread else 'No new reports', 'warn' if unread else 'neutral', '/admin/messages'),
            tile('Tests and logs', test_text, test_kind, '/admin/tests', f'{ui.escape(last_test["kind"].capitalize())} run, {ui.when(last_test["started_at"], True)}' if last_test else 'No runs yet'),
            tile('Backup and restore', ui.when(datetime.fromtimestamp(backups[0].stat().st_mtime).isoformat(), True) if backups else 'No backups yet', 'neutral', '/admin/backups',
                 backup_check(backups[0]) if backups else ''),
            tile('Settings', 'Site, API, calculations and jobs', 'neutral', '/admin/settings'),
            tile('Accounts', f'{accounts} administrator' + ('s' if accounts != 1 else ''), 'neutral', '/admin/accounts'),
        ]
        if upcoming:
            system.append(tile('Scheduled maintenance', f'{len(upcoming)} planned', 'neutral', '/admin/settings#notices'))
        quick = ('<div class="quick-links">'
                 '<a class="btn btn-secondary" href="/admin/data">⇅ Update data</a>'
                 '<a class="btn btn-secondary" href="/admin/models#train-model">◈ Train a model</a>'
                 '<a class="btn btn-secondary" href="/admin/testing">◎ Test and approve</a>'
                 f'<a class="btn btn-secondary" href="{ui.escape(ui.public_site())}" data-keep-theme>⌂ Main site</a></div>')
        body = ui.heading('Dashboard', 'Anything that needs you comes first. Select a tile to open its page.')
        if attention:
            body += f'<section class="dash-group attention-group" aria-labelledby="needsHeading"><h2 id="needsHeading">Needs attention <span class="count">{len(attention)}</span></h2><div class="cards">{"".join(attention)}</div></section>'
        else:
            body += '<p class="all-clear">✓ Nothing needs attention right now.</p>'
        body += f'<section class="dash-group" aria-labelledby="workHeading"><h2 id="workHeading">Model and data</h2><div class="cards">{"".join(workflow)}</div></section>'
        body += f'<section class="dash-group" aria-labelledby="systemHeading"><h2 id="systemHeading">Site and system</h2><div class="cards">{"".join(system)}</div></section>'
        body += f'<section class="dash-group" aria-labelledby="shortcutHeading"><h2 id="shortcutHeading">Open an Admin page</h2>{quick}</section>'
        return ctx.page('Dashboard', body, row, active='dashboard')

    # Addresses used before the sections matched Figure 22.
    for old, new in (('/admin/recovery', '/admin/backups'),):
        router.add_api_route(old, (lambda target: lambda: RedirectResponse(target, 308))(new), methods=['GET'], include_in_schema=False)

    @router.post('/admin/dashboard/dismiss')
    async def dashboard_dismiss(request: Request):
        """The × on a Needs attention message. An alert is cleared, as on Alerts. New reports stay new on Messages; the tile only hides until another report arrives."""
        row, data = await ctx.protected(request)
        repo = request.app.state.repo
        kind, ident = data.get('kind'), str(data.get('id', ''))
        if kind not in ('alert', 'messages') or not ident.isdigit():
            raise HTTPException(422, 'Nothing to dismiss.')
        if kind == 'alert':
            from sqlalchemy import update
            from marketmirror.database.repository import now
            from marketmirror.database.design import alerts as notifications
            with repo.engine.begin() as c:
                c.execute(update(notifications).where(notifications.c.alert_id == int(ident), notifications.c.cleared_at.is_(None)).values(cleared_at=now()))
            repo.event('admin', 'Alert cleared from the dashboard')
        else:
            automation.save(repo, 'dashboard_dismissed', dict(automation.load(repo, 'dashboard_dismissed') or {}, reports_through=int(ident)))
        return ctx.back('/admin#attention')

    @router.get('/admin/job')
    def job(request: Request):
        ctx.require(request)
        return JSONResponse(ctx.job_status(), headers={'Cache-Control': 'no-store'})

    @router.post('/admin/job/update')
    async def job_update(request: Request):
        _, data = await ctx.protected(request)
        force = data.get('force') == '1'
        ctx.start_job('Data update' + (' (download again)' if force else ''), ['update', 'force'] if force else ['update'], stoppable=True, repo=request.app.state.repo)
        return ctx.back(ctx.same_site(request, '/admin/data') + '#job')

    @router.post('/admin/job/indicators')
    async def job_indicators(request: Request):
        _, data = await ctx.protected(request)
        force = data.get('force') == '1'
        ctx.start_job('Economic indicators download', ['indicators', 'force'] if force else ['indicators'], stoppable=True, repo=request.app.state.repo)
        return ctx.back(ctx.same_site(request, '/admin/data') + '#job')

    @router.post('/admin/job/train')
    async def job_train(request: Request):
        await ctx.protected(request)
        from marketmirror.operations.pipeline import held_message
        waiting = held_message(request.app.state.repo)
        if waiting:
            raise HTTPException(409, waiting)
        ctx.start_job('Model training (new candidate)', ['train'], stoppable=True, repo=request.app.state.repo)
        return ctx.back(ctx.same_site(request, '/admin/models'))

    @router.post('/admin/job/stop')
    async def job_stop(request: Request):
        _, data = await ctx.protected(request)
        ctx.stop_job(data.get('job') or None)
        return ctx.back(ctx.same_site(request, '/admin') + '#job')
