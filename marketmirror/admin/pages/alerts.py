# /marketmirror/admin/pages/alerts.py
"""ALERTS (Figure 22): what needs action first, with filters, a link to the item each alert is about, CLEAR and CLEAR ALL ALERTS (after
confirmation; the event records are kept). Routine events come below, with their own filter."""
from fastapi import HTTPException, Request
from marketmirror.admin import ui
from marketmirror.admin.context import LOGS

EMAIL = {'queued': 'waiting to send', 'sent': 'sent', 'failed': 'could not be sent', 'off': 'alert emails are off', 'not_set_up': 'email is not set up'}
KINDS = {'problem': 'Problem report', 'failed': 'Failure', 'review': 'Data review', 'test': 'Email test', 'security': 'Security', 'candidate': 'Candidate to review',
         'restart': 'Server restart', 'backup_failed': 'Backup'}
# Where each kind of alert is handled, and what to do there.
NEXT = {'failed': ('/admin/data', 'Open Data updates and try the update again'), 'review': ('/admin/held', 'Review the held revisions'),
        'candidate': ('/admin/testing', 'Review the candidate on Testing'), 'security': ('/admin/accounts', 'Check the accounts'),
        'restart': ('/admin/tests', 'Check that the startup tests passed'), 'backup_failed': ('/admin/backups', 'Check the backups')}
SHOW = {'open': 'Open', 'cleared': 'Cleared', 'all': 'All'}
EVENT_KINDS = {'all': 'All events', 'loaded': 'Data loaded', 'unchanged': 'No new data', 'failed': 'Failures', 'admin': 'Admin actions', 'settings': 'Settings',
               'security': 'Sign-in and security', 'backup': 'Backups', 'tests': 'Tests'}


def handle(n):
    """The link for one alert: a problem report opens that report; other kinds open the page that fixes them."""
    if n.get('report_id'):
        return f'<a class="btn btn-secondary" href="/admin/messages#report-{int(n["report_id"])}">Open the report</a>'
    if n['category'] in NEXT:
        href, words = NEXT[n['category']]
        return f'<a class="btn btn-secondary" href="{href}">{ui.escape(words)}</a>'
    return ''


def filters(base, current, choices, name, extra=''):
    return ('<div class="segmented" role="group" aria-label="' + ui.escape(name) + '">' + ''.join(
        f'<a href="{base}{k}{extra}"{" aria-current=\"true\"" if k == current else ""}>{ui.escape(v)}</a>' for k, v in choices.items()) + '</div>')


def register(router, ctx):
    @router.get('/admin/alerts')
    def alerts_page(request: Request, show: str = 'open', kind: str = 'all', events: str = 'all'):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        show = show if show in SHOW else 'open'
        events = events if events in EVENT_KINDS else 'all'
        from sqlalchemy import select
        from marketmirror.database.design import alerts as notifications, events as event_table
        q = select(notifications).order_by(notifications.c.alert_id.desc()).limit(200)
        if show == 'open':
            q = q.where(notifications.c.cleared_at.is_(None))
        elif show == 'cleared':
            q = q.where(notifications.c.cleared_at.is_not(None))
        found = repo.rows(q)
        kinds = {'all': 'Every type'} | {k: KINDS.get(k, k.replace('_', ' ').capitalize()) for k in sorted({n['category'] for n in found})}
        kind = kind if kind in kinds else 'all'
        shown = [n for n in found if kind == 'all' or n['category'] == kind]
        body = ui.heading('Alerts', 'Alerts need your attention. Each one links to where it is handled. Clearing an alert removes it from the open list only; the event records are kept. '
                          'Problem reports from visitors are kept in <a href="/admin/messages">Messages</a>.')
        bar = ('<div class="filter-row">' + filters('/admin/alerts?show=', show, SHOW, 'Which alerts', f'&kind={kind}&events={events}')
               + filters(f'/admin/alerts?show={show}&kind=', kind, kinds, 'Type of alert', f'&events={events}') + '</div>')
        if shown:
            rows = [[ui.when(n['created_at']), ui.escape(KINDS.get(n['category'], n['category'].replace('_', ' ').capitalize())),
                     f'<details><summary>{ui.escape(n["message"][:90])}{"…" if len(n["message"]) > 90 else ""}</summary><p>{ui.escape(n["message"])}</p>'
                     f'<p class="note">Email: {ui.escape(EMAIL.get(n["email_status"], n["email_status"]))}</p></details>',
                     ui.actions(handle(n), ui.form('alerts/clear', t, 'Clear', ui.hidden(id=int(n['alert_id'])), 'secondary')) if n['cleared_at'] is None
                     else f'{handle(n)}<span class="hint">Cleared {ui.when(n["cleared_at"])}</span>'] for n in shown]
            content = ui.table(['Time', 'Type', 'Alert (select for details)', 'Next step'], rows, 'Alerts')
            if show == 'open':
                content += ('<details class="review"><summary>Clear every open alert</summary>'
                            + ui.form('alerts/clear', t, 'Clear all alerts', style='secondary',
                                      confirm=('Clear all alerts?', f'{len(shown)} alerts will be removed from the open list. The event records are kept.', 'Clear all alerts', True)) + '</details>')
        else:
            content = ui.message({'open': 'No open alerts. Anything that needs action will appear here and on the Dashboard.', 'cleared': 'No cleared alerts yet.',
                                  'all': 'No alerts yet.'}[show], 'ok')
        body += ui.card('Alerts', bar + content, 'open')
        eq = select(event_table).order_by(event_table.c.event_id.desc()).limit(50)
        if events != 'all':
            eq = eq.where(event_table.c.category == events)
        recent = repo.rows(eq)
        body += ui.card('Recent events', filters(f'/admin/alerts?show={show}&kind={kind}&events=', events, EVENT_KINDS, 'Type of event')
                        + (ui.table(['Time', 'Type', 'Message'], [[ui.when(e['occurred_at']), ui.escape(EVENT_KINDS.get(e['category'], e['category'].replace('_', ' ').title())),
                                                                   ui.escape(e['description'])] for e in recent], 'Recent events')
                           if recent else '<p>No events of this type yet.</p>'), 'events',
                        note='Routine history: sign-ins, saved settings, data checks and backups. Nothing here needs action unless it also appears as an alert.')
        return ctx.page('Alerts', body, row, active='alerts')

    @router.get('/admin/logs/{name}')
    def log_redirect(name: str, request: Request):
        ctx.require(request)
        if name not in LOGS:
            raise HTTPException(404, 'Log not found')
        return ctx.back(f'/admin/tests?log={name}#logs')

    @router.post('/admin/alerts/clear')
    async def alerts_clear(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        from sqlalchemy import update
        from marketmirror.database.design import alerts as notifications
        from marketmirror.database.repository import now
        stmt = update(notifications).where(notifications.c.cleared_at.is_(None))
        if 'id' in data:
            if not data['id'].isdigit():
                raise HTTPException(422, 'Invalid alert')
            stmt = stmt.where(notifications.c.alert_id == int(data['id']))
        with repo.engine.begin() as c:
            c.execute(stmt.values(cleared_at=now()))
        repo.event('admin', 'Alert cleared' if 'id' in data else 'All alerts cleared')
        return ctx.back('/admin/alerts#open')
