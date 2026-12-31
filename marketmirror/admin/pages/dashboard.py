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
        models = repo.models()
        active = next((m for m in models if m['state'] == 'approved'), None)
        waiting = [m for m in models if m['state'] == 'candidate' and m['metadata_json'].get('protocol') == 'five-v1']
        count = lambda stmt: list(repo.rows(stmt)[0].values())[0]
        alerts = count(select(func.count()).select_from(notifications).where(notifications.c.cleared_at.is_(None)))
        from marketmirror.data.maintenance import pending_revisions
        held = len(pending_revisions(repo))
        unread = count(select(func.count()).select_from(visitor_reports).where(visitor_reports.c.status == 'new'))
        from marketmirror.operations import test_record
        last_test = next(iter(test_record.runs(repo, 1)), None)
        state = automation.load(repo, 'state')
        prepared = published(repo)
        test_text, test_kind = ('No runs yet', 'neutral') if not last_test else ('Running', 'neutral') if last_test['passed'] is None else \
            ('Passed', 'ok') if last_test['passed'] else ('Failed', 'bad')
        from marketmirror.operations import backup_tools
        backups = backup_tools.available_backups()
        settings = automation.policy(repo)
        from marketmirror.admin.pages.models import candidate_state
        ready = [m for m in waiting if candidate_state(m['metadata_json'])[0] == 'Ready to approve']
        try:
            due = automation.due_at(settings, state or {}, automation.utcnow())
        except (TypeError, ValueError):
            due = None
        try:
            stale = bool(prepared.get('created_at')) and (datetime.now() - datetime.fromisoformat(str(prepared['created_at'])[:19])).days > 45
        except ValueError:
            stale = False
        job = ctx.job_status()

        def tile(label, value, kind, href, detail='', badge=0, bad=False):
            # A small number in the corner says this window has something to look at; the details are on its page.
            mark = (f'<span class="tile-badge{" bad" if bad else ""}"><span aria-hidden="true">{badge}</span><span class="visually-hidden">{badge} to look at</span></span>' if badge else '')
            return (f'<a class="stat {kind}" href="{href}"><span class="stat-label">{ui.escape(label)} {mark}</span><strong>{value}</strong>'
                    + (f'<span class="stat-detail">{detail}</span>' if detail else '') + '</a>')

        failed = bool(last_test and last_test['passed'] is False)
        model_value = ui.escape(full_name(active)) if active else 'None in use'
        trained = [m for m in models if m['metadata_json'].get('protocol') == 'five-v1' and m['state'] != 'deleted']
        tested = [m for m in trained if m['metadata_json'].get('admin_tested')]
        from marketmirror.operations import resources
        ram = resources.ram()
        use = backup_tools.storage()
        disk = round(100 * (use['disk'] - use['free']) / use['disk']) if use.get('disk') and use.get('free') is not None else None
        last_backup = ui.when(datetime.fromtimestamp(backups[0].stat().st_mtime).isoformat(), True) if backups else 'none yet'
        from marketmirror.admin.pages.tests import KINDS as RUN_KINDS
        test_when = (f'{RUN_KINDS.get(last_test["kind"], last_test["kind"])}, {ui.when(last_test["started_at"], True)}' if last_test else 'Run all tests on System tests and logs')
        # Six windows, three across: what needs a decision first, then how the data, models, tests and server are doing.
        windows = [
            tile('Alerts', f'{alerts} open' if alerts else 'None open', 'bad' if alerts else 'ok', '/admin/alerts',
                 f'{unread} new from visitors' if unread else 'Choose what alerts in Settings, Notifications', badge=alerts + unread, bad=bool(alerts)),
            tile('Held revisions', f'{held} waiting' if held else 'None waiting', 'warn' if held else 'ok', '/admin/held',
                 'Accept or reject them before the next update' if held else 'New data passed its checks', badge=held),
            tile('Data updates', ui.when(prepared.get('created_at'), True) if prepared.get('created_at') else 'Not yet', 'warn' if stale else 'neutral', '/admin/data',
                 'Needs an update' if stale or not prepared.get('created_at') else (f'Next {ui.when(due.isoformat())}' if due else ''), badge=int(stale or not prepared.get('created_at'))),
            tile('Models', model_value, 'ok' if active else 'warn', '/admin/model-library',
                 (ui.escape(job.get('title') or 'Working') + ' · ' if job['running'] else '') + f'{len(trained)} trained · {len(tested)} trained and tested'
                 + (f' · {len(ready)} ready to use' if ready else ''), badge=len(waiting)),
            tile('Latest system test', test_text, test_kind, '/admin/tests', ui.escape(test_when), badge=int(failed), bad=True),
            tile('Server', f'Memory {ram["percent"]:.0f}%' + (f' · Disk {disk}%' if disk is not None else ''),
                 'bad' if ram['percent'] >= resources.CEILING or (disk or 0) >= 90 else 'warn' if ram['percent'] >= 70 or (disk or 0) >= 80 else 'ok', '/admin/backups#memory',
                 f'Last backup {last_backup}'),
        ]
        body = ui.heading('Dashboard', 'A number on a window means it has something for you. Select the window to see it.')
        body += f'<section class="dash-group" aria-labelledby="windowsHeading"><h2 id="windowsHeading" class="visually-hidden">Windows</h2><div class="cards dash-tiles">{"".join(windows)}</div></section>'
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
        args = ['update']
        if data.get('picked') == '1':
            # The Data page's two columns: only the boxes that are ticked.
            from marketmirror.data.maintenance import active_adapters
            from marketmirror.data import indicators
            market = [a.key for a in active_adapters() if data.get('m_' + a.key) == '1']
            extra = [i.key for i in indicators.INDICATORS if not i.retired and data.get('i_' + i.key) == '1']
            if not market and not extra:
                raise HTTPException(422, 'Tick at least one box, then select Update.')
            args += ([f'market={",".join(market)}'] if market else []) + ([f'indicators={",".join(extra)}'] if extra else [])
        ctx.start_job('Data update' + (' (download again)' if force else ''), args + (['force'] if force else []), stoppable=True, repo=request.app.state.repo)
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

    @router.post('/admin/job/pause')
    async def job_pause(request: Request):
        _, data = await ctx.protected(request)
        ctx.hold_job(data.get('job'), True)
        return ctx.back(ctx.same_site(request, '/admin/models'))

    @router.post('/admin/job/continue')
    async def job_continue(request: Request):
        _, data = await ctx.protected(request)
        ctx.hold_job(data.get('job'), False)
        return ctx.back(ctx.same_site(request, '/admin/models'))

    @router.post('/admin/job/stop')
    async def job_stop(request: Request):
        _, data = await ctx.protected(request)
        ctx.stop_job(data.get('job') or None)
        return ctx.back(ctx.same_site(request, '/admin') + '#job')
