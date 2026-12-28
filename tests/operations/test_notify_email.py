# /tests/operations/test_notify_email.py
"""Email alerts: off by default, refused without an address, a password or recipients, and sent through Gmail's secure port when set up."""
import pytest
from marketmirror.operations import notify


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout, context):
        self.where = (host, port)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        self.user = (user, password)

    def send_message(self, msg):
        FakeSMTP.sent.append((self.where, self.user, msg['To'], msg['Subject'], msg.get_content().strip()))


def test_email_is_off_refused_without_setup_and_sent_when_ready(monkeypatch):
    monkeypatch.delenv('MM_EMAIL_ENABLED', raising=False)
    assert notify.send_email('Hi', 'Body') == 'disabled'
    monkeypatch.setenv('MM_EMAIL_ENABLED', 'true')
    monkeypatch.delenv('MM_EMAIL_ADDRESS', raising=False)
    with pytest.raises(RuntimeError, match='credentials or recipients missing'):
        notify.send_email('Hi', 'Body')
    monkeypatch.setenv('MM_EMAIL_ADDRESS', 'site@example.com')
    monkeypatch.setenv('MM_EMAIL_APP_PASSWORD', 'abcd efgh')
    monkeypatch.setenv('MM_ADMIN_EMAILS', 'a@example.com, b@example.com,')
    monkeypatch.setattr(notify.smtplib, 'SMTP_SSL', FakeSMTP)
    assert notify.send_email('Alert', 'Something happened') == 'sent'
    assert FakeSMTP.sent[-1] == (('smtp.gmail.com', 465), ('site@example.com', 'abcdefgh'), 'a@example.com, b@example.com', 'Alert', 'Something happened')
    monkeypatch.setenv('MM_EMAIL_ENABLED', 'false')
    assert notify.send_email('Test', 'Forced', recipients=['c@example.com'], force=True) == 'sent' and FakeSMTP.sent[-1][2] == 'c@example.com'
