# /marketmirror/admin/pages/messages.py
"""MESSAGES: reports sent with the public "Report a problem" form, in one inbox."""
from fastapi import HTTPException, Request
from marketmirror.admin import ui

STATUSES = {'new': ('New', 'warn'), 'progress': ('In progress', 'neutral'), 'resolved': ('Resolved', 'ok')}
CATEGORIES = {'general': 'General', 'calculation': 'A calculation', 'data': 'The data', 'accessibility': 'Accessibility'}


def alert_text(category):
    """What the alert says: that a report arrived and where to read it (the text itself stays with the report)."""
    return f'New problem report ({CATEGORIES.get(category, category).lower()}); read it in Admin > Messages.'


def record(repo, category, message, notification_id=None):
    """Store a report from the public form."""
    from sqlalchemy import insert
    from marketmirror.database.schema import visitor_reports
    from marketmirror.database.repository import now
    with repo.engine.begin() as c:
        c.execute(insert(visitor_reports).values(created_at=now(), category=category, message=message, status='new', notification_id=notification_id))


def backfill(repo):
    """Reports received before this inbox existed were only alerts; move them in once (matched by their alert)."""
    from sqlalchemy import select, insert, update
    from marketmirror.database.schema import visitor_reports, notifications
    known = {r['notification_id'] for r in repo.rows(select(visitor_reports.c.notification_id)) if r['notification_id'] is not None}
    old = [n for n in repo.rows(select(notifications).where(notifications.c.category == 'problem')) if n['id'] not in known and not n['message'].startswith('New problem report (')]
    if not old:
        return 0
    with repo.engine.begin() as c:
        for n in old:
            category, _, text = n['message'].partition(': ')
            if category not in CATEGORIES:
                category, text = 'general', n['message']
            c.execute(insert(visitor_reports).values(created_at=n['created_at'], category=category, message=text or n['message'],
                                                     status='resolved' if n['acknowledged'] else 'new', notification_id=n['id']))
            # The text now lives with the report; the alert keeps only the notice.
            c.execute(update(notifications).where(notifications.c.id == n['id']).values(message=alert_text(category)))
    return len(old)


def new_count(repo):
    from sqlalchemy import select, func
    from marketmirror.database.schema import visitor_reports
    try:
        return repo.rows(select(func.count()).select_from(visitor_reports).where(visitor_reports.c.status == 'new'))[0]['count_1'] or 0
    except Exception:
        return 0


def register(router, ctx):
    @router.get('/admin/messages')
    def messages_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from sqlalchemy import select
        from marketmirror.database.schema import visitor_reports
        backfill(repo)
        reports = repo.rows(select(visitor_reports).where(visitor_reports.c.status != 'deleted').order_by(visitor_reports.c.id.desc()))

        def item(r):
            label, kind = STATUSES.get(r['status'], (r['status'], 'neutral'))
            options = ''.join(f'<option value="{k}"{" selected" if k == r["status"] else ""}>{v[0]}</option>' for k, v in STATUSES.items())
            handled = (f'<p class="note">Last updated {ui.when(r["updated_at"])} by {ui.escape(r["updated_by"] or "")}.</p>' if r['updated_at'] else '')
            ident = int(r['id'])
            status_box = (f'<label class="field message-status"><span class="field-label">Status</span>'
                          f'<select name="status" form="report-form-{ident}">{options}</select></label>')
            delete = ui.form('messages/delete', t, 'Delete', ui.hidden(id=ident), 'danger',
                             confirm=('Delete this report?', 'Use this for spam or duplicates. The report is removed from this inbox.', 'Delete report', True))
            note_form = (f'<form method="post" action="/admin/messages/update" id="report-form-{ident}" class="message-note">'
                         f'<input type="hidden" name="token" value="{ui.escape(t)}">{ui.hidden(id=ident)}'
                         + ui.field('Team note (private)', f'<textarea name="note" rows="3" maxlength="2000">{ui.escape(r["note"] or "")}</textarea>',
                                    'Only administrators see this note. It is not a reply; the visitor is never sent anything.')
                         + '<div class="actions"><button class="btn btn-secondary">Save status and note</button></div></form>')
            return (f'<article class="message-item" id="report-{ident}"><header class="message-head">{ui.status_tag(label, kind)}'
                    f'<strong>{ui.escape(CATEGORIES.get(r["category"], r["category"].title()))}</strong><span class="note">Received {ui.when(r["created_at"])}</span></header>'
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
        from marketmirror.database.schema import visitor_reports, notifications
        from marketmirror.database.repository import now
        repo = request.app.state.repo
        who = user['username'] if isinstance(user, dict) else str(user)
        with repo.engine.begin() as c:
            done = c.execute(update(visitor_reports).where(visitor_reports.c.id == int(data['id']))
                             .values(status=data['status'], note=note or None, updated_at=now(), updated_by=who)).rowcount
            if not done:
                raise HTTPException(404, 'Report not found')
            if data['status'] == 'resolved':   # a resolved report no longer needs its alert
                from sqlalchemy import select
                nid = c.execute(select(visitor_reports.c.notification_id).where(visitor_reports.c.id == int(data['id']))).scalar()
                if nid:
                    c.execute(update(notifications).where(notifications.c.id == nid, notifications.c.acknowledged.is_(None)).values(acknowledged=now()))
        repo.event('admin', f'Message {data["id"]} marked {STATUSES[data["status"]][0].lower()}')
        return ctx.back(f'/admin/messages#report-{int(data["id"])}')

    @router.post('/admin/messages/delete')
    async def messages_delete(request: Request):
        _, data = await ctx.protected(request)
        if not str(data.get('id', '')).isdigit():
            raise HTTPException(422, 'Invalid report')
        # Kept as 'deleted' (hidden everywhere) so the report is not copied back in from its old alert.
        from sqlalchemy import update
        from marketmirror.database.schema import visitor_reports, notifications
        from marketmirror.database.repository import now
        repo = request.app.state.repo
        with repo.engine.begin() as c:
            nid = c.execute(visitor_reports.select().with_only_columns(visitor_reports.c.notification_id).where(visitor_reports.c.id == int(data['id']))).scalar()
            c.execute(update(visitor_reports).where(visitor_reports.c.id == int(data['id'])).values(status='deleted', updated_at=now()))
            if nid:
                c.execute(update(notifications).where(notifications.c.id == nid, notifications.c.acknowledged.is_(None)).values(acknowledged=now()))
        repo.event('admin', f'Message {data["id"]} deleted')
        return ctx.back('/admin/messages')
