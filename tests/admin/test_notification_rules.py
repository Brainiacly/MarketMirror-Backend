# /tests/admin/test_notification_rules.py
"""Settings > Notifications: each kind opens an alert and sends an email only when chosen, every event is still logged, and repeats of an open alert fold into it."""
from sqlalchemy import select, update
from marketmirror.database import design as schema
from marketmirror.operations import notify as n
from test_admin_pages import repo, client, processes, sign_in


def alerts(repo):
    return repo.rows(select(schema.alerts))


def logged(repo, kind):
    return [r['description'] for r in repo.rows(select(schema.events).where(schema.events.c.category == kind))]


def test_defaults_follow_the_report_and_keep_routine_events_quiet(repo):
    rules = n.rules(repo)
    assert rules['restart'] == {'alert': True, 'email': False}, 'NFR-PA-05 keeps the restart alert on unless it is turned off'
    assert rules['failed'] == {'alert': True, 'email': True} and rules['passed']['alert'] is False and rules['security']['alert'] is False
    assert n.rules(object())['failed'] == {'alert': True, 'email': True}, 'a database that cannot be read still alerts on failures'


def test_a_kind_turned_off_is_only_logged_and_repeats_fold_into_the_open_alert(repo, monkeypatch):
    sent = []
    monkeypatch.setattr(n, 'settings', lambda r: {'enabled': True, 'alerts': True})
    monkeypatch.setattr(n, 'send_email', lambda subject, body, force=False: sent.append(subject) or 'sent')
    first = n.notify(repo, 'restart', 'Market Mirror restarted.')
    assert n.notify(repo, 'restart', 'Market Mirror restarted.') == first and len(alerts(repo)) == 1, 'a run of restarts shows once while the alert is open'
    assert logged(repo, 'restart') == ['Market Mirror restarted.'] * 2 and sent == [], 'restarts are logged every time and not emailed by default'
    with repo.engine.begin() as c:
        c.execute(update(schema.alerts).values(cleared_at=schema.alerts.c.created_at))
    assert n.notify(repo, 'restart', 'Market Mirror restarted.') != first, 'after clearing, the next restart opens a new alert'
    n.save_rules(repo, {'alert_failed': '1', 'email_failed': '1', 'email_restart': '1', 'alert_problem': '1'})
    assert n.rules(repo)['restart'] == {'alert': False, 'email': True} and n.rules(repo)['review'] == {'alert': False, 'email': False}
    before = len(alerts(repo))
    assert n.notify(repo, 'restart', 'Restarted again.') is None and len(alerts(repo)) == before and sent == ['Market Mirror: Server restarted']
    repo.event('review', 'Zillow: 3 values held')
    assert len(alerts(repo)) == before and logged(repo, 'review') == ['Zillow: 3 values held'], 'logged once, by the event itself'
    repo.event('failed', 'FRED download failed')
    assert alerts(repo)[-1]['message'] == 'FRED download failed' and alerts(repo)[-1]['email_status'] == 'sent'
    assert n.notify(repo, 'problem', 'New report') != n.notify(repo, 'problem', 'New report'), 'every problem report gets its own alert'


def test_the_notifications_tab_saves_the_choices(repo, client):
    token = sign_in(client)
    page = client.get('/admin/settings').text
    assert 'What needs your attention' in page and 'name="alert_restart" value="1" checked' in page and 'name="email_restart" value="1" aria-label' in page
    assert 'NFR-PA-05' in page and 'Send emails for the kinds ticked above' in page
    assert client.post('/admin/settings/notifications', data={'token': token, 'alert_failed': '1'}, follow_redirects=False).status_code == 303
    assert n.rules(repo)['restart']['alert'] is False and n.rules(repo)['failed'] == {'alert': True, 'email': False}
    assert 'Alert and email choices changed' in logged(repo, 'settings')
