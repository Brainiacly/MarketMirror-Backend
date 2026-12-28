# /marketmirror/operations/notify.py
"""Optional Gmail SMTP transport; durable in-app notifications independent of email."""
import os, smtplib, ssl
from email.message import EmailMessage
from sqlalchemy import insert, update, select, delete
from marketmirror.database.repository import now
from marketmirror.database.design import alerts, events, notification_rules

# Each kind of event: plain name, what causes it, and whether it opens an alert and is emailed by default. Every event is kept in Recent events either way.
KINDS = {
    'failed': ('Something failed', 'A data download, backup, restore, job or the weekly tests failed.', True, True),
    'review': ('Data held for review', 'New or revised numbers wait in Held revisions.', True, True),
    'backup_failed': ('Second backup copy missing', 'The off-server copy of a backup could not be made; the local copy is kept.', True, True),
    'problem': ('Visitor problem report', 'A visitor sent Report a problem.', True, True),
    'candidate': ('New model ready', 'A trained model is waiting on Test.', True, False),
    'restart': ('Server restarted', 'The server started again after its startup checks passed (required by the report, NFR-PA-05).', True, False),
    'security': ('Sign-in and accounts', 'Locked sign-ins, added or removed administrators and password changes.', False, False),
    'passed': ('Weekly tests passed', 'The weekly full test run passed.', False, False),
}
# Kinds whose repeats are folded into the open alert instead of adding a new one. Problem reports always get their own alert.
FOLD = set(KINDS) - {'problem'}


def rules(repo):
    """{kind: {'alert': bool, 'email': bool}} for every kind, saved choices over the defaults."""
    out = {k: {'alert': v[2], 'email': v[3]} for k, v in KINDS.items()}
    try:
        for r in repo.rows(select(notification_rules)):
            if r['kind'] in out:
                out[r['kind']] = {'alert': bool(r['make_alert']), 'email': bool(r['send_email'])}
    except Exception:
        pass
    return out


def save_rules(repo, data):
    """data: form fields alert_<kind> and email_<kind> set to '1' when ticked."""
    with repo.engine.begin() as c:
        c.execute(delete(notification_rules))
        c.execute(insert(notification_rules), [dict(kind=k, make_alert=data.get('alert_' + k) == '1', send_email=data.get('email_' + k) == '1') for k in KINDS])


def enabled(key='MM_EMAIL_ENABLED'):
    return os.getenv(key,'false').strip().lower() in ('1','true')


def send_email(subject,body,recipients=None,force=False):
    if not force and not enabled(): return 'disabled'
    sender=os.getenv('MM_EMAIL_ADDRESS','').strip()
    password=os.getenv('MM_EMAIL_APP_PASSWORD','').replace(' ','')
    recipients=recipients or [x.strip() for x in os.getenv('MM_ADMIN_EMAILS','').split(',') if x.strip()]
    if not sender or not password or not recipients: raise RuntimeError('Email enabled but credentials or recipients missing')
    msg=EmailMessage();msg['From']=sender;msg['To']=', '.join(recipients);msg['Subject']=subject;msg.set_content(body)
    with smtplib.SMTP_SSL('smtp.gmail.com',465,timeout=10,context=ssl.create_default_context()) as client:
        client.login(sender,password);client.send_message(msg)
    return 'sent'


def settings(repo):
    from marketmirror.operations import automation
    saved=automation.load(repo,'email_alerts')
    return {'enabled':enabled(), 'alerts':enabled('MM_EMAIL_ALERTS')} | saved


def notify(repo,category,message,*,email_body=None,report_id=None,logged=False):
    """Follow Settings > Notifications for this kind: open an alert for the Alerts page and email it, each only when chosen. The event is always kept
    in Recent events (logged=True when the caller already wrote it). A repeat of an alert that is still open is folded into it, so a run of
    restarts or the same failure shows once. Returns the alert number, or None when no alert was opened."""
    rule=rules(repo).get(category,{'alert':True,'email':True})
    if not logged:
        with repo.engine.begin() as c:c.execute(insert(events).values(occurred_at=now(),category=category[:40],description=message))
    if category in FOLD:
        with repo.engine.connect() as c:
            open_one=c.execute(select(alerts.c.alert_id).where(alerts.c.category==category[:40],alerts.c.message==message,alerts.c.cleared_at.is_(None)).limit(1)).first()
        if open_one:
            return open_one[0]
    ident=None
    if rule['alert']:
        with repo.engine.begin() as c:
            ident=c.execute(insert(alerts).values(created_at=now(),category=category[:40],message=message,email_status='queued',report_id=report_id)).inserted_primary_key[0]
    try:
        policy=settings(repo)
        status='sent' if rule['email'] and policy['enabled'] and policy['alerts'] and send_email('Market Mirror: '+KINDS.get(category,(category,))[0],email_body if email_body is not None else message,force=True)=='sent' else 'off'
    except RuntimeError: status='not_set_up'
    except Exception: status='failed'
    if ident is not None:
        with repo.engine.begin() as c:c.execute(update(alerts).where(alerts.c.alert_id==ident).values(email_status=status))
    return ident
