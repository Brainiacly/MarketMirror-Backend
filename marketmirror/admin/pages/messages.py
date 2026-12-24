# /marketmirror/admin/pages/messages.py
"""MESSAGES: reports sent with the public "Report a problem" form, in one inbox."""
from fastapi import HTTPException, Request
from marketmirror.admin import ui

STATUSES = {'new': ('New', 'warn'), 'progress': ('In progress', 'neutral'), 'resolved': ('Resolved', 'ok')}
CATEGORIES = {'general': 'General', 'calculation': 'A result looks wrong', 'data': 'Data or dates', 'accessibility': 'Accessibility'}


def alert_text(category):
    """What the alert says: that a report arrived and where to read it (the text itself stays with the report)."""
    return f'New problem report ({CATEGORIES.get(category, category).lower()}); read it in Admin > Messages.'


def record(repo, category, message, alert_id=None):
    """Store a report from the public form and point its alert at it. Returns the report number."""
    from sqlalchemy import insert, update
    from marketmirror.database.design import problem_reports, alerts
    from marketmirror.database.repository import now
    with repo.engine.begin() as c:
        ident = c.execute(insert(problem_reports).values(submitted_at=now(), category=category if category in CATEGORIES else 'general',
                                                         message=message, status='new')).inserted_primary_key[0]
        if alert_id is not None:
            c.execute(update(alerts).where(alerts.c.alert_id == alert_id).values(report_id=ident))
    return ident


def new_count(repo):
    from sqlalchemy import select, func
    from marketmirror.database.design import problem_reports
    try:
        return repo.rows(select(func.count().label('n')).select_from(problem_reports).where(problem_reports.c.status == 'new'))[0]['n'] or 0
    except Exception:
        return 0


def _clear_alert(c, report_id):
    from sqlalchemy import update
    from marketmirror.database.design import alerts
    from marketmirror.database.repository import now
    c.execute(update(alerts).where(alerts.c.report_id == report_id, alerts.c.cleared_at.is_(None)).values(cleared_at=now()))


def register(router, ctx):
    @router.get('/admin/messages')
    def messages_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from sqlalchemy import select
        from marketmirror.database.design import problem_reports, admins
        reports = repo.rows(select(problem_reports, admins.c.username.label('updated_by_name'))
                            .outerjoin(admins, admins.c.admin_id == problem_reports.c.updated_by).order_by(problem_reports.c.report_id.desc()))

        def item(r):
            label, kind = STATUSES.get(r['status'], (r['status'], 'neutral'))
            options = ''.join(f'<option value="{k}"{" selected" if k == r["status"] else ""}>{v[0]}</option>' for k, v in STATUSES.items())
            who = r['updated_by_name'] or ''
            handled = (f'<p class="note">Last updated {ui.when(r["updated_at"])}' + (f' by {ui.escape(who.split("~removed~")[0])}' if who else '') + '.</p>') if r['updated_at'] else ''
            ident = int(r['report_id'])
            status_box = (f'<label class="field message-status"><span class="field-label">Status</span>'
                          f'<select name="status" form="report-form-{ident}">{options}</select></label>')
            delete = ui.form('messages/delete', t, 'Delete', ui.hidden(id=ident), 'danger',
                             confirm=('Delete this report?', 'Use this for spam or duplicates. The report is removed for good.', 'Delete report', True))
            note_form = (f'<form method="post" action="/admin/messages/update" id="report-form-{ident}" class="message-note">'
                         f'<input type="hidden" name="token" value="{ui.escape(t)}">{ui.hidden(id=ident)}'
                         + ui.field('Team note (private)', f'<textarea name="note" rows="3" maxlength="2000">{ui.escape(r["team_note"] or "")}</textarea>',
                                    'Only administrators see this note. It is not a reply; the visitor is never sent anything.')
                         + '<div class="actions"><button class="btn btn-secondary">Save status and note</button></div></form>')
            return (f'<article class="message-item" id="report-{ident}"><header class="message-head">{ui.status_tag(label, kind)}'
                    f'<strong>{ui.escape(CATEGORIES.get(r["category"], r["category"].title()))}</strong><span class="note">Received {ui.when(r["submitted_at"])}</span></header>'
                    f'<blockquote class="message-text">{ui.escape(r["message"])}</blockquote>{handled}'
                    f'<div class="message-row">{status_box}{delete}</div>{note_form}</article>')

        def listing(status):
            chosen = [r for r in reports if status == 'all' or r['status'] == status]
            where = ' Reports arrive here when a visitor uses Report a problem on the public site.'
            empty = {'new': 'No new reports.' + where, 'progress': 'Nothing in progress. Set a report to In progress while you work on it.',
                     'resolved': 'No resolved reports yet. Reports you mark Resolved move here.', 'all': 'No reports have been sent yet.' + where}[status]
            return ''.join(item(r) for r in chosen) or ui.message(empty, 'ok')

        counts = {k: sum(1 for r in reports if r['status'] == k) for k in STATUSES}
        body = ui.heading('Messages', 'Reports sent with Report a problem on the public site. Mark each one as you work on it; notes are visible only to administrators.')
        body += ui.tabs('messageTabs', [('msg-new', f'New ({counts["new"]})', listing('new')), ('msg-progress', f'In progress ({counts["progress"]})', listing('progress')),
                                        ('msg-resolved', f'Resolved ({counts["resolved"]})', listing('resolved')), ('msg-all', f'All ({len(reports)})', listing('all'))], 'Messages')
        return ctx.page('Messages', body, row, active='messages')

    @router.post('/admin/messages/update')
    async def messages_update(request: Request):
        user, data = await ctx.protected(request)
        if not str(data.get('id', '')).isdigit() or data.get('status') not in STATUSES:
            raise HTTPException(422, 'Choose New, In progress or Resolved.')
        note = (data.get('note') or '').strip()
        if len(note) > 2000:
            raise HTTPException(422, 'Keep the note under 2,000 characters.')
        from sqlalchemy import update
        from marketmirror.database.design import problem_reports
        from marketmirror.database.repository import now
        repo = request.app.state.repo
        ident = int(data['id'])
        with repo.engine.begin() as c:
            done = c.execute(update(problem_reports).where(problem_reports.c.report_id == ident)
                             .values(status=data['status'], team_note=note or None, updated_at=now(), updated_by=user.get('admin_id') if isinstance(user, dict) else None)).rowcount
            if not done:
                raise HTTPException(404, 'Report not found')
            if data['status'] == 'resolved':
                _clear_alert(c, ident)
        repo.event('admin', f'Message {ident} marked {STATUSES[data["status"]][0].lower()}')
        return ctx.back(f'/admin/messages#report-{ident}')

    @router.post('/admin/messages/delete')
    async def messages_delete(request: Request):
        _, data = await ctx.protected(request)
        if not str(data.get('id', '')).isdigit():
            raise HTTPException(422, 'Invalid report')
        from sqlalchemy import delete
        from marketmirror.database.design import problem_reports
        repo = request.app.state.repo
        ident = int(data['id'])
        with repo.engine.begin() as c:
            _clear_alert(c, ident)
            c.execute(delete(problem_reports).where(problem_reports.c.report_id == ident))
        repo.event('admin', f'Message {ident} deleted')
        return ctx.back('/admin/messages')
