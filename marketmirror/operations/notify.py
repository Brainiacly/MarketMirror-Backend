# /marketmirror/operations/notify.py
"""Optional Gmail SMTP transport; durable in-app notifications independent of email."""
import os, smtplib, ssl
from email.message import EmailMessage
from sqlalchemy import insert, update
from marketmirror.database.repository import now
from marketmirror.database.design import alerts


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


def notify(repo,category,message,*,email_body=None,report_id=None):
    """Save an alert for the Alerts page, then email it when alert emails are turned on. The alert is kept whatever the email does."""
    with repo.engine.begin() as c:
        ident=c.execute(insert(alerts).values(created_at=now(),category=category[:40],message=message,email_status='queued',report_id=report_id)).inserted_primary_key[0]
    try:
        policy=settings(repo)
        status='sent' if policy['enabled'] and policy['alerts'] and send_email('Market Mirror: '+category,email_body if email_body is not None else message,force=True)=='sent' else 'off'
    except RuntimeError: status='not_set_up'
    except Exception: status='failed'
    with repo.engine.begin() as c:c.execute(update(alerts).where(alerts.c.alert_id==ident).values(email_status=status))
    return ident
