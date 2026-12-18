# /marketmirror/admin/pages/alerts.py
"""ALERTS & LOGS: open alerts (CLEAR ALERT, CLEAR ALL ALERTS after confirmation; the event records are kept),
alert details, and readable, copyable operational logs (COPY OUTPUT)."""
from fastapi import HTTPException, Request
from marketmirror.admin import ui
from marketmirror.admin.context import LOGS

KINDS = {'problem': 'Problem report', 'failed': 'Failure', 'review': 'Data review', 'test': 'Email test', 'security': 'Security'}


def register(router, ctx):
    @router.get('/admin/alerts')
    def alerts_page(request: Request, log: str = 'jobs'):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from sqlalchemy import select
        from marketmirror.database.schema import notifications, events
        open_alerts = repo.rows(select(notifications).where(notifications.c.acknowledged.is_(None)).order_by(notifications.c.id.desc()))
        body = ui.heading('Alerts & logs', 'Alerts need your attention. Clearing an alert removes it from this list only; the event records are kept.')
        if open_alerts:
            rows = [[ui.when(n['created_at']), ui.escape(KINDS.get(n['category'], n['category'].title())),
                     f'<details><summary>{ui.escape(n["message"][:90])}{"…" if len(n["message"]) > 90 else ""}</summary><p>{ui.escape(n["message"])}</p><p class="note">Email: {ui.escape(n["email_status"])}</p></details>',
                     ui.form('alerts/clear', t, 'Clear alert', ui.hidden(id=int(n['id'])), 'secondary')] for n in open_alerts]
            content = ui.table(['Time', 'Type', 'Alert (select for details)', 'Action'], rows, 'Open alerts') + ui.actions(
                ui.form('alerts/clear', t, 'Clear all alerts', style='danger', confirm=('Clear all alerts?', f'{len(open_alerts)} alerts will be removed from this list. The event records are kept.', 'Clear all alerts', True)))
        else:
            content = ui.message('No open alerts.', 'ok')
        body += ui.card('Open alerts', content, 'open')
        log = log if log in LOGS else 'jobs'
        picker = '<div class="segmented" role="group" aria-label="Logs">' + ''.join(
            f'<a href="/admin/alerts?log={key}#logs"{" aria-current=\"true\"" if key == log else ""}>{label}</a>' for key, (_, label) in LOGS.items()) + '</div>'
        body += ui.card('Operational logs', picker + ui.output('log', ctx.tail(log, 200000), LOGS[log][1]), 'logs')
        recent = repo.rows(select(events).order_by(events.c.id.desc()).limit(25))
        body += ui.card('Recent events', ui.table(['Time', 'Type', 'Message'], [[ui.when(e['created_at']), ui.escape(e['status'].title()), ui.escape(e['message'])] for e in recent], 'Recent events')
                        if recent else '<p>No events yet.</p>')
        return ctx.page('Alerts & logs', body, row, active='alerts')

    @router.get('/admin/logs/{name}')
    def log_redirect(name: str, request: Request):
        ctx.require(request)
        if name not in LOGS:
            raise HTTPException(404, 'Log not found')
        return ctx.back(f'/admin/alerts?log={name}#logs')

    @router.post('/admin/alerts/clear')
    async def alerts_clear(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        from sqlalchemy import update
        from marketmirror.database.schema import notifications
        from marketmirror.database.repository import now
        stmt = update(notifications).where(notifications.c.acknowledged.is_(None))
        if 'id' in data:
            if not data['id'].isdigit():
                raise HTTPException(422, 'Invalid alert')
            stmt = stmt.where(notifications.c.id == int(data['id']))
        with repo.engine.begin() as c:
            c.execute(stmt.values(acknowledged=now()))
        repo.event('admin', 'Alert cleared' if 'id' in data else 'All alerts cleared')
        return ctx.back('/admin/alerts#open')
