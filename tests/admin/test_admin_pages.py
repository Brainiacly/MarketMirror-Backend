# /tests/admin/test_admin_pages.py
# Administrator site (Figure 22): sign-in, two-factor code, first sign-in setup, Dashboard, Data updates, Held revisions, Models, Tests and logs, Alerts, Settings, Accounts, and Backup and restore.
import re
from datetime import datetime, timedelta
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from filelock import FileLock
from sqlalchemy import create_engine, insert, select
from sqlalchemy.pool import StaticPool
from marketmirror.admin import context
from marketmirror.security import auth
from marketmirror.operations import automation, backup_tools, notices
from marketmirror.data import maintenance, prepared_market
from marketmirror.web.api import create_app
from marketmirror.database.repository import Repository, now
from marketmirror.database import design as schema
from auth_fixture import fresh_code

PASSWORD = 'ExamplePassword12!'


class FakeProcess:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.returncode = None

    def poll(self):
        return self.returncode


@pytest.fixture
def repo():
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    auth.bootstrap(r, PASSWORD)
    yield r
    r.engine.dispose()


@pytest.fixture
def processes(monkeypatch):
    made = []

    def popen(*args, **kwargs):
        made.append(FakeProcess(*args))
        return made[-1]
    monkeypatch.setattr(context.subprocess, 'Popen', popen)
    return made


@pytest.fixture
def client(repo, processes, tmp_path_factory, monkeypatch):
    # The job queue reads server RAM; the tests use a fixed, roomy reading so the computer running them never changes the result.
    from marketmirror.operations import resources
    monkeypatch.setattr(resources, 'ram', lambda: {'total_mb': 16000, 'used_mb': 4000, 'percent': 25.0})
    with TestClient(create_app(repo)) as c:
        # Job output goes to a temporary folder, so running the tests never leaves job logs in the repository.
        monkeypatch.setattr(c.app.state.admin, 'reports', tmp_path_factory.mktemp('quality'))
        yield c


def lock_path(c):
    return str(c.app.state.admin.root / 'runtime' / 'model-pipeline.lock')


def sign_in(c):
    assert c.post('/admin/login', data={'username': 'admin', 'password': PASSWORD}, follow_redirects=False).headers['location'] == '/admin/login/verify'
    assert c.post('/admin/login/verify', data={'code': fresh_code()}, follow_redirects=False).headers['location'] == '/admin'
    return re.search(r'name="token" value="([^"]+)"', c.get('/admin').text).group(1)


def model(repo, ident, state, **meta):
    from marketmirror.forecasting.five_series import BASELINE_POLICY
    base = {'protocol': 'five-v1', 'baseline_policy': BASELINE_POLICY, 'trained_at': '2026-12-01T00:00:00', 'first_month': '2000-01', 'last_month': '2026-09',
            'methods': {'home': {'method': 'lstm', 'lstm_error': 3.1, 'baseline_error': 4.0, 'error_limit': 5.0, 'reason': 'ok'}, 'stock': {'method': 'none'}, 'rent': {'method': 'statistical'}, 'bad': 1}}
    repo.candidate(dict(id=ident, state=state, artifact='x', metadata_json=base | meta))


def test_two_step_sign_in(repo, client):
    assert client.get('/admin', follow_redirects=False).headers['location'] == '/admin/login'
    first = client.get('/admin/login').text
    assert 'Administrator sign-in' in first and 'name="code"' not in first and 'Cancel' in first
    assert client.get('/admin/login/verify', follow_redirects=False).headers['location'] == '/admin/login'
    assert 'timed out' in client.post('/admin/login/verify', data={'code': '123456'}).text
    wrong = client.post('/admin/login', data={'username': 'admin', 'password': 'wrong'})
    assert wrong.status_code == 401 and 'was not accepted' in wrong.text
    assert client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD}, follow_redirects=False).status_code == 303
    page = client.get('/admin/login/verify').text
    assert 'Two-factor code' in page and 'Use recovery code' in page
    assert 'One-time recovery code' in client.get('/admin/login/verify?recovery=1').text
    for attempt in range(2):
        bad = client.post('/admin/login/verify', data={'code': '000000'})
        assert bad.status_code == 401 and 'Wait for a new code' in bad.text
    third = client.post('/admin/login/verify', data={'code': 'ABCD-EFGH-IJKL'})
    assert 'not accepted 3 times' in third.text
    client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD})
    assert client.get('/admin/login/cancel', follow_redirects=False).headers['location'].startswith('https://')
    token = sign_in(client)
    assert client.get('/admin/login', follow_redirects=False).headers['location'] == '/admin'
    assert client.post('/admin/logout', data={'token': 'wrong'}).status_code == 403
    assert client.post('/admin/logout', data={'token': token}, follow_redirects=False).headers['location'].endswith('?admin=0'), 'signing out tells the main site'
    assert client.post('/admin/job/update', data={'token': token}).status_code == 401
    big = client.post('/admin/login', content=b'x' * 9000, headers={'content-type': 'application/x-www-form-urlencoded'})
    assert big.status_code == 400


def test_account_without_authenticator_sets_it_up_in_the_admin_site(repo, client, monkeypatch):
    # No PowerShell: an account with no authenticator goes to FIRST SIGN-IN SETUP after its password.
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET', '')
    response = client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD}, follow_redirects=False)
    assert response.headers['location'] == '/admin/login/setup'
    assert 'First sign-in setup' in client.get('/admin/login/setup').text


def setup_key(page):
    return re.search(r'<code id="setupKey">([A-Z2-7 ]+)</code>', page).group(1).replace(' ', '')


def test_add_administrator_first_sign_in_reset_and_remove(repo, client):
    from marketmirror.security import enrollment, totp
    t = sign_in(client)
    page = client.get('/admin/accounts').text
    assert 'Add administrator' in page and 'This is you' in page
    # Adding needs the current administrator's password and code; the temporary password is shown once.
    assert client.post('/admin/settings/accounts/add', data={'token': t, 'username': 'clint', 'password': PASSWORD, 'code': 'bad'}).status_code == 403
    added = client.post('/admin/settings/accounts/add', data={'token': t, 'username': 'clint', 'password': PASSWORD, 'code': fresh_code()})
    assert added.status_code == 200 and 'Temporary password' in added.text
    temporary = re.search(r'<code id="temporary">([^<]+)</code>', added.text).group(1)
    assert 'First sign-in pending' in client.get('/admin/accounts').text
    with TestClient(client.app) as new:
        assert new.post('/admin/login', data={'username': 'clint', 'password': temporary}, follow_redirects=False).headers['location'] == '/admin/login/setup'
        assert new.get('/admin/login/verify', follow_redirects=False).headers['location'] == '/admin/login'
        page = new.get('/admin/login/setup').text
        key = setup_key(page)
        assert 'otpauth://totp/Market%20Mirror%3Aclint?secret=' + key in page
        # Both the QR code and the typed setup key are offered.
        assert '<figure class="qr"' in page and '<svg' in page and 'id="setupKey"' in page
        good = totp.code_at(key, totp.counter_now())
        bad = new.post('/admin/login/setup', data={'new': 'Clint-Own-Password-1', 'confirm': 'different-password-1', 'code': good})
        assert bad.status_code == 422 and 'do not match' in bad.text and setup_key(bad.text) == key
        assert 'not the temporary one' in new.post('/admin/login/setup', data={'new': temporary, 'confirm': temporary, 'code': good, 'saved': '1'}).text
        # Figure 42: the ten recovery codes are step 4 of the setup page and must be marked saved.
        assert page.count('<li><code>') == 10 and 'I saved my recovery codes' in page
        codes = re.findall(r'<li><code>([^<]+)</code>', page)
        unsaved = new.post('/admin/login/setup', data={'new': 'Clint-Own-Password-1', 'confirm': 'Clint-Own-Password-1', 'code': good})
        assert unsaved.status_code == 422 and 'Save your recovery codes' in unsaved.text and re.findall(r'<li><code>([^<]+)</code>', unsaved.text) == codes
        done = new.post('/admin/login/setup', data={'new': 'Clint-Own-12', 'confirm': 'Clint-Own-12', 'code': totp.code_at(key, totp.counter_now()), 'saved': '1'}, follow_redirects=False)
        assert done.status_code == 303 and done.headers['location'] == '/admin'
        assert new.get('/admin').status_code == 200
    # The key is stored encrypted, never in plain text, and normal two-step sign-in now works.
    with repo.engine.connect() as c:
        stored = c.execute(select(schema.authenticators.c.secret_encrypted).join(schema.admins, schema.admins.c.admin_id == schema.authenticators.c.admin_id)
                           .where(schema.admins.c.username == 'clint')).scalar_one()
        assert key not in str(stored) and enrollment.secret(c, 'clint') == key and enrollment.state(c, 'clint') == 'active'
    with TestClient(client.app) as again:
        assert again.post('/admin/login', data={'username': 'clint', 'password': temporary}).status_code == 401
        assert again.post('/admin/login', data={'username': 'clint', 'password': 'Clint-Own-12'}, follow_redirects=False).headers['location'] == '/admin/login/verify'
        # A recovery code shown on the setup page signs in once.
        assert again.post('/admin/login/verify', data={'code': codes[0]}, follow_redirects=False).headers['location'] == '/admin'
    assert 'Active' in client.get('/admin/accounts').text
    # Reset for a lost phone: new temporary password, old key and recovery codes gone.
    reset = client.post('/admin/settings/accounts/reset', data={'token': t, 'username': 'clint', 'password': PASSWORD, 'code': fresh_code()})
    assert reset.status_code == 200 and 'Temporary password' in reset.text
    with repo.engine.connect() as c:
        assert enrollment.state(c, 'clint') == 'setup' and enrollment.stored_secret(c, 'clint') == ''
    # A temporary password expires.
    with repo.engine.begin() as c:
        c.execute(schema.admins.update().where(schema.admins.c.username == 'clint').values(password_expires_at=datetime(2000, 1, 1)))
    temporary = re.search(r'<code id="temporary">([^<]+)</code>', reset.text).group(1)
    with TestClient(client.app) as late:
        assert 'has expired' in late.post('/admin/login', data={'username': 'clint', 'password': temporary}).text
    assert 'Temporary password expired' in client.get('/admin/accounts').text
    # You cannot reset or remove yourself; removing another account needs confirmation fields.
    assert client.post('/admin/settings/accounts/reset', data={'token': t, 'username': 'admin', 'password': PASSWORD, 'code': fresh_code()}).status_code == 422
    assert client.post('/admin/settings/accounts/remove', data={'token': t, 'username': 'clint', 'password': PASSWORD, 'code': fresh_code()}, follow_redirects=False).status_code == 303
    assert 'clint' not in client.get('/admin/accounts').text


def test_pending_step_expires(repo, client, monkeypatch):
    from marketmirror.admin.pages import signin
    client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD})
    monkeypatch.setattr(signin.time, 'monotonic', lambda: 10 ** 9)
    assert client.get('/admin/login/verify', follow_redirects=False).headers['location'] == '/admin/login'


def test_frame_sidebar_and_errors(repo, client):
    sign_in(client)
    page = client.get('/admin').text
    labels = [l for l in __import__('re').findall(r'<span class="label">([^<]+)</span>', page) if l != 'Collapse sidebar']
    assert labels == ['Dashboard', 'Data', 'Models', 'Tests', 'Alerts', 'Settings', 'Accounts', 'Backups'], \
        'the Dashboard and the windows of the report, in its order, one word each; Held revisions is a tab of Data updates (team review)'
    for full in ('Data updates', 'System tests and logs', 'Backup and restore'):
        assert f'title="{full}" aria-label="{full}"' in page, 'the full window name on hover and for screen readers'
    assert 'class="with-sidebar"' in page, 'icons and words by default'
    t = sign_in(client)
    assert 'name="show" value="both" checked' in client.get('/admin/settings').text
    for show, cls in (('words', 'with-sidebar side-words'), ('icons', 'with-sidebar side-icons'), ('both', 'with-sidebar')):
        assert client.post('/admin/settings/sidebar', data={'token': t, 'show': show}, follow_redirects=False).status_code == 303
        assert f'<body class="{cls}">' in client.get('/admin').text
    assert client.post('/admin/settings/sidebar', data={'token': t, 'show': 'giant'}).status_code == 422
    data = client.get('/admin/held').text
    strip = data[data.index('class="workflow-tabs"'):]
    assert strip.index('>Update data</a>') < strip.index('>Held revisions</a>') < strip.index('>Sources and rules</a>')
    assert 'aria-current="page"><span class="icon" aria-hidden="true">⇅</span><span class="label">Data</span>' in data
    tabs = client.get('/admin/messages').text
    assert 'aria-label="Alerts"' in tabs and '>Alerts</a>' in tabs and '>Visitor reports</a>' in tabs
    footer = page[page.index('class="site-footer admin-footer"'):]
    assert page.index('</main>') < page.index('<footer') < page.index('id="confirmDialog"'), 'one footer bar across the window, outside the scrolling content'
    assert '>Logout</button>' in page and '>Logout</button>' not in footer and 'Site</span></a>' in page and 'Site</span></a>' not in footer, 'Site and Logout only in the top bar'
    assert 'Market Mirror is an educational simulator, not financial advice.' in footer and '>About</a>' in footer and '>Credits and licenses</a>' in footer and '>Learn</a>' in footer
    assert 'Market Mirror Admin' not in footer, 'Admin is named once, at the top'
    assert 'id="sidebarToggle"' in page and 'Collapse sidebar' in page and 'id="confirmDialog"' in page and 'Signed in as </span><span class="who-name">Admin</span>' in page and '<h1 class="top-title">' in page
    assert page.count('aria-current="page"') == 1
    missing = client.get('/admin/data/unknown', headers={'referer': 'http://testserver/admin/data'})
    assert missing.status_code == 404 and '<a class="btn btn-primary" href="/admin/data">Go back</a>' in missing.text
    assert 'class="site-footer admin-footer"' in missing.text and 'id="sidebarToggle"' in missing.text, 'the error page has the same frame as every admin page'
    elsewhere = client.get('/admin/data/unknown', headers={'referer': 'https://evil.test/admin/x'})
    assert '<a class="btn btn-primary" href="/admin">Go back</a>' in elsewhere.text
    assert client.get('/api/nothing').json() == {'detail': 'Not Found'}


def test_dashboard_and_jobs(repo, client, processes):
    token = sign_in(client)
    model(repo, 'a' * 32, 'approved')
    model(repo, 'b' * 32, 'candidate')
    page = client.get('/admin').text
    for text in ('Data updates', 'aaaaaaaa', '2 trained · ', 'None open', 'Held revisions', 'None waiting', 'Latest system test', 'Memory ', 'Last backup', 'Site</span>', 'id="jobBar"'):
        assert text in page, text
    assert client.post('/admin/job/stop', data={'token': token}).status_code == 409
    assert client.post('/admin/job/update', data={'token': token}, headers={'referer': 'http://testserver/admin/data'}, follow_redirects=False).headers['location'] == '/admin/data', 'back to the page the button was on'
    status = client.get('/admin/job').json()
    assert status['running'] and 'In progress: Data update' in status['label'] and '=== Data update started' in status['log']
    busy = client.get('/admin/data').text
    assert 'progress' in status and status['title'] == 'Data update'
    assert 'data-running="true"' in busy and 'Stop download' in busy and 'Stop job' not in busy and 'Another job is running' in busy and 'disabled' in busy
    assert client.post('/admin/job/train', data={'token': token}).status_code == 409
    assert client.post('/admin/job/stop', data={'token': token}, follow_redirects=False).status_code == 303
    processes[0].returncode = 0
    assert 'completed successfully' in client.get('/admin/job').json()['label']
    assert client.post('/admin/job/train', data={'token': token}, follow_redirects=False).headers['location'] == '/admin/models'
    assert processes[1].args[0][-1] == 'train'
    processes[1].returncode = 1
    assert 'failed. See the output below.' in client.get('/admin/job').json()['label']
    with FileLock(lock_path(client)):
        assert client.post('/admin/job/update', data={'token': token}).status_code == 409


def test_data_management_and_held_revisions(repo, client, monkeypatch):
    token = sign_in(client)
    repo.replace(dict(key='home', url='https://example.com/home.csv', retrieved_at=now(), sha256='a' * 64), [dict(source='home', region='San Diego, CA', month='2020-01', value=1.)])
    repo.event('loaded', 'home: 1 row loaded')
    repo.event('failed', 'rent: download failed')
    prepared_market.prepare(repo, progress=lambda _: None)
    maintenance.hold(repo, [dict(source='home', region='San Diego, CA', month='2020-01', old_value=1., new_value=3.)])
    page = client.get('/admin/data').text
    for text in ('Data updates', 'Home values (middle)', 'Downloaded, checked and loaded', 'Failed', '1 held', 'Update data'):
        assert text in page, text
    held = client.get('/admin/held').text
    for text in ('Held revisions', 'Home values (middle)', '2020-01', '+200.0%', '>Accept<', '>Reject<', 'Accept this value?'):
        assert text in held, text
    detail = client.get('/admin/data/home').text
    assert 'https://example.com/home.csv' in detail and 'Verified months' in detail and '>Accept<' in detail and '1 row loaded' in detail
    assert 'No results recorded yet' in client.get('/admin/data/cpi').text
    ident = str(maintenance.pending_revisions(repo)[0]['id'])
    monkeypatch.setattr(maintenance, 'backup', Mock())
    done = client.post('/admin/revision-decision', data={'token': token, 'id': ident, 'decision': 'accept'}, headers={'referer': 'http://testserver/admin/data/home'}, follow_redirects=False)
    assert done.headers['location'] == '/admin/data/home'
    assert repo.rows(select(schema.observations))[0]['value'] == 3.
    assert client.post('/admin/revision-decision', data={'token': token, 'id': ident, 'decision': 'reject'}).status_code == 422
    assert 'No revisions are waiting for review' in client.get('/admin/held').text


def test_model_management(repo, client, processes):
    token = sign_in(client)
    model(repo, 'a' * 32, 'approved', admin_tested=True, eligible=True)
    model(repo, 'b' * 32, 'candidate', admin_tested=True, eligible=True)
    model(repo, 'c' * 32, 'candidate')
    model(repo, 'd' * 32, 'candidate', admin_tested=True, eligible=False)
    model(repo, 'e' * 32, 'retired', admin_tested=True, eligible=True)
    model(repo, 'f' * 32, 'rejected', protocol='legacy', reason='old')
    page = client.get('/admin/models').text + client.get('/admin/testing').text + client.get('/admin/model-library').text
    for text in ('In use', 'Tested: can be approved', 'Not tested yet', 'Tested: cannot be approved', 'See the scores', '>Approve<', '>Reject<', '>Test<', '>Test again<',
                 'A model can be approved after it passes its test.', '1. Settings', 'Save settings', 'Train and test</button>', 'action="/admin/models/start"',
                 'Start from a preset', 'Default (recommended)', '2. Train new model and watch', 'Can be used (', 'Use this model', '3.10%', 'LSTM', 'Baseline', 'Unavailable'):
        assert text in page, text
    testing = client.get('/admin/testing').text
    for version in ('b', 'c', 'd'):
        assert testing.count(f'href="/admin/models/{version * 32}"') == 1, 'each new model is listed once, on Test'
    library = client.get('/admin/model-library').text
    library = library[:library.index('files-box')]
    assert all(v * 32 in library for v in 'abcde'), 'Saved models lists every model, untested ones too'
    for section in ('In use now', 'Can be used (2)', 'Not tested yet (1)</summary>', 'Did not pass (1)</summary>', 'Rejected (1)</summary>'):
        assert section in library, section
    assert library.index('a' * 32) < library.index('b' * 32) < library.index('c' * 32) < library.index('d' * 32), 'in use, can be used, not tested yet, did not pass'
    assert 'Older model format' not in page
    assert client.post('/admin/models/test', data={'token': token, 'version': 'bad'}).status_code == 422
    response = client.post('/admin/models/test', data={'token': token, 'version': 'c' * 32}, follow_redirects=False)
    assert response.status_code == 303 and response.headers['location'] == '/admin/testing?model=' + 'c' * 32
    selected = client.get('/admin/training/data?model=' + 'c' * 32).json()
    other = client.get('/admin/training/data?model=' + 'b' * 32).json()
    assert selected['live']['running'] and selected['live']['test_label']
    assert not other['live']['running'] and other['live']['test_label'] is None
    assert processes[0].args[0][-2:] == ['test', 'c' * 32]
    assert client.post('/admin/models/transition', data={'token': token, 'version': 'b' * 32, 'action': 'approve'}).status_code == 409
    assert client.post('/admin/models/settings', data={'token': token, 'epochs': '0'}).status_code == 422
    assert client.post('/admin/models/settings', data={'token': token, 'epochs': '20', 'hidden': '2'}).status_code == 422
    assert client.post('/admin/models/settings', data={'token': token, 'epochs': 'x'}).status_code == 422
    assert client.post('/admin/models/settings', data={'token': token, 'epochs': '1000', 'learning_rate': '0.01', 'hidden': '16', 'layers': '2', 'lookback': '12', 'patience': '9'}, follow_redirects=False).status_code == 303
    from marketmirror.forecasting.training_settings import load_saved
    settings, epochs = load_saved(repo)
    assert epochs == 1000 and settings.hidden == 16 and settings.lookback == 12
    assert client.post('/admin/models/settings', data={'token': token, 'epochs': '999'}).status_code == 422
    # Advanced settings: output activation, Adam and the starting ranges, saved with the basics.
    assert 'Advanced settings' in client.get('/admin/models').text
    advanced = {'token': token, 'epochs': '1000', 'learning_rate': '0.0001', 'hidden': '32', 'layers': '1', 'lookback': '24', 'patience': '20',
                'output_head': 'tanh', 'automatic': 'true', 'recovery_factor': '0.5', 'adam_beta1': '0.85', 'adam_beta2': '0.995', 'adam_epsilon': '1e-7',
                'weight_decay': '0.001', 'bias': 'true', 'weight_min': '-0.5', 'weight_max': '0.5', 'bias_min': '-0.1', 'bias_max': '0.1'}
    assert client.post('/admin/models/settings', data=advanced, follow_redirects=False).status_code == 303
    saved, _ = load_saved(repo)
    assert (saved.output_head, saved.automatic, saved.adam_beta1, saved.weight_decay, saved.weight_min, saved.bias_max) == ('tanh', True, .85, .001, -.5, .1)
    assert 'Advanced settings (' in client.get('/admin/models').text
    assert client.post('/admin/models/settings', data=advanced | {'weight_min': '2'}).status_code == 422
    # Settings saved before the 1,000-epoch minimum fall back to the defaults: 1,000 epochs at alpha 0.0001.
    automation.save(repo, 'training_settings', {'epochs': 500, 'learning_rate': .003})
    settings, epochs = load_saved(repo)
    assert epochs == 1000 and settings.learning_rate == .0001
    # Each model has a details page; models not in use can be deleted and earlier versions restored. Models are never continued from another model.
    page = client.get('/admin/model-library').text
    assert f'href="/admin/models/{"e" * 32}"' in page and 'Use this model' in page and '>Delete<' in page and 'Continue training' not in page
    detail = client.get('/admin/models/' + 'b' * 32)
    assert detail.status_code == 200 and 'Accuracy against the test rules' in detail.text and 'Table 10' not in detail.text and 'Total epochs' in detail.text
    assert client.get('/admin/models/' + 'z' * 32).status_code == 404
    assert 'Use this model' in client.get('/admin/models/' + 'b' * 32).text and '>Test<' in client.get('/admin/models/' + 'c' * 32).text, 'Use or Test from a model page too, like its row in Saved models'
    for done in processes:
        done.returncode = 0
    processes.clear()
    assert client.post('/admin/models/continue', data={'token': token, 'version': 'b' * 32}).status_code in (404, 405)
    assert client.post('/admin/models/test', data={'token': token, 'version': 'b' * 32}, follow_redirects=False).status_code == 303
    assert processes[0].args[0][-2:] == ['test', 'b' * 32]
    # While that job runs, an untested model it is not using can still be deleted; the one it uses cannot.
    assert client.post('/admin/models/delete', data={'token': token, 'version': 'c' * 32}, follow_redirects=False).status_code == 303
    assert client.post('/admin/models/delete', data={'token': token, 'version': 'b' * 32}).status_code == 409
    processes[0].returncode = 0
    assert client.post('/admin/models/delete', data={'token': token, 'version': 'a' * 32}).status_code == 422
    assert client.post('/admin/models/delete', data={'token': token, 'version': 'd' * 32}, follow_redirects=False).status_code == 303
    assert 'd' * 32 not in [m['id'] for m in repo.models()]


def test_model_approval_rejection_and_restore(repo, client, monkeypatch):
    model(repo, 'a' * 32, 'approved', admin_tested=True, eligible=True)
    model(repo, 'b' * 32, 'candidate', admin_tested=True, eligible=True)
    model(repo, 'c' * 32, 'candidate')
    calls = []
    monkeypatch.setattr(prepared_market, 'preflight_candidate', lambda repo, target, progress: calls.append(('preflight', target['id'])) or progress('ok'))
    monkeypatch.setattr(prepared_market, 'prepare', lambda repo, progress: calls.append('prepare') or progress('ok'))
    token = sign_in(client)
    post = lambda version, action, **kw: client.post('/admin/models/transition', data={'token': token, 'version': version, 'action': action}, **kw)
    assert post('b' * 32, 'bogus').status_code == 422
    assert post('c' * 32, 'approve').status_code == 422
    assert post('b' * 32, 'approve', follow_redirects=False).status_code == 303
    assert {m['id'][0]: m['state'] for m in repo.models()} == {'a': 'retired', 'b': 'approved', 'c': 'candidate'}
    assert calls == [('preflight', 'b' * 32), 'prepare']
    recovery = client.get('/admin/backups').text
    assert 'Model aaaaaaaa' in recovery and 'Restore model' in recovery and 'Review model' in recovery
    assert post('a' * 32, 'rollback', headers={'referer': 'http://testserver/admin/backups'}, follow_redirects=False).headers['location'] == '/admin/backups'
    assert post('c' * 32, 'reject', follow_redirects=False).status_code == 303
    assert {m['id'][0]: m['state'] for m in repo.models()} == {'a': 'approved', 'b': 'retired', 'c': 'rejected'}
    with FileLock(lock_path(client)):
        assert post('c' * 32, 'reject').status_code == 409


def test_system_tests(repo, client, processes):
    token = sign_in(client)
    from marketmirror.operations import test_record
    test_record.record(repo, 'weekly', now(), True, 'PASS all')
    test_record.record(repo, 'startup', now(), False, 'FAIL')
    with repo.engine.begin() as c:
        c.execute(insert(schema.test_runs).values(kind='manual', started_at=now()))
    page = client.get('/admin/tests').text
    for text in ('Test categories', 'Full suite on the weekly schedule', 'Passed', 'Failed', 'Running', 'Run all tests', 'Latest test run output', 'Results and coverage summary'):
        assert text in page, text
    first = repo.rows(select(schema.test_runs))[0]['test_run_id']
    assert 'PASS all' in client.get(f'/admin/tests/{first}').text
    assert client.get('/admin/tests/9999').status_code == 404
    assert client.post('/admin/tests/run', data={'token': token}, follow_redirects=False).headers['location'] == '/admin/tests#tests-run'
    assert 'The full test suite is running' in client.get('/admin/tests').text
    assert client.post('/admin/tests/run', data={'token': token}).status_code == 409
    (client.app.state.admin.reports / 'python-summary.txt').write_text('100% coverage')
    assert '100% coverage' in client.get('/admin/tests').text


def test_alerts_and_logs(repo, client):
    token = sign_in(client)
    from marketmirror.operations.notify import notify
    notify(repo, 'problem', 'A long problem report ' + 'x' * 100)
    page = client.get('/admin/alerts').text
    assert 'Problem report' in page and '>Clear<' in page and 'Clear all alerts' in page and 'Recent events' in page and 'Copy output' not in page
    for name in context.LOGS:
        assert client.get(f'/admin/logs/{name}', follow_redirects=False).headers['location'] == f'/admin/tests?log={name}#logs'
        assert 'data-copy="log-' in client.get(f'/admin/tests?log={name}').text or 'data-copy=' in client.get(f'/admin/tests?log={name}').text
    assert client.get('/admin/logs/unknown').status_code == 404
    assert 'Administrator jobs' in client.get('/admin/tests?log=unknown').text
    assert client.post('/admin/alerts/clear', data={'token': token}, follow_redirects=False).status_code == 303
    assert 'No open alerts' in client.get('/admin/alerts').text


def test_settings_and_notices(repo, client):
    token = sign_in(client)
    page = client.get('/admin/settings').text
    for text in ('Notifications', 'Maintenance notices', 'Add maintenance notice', 'type="reset">Cancel'):
        assert text in page, text
    assert 'Data sources and keys' in client.get('/admin/sources').text and 'Data sources and keys' not in page
    for text in ('Schedules and jobs', 'Save schedule', 'name="max_parallel"'):
        assert text in page, text
    saved = client.post('/admin/settings/schedule', data={'token': token, 'download': '1', 'train': '1', 'month_day': '5', 'refresh_hour': '3', 'test_weekday': '2', 'test_hour': '4', 'time_zone': 'America/New_York'}, follow_redirects=False)
    assert saved.status_code == 303 and saved.headers['location'].endswith('/admin/settings#tab-schedule')
    assert automation.policy(repo)['month_day'] == 5 and automation.policy(repo)['time_zone'] == 'America/New_York'
    assert client.post('/admin/settings/schedule', data={'token': token, 'month_day': '40'}).status_code == 422
    assert client.post('/admin/settings/gaps', data={'token': token, 'consecutive': '4'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/settings/gaps', data={'token': token, 'consecutive': '99'}).status_code == 422
    start = now() + timedelta(days=4)
    form = {'token': token, 'starts_at': start.strftime('%Y-%m-%dT%H:%M'), 'ends_at': (start + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M'), 'message': 'Planned.'}
    assert client.post('/admin/settings/notice', data=form, follow_redirects=False).status_code == 303
    assert client.post('/admin/settings/notice', data=form | {'starts_at': 'x'}).status_code == 422
    listed = client.get('/admin/settings').text
    assert 'Planned.' in listed and 'UTC' in listed and 'id="tab-maintenance"' in listed
    from zoneinfo import ZoneInfo
    entered = start.replace(second=0, microsecond=0, tzinfo=ZoneInfo('America/New_York'))
    assert notices.upcoming(repo)[0]['starts_at'] == entered.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%MZ')
    ident = notices.upcoming(repo)[0]['id']
    assert client.post('/admin/settings/notice-cancel', data={'token': token, 'id': str(ident)}, follow_redirects=False).status_code == 303
    assert client.post('/admin/settings/notice-cancel', data={'token': token, 'id': str(ident)}).status_code == 422
    assert client.get('/admin/instructions/Email.txt').status_code == 200
    assert client.get('/admin/instructions/.env').status_code == 404


def test_backups_create_and_restore(repo, client, tmp_path, monkeypatch):
    token = sign_in(client)
    monkeypatch.setattr(backup_tools, 'ROOT', tmp_path)
    assert 'No backups yet' in client.get('/admin/backups').text and client.get('/admin/recovery', follow_redirects=False).headers['location'] == '/admin/backups'
    made = Mock(return_value=tmp_path / 'new.sql')
    monkeypatch.setattr(backup_tools, 'backup', made)
    assert client.post('/admin/recovery/backup', data={'token': token}, follow_redirects=False).headers['location'] == '/admin/backups#backups'
    assert any('Backup created: new.sql' in e['description'] for e in repo.rows(select(schema.events)))
    made.side_effect = RuntimeError('no mysqldump')
    assert client.post('/admin/recovery/backup', data={'token': token}).status_code == 500
    with FileLock(lock_path(client)):
        assert client.post('/admin/recovery/backup', data={'token': token}).status_code == 409
    (tmp_path / 'runtime' / 'backups').mkdir(parents=True)
    (tmp_path / 'runtime' / 'backups' / 'one.sql').write_text('dump')
    page = client.get('/admin/backups').text
    assert 'one.sql' in page and 'Restore backup' in page and 'Confirm restore' in page
    form = {'token': token, 'backup': 'one.sql', 'password': PASSWORD}
    assert client.post('/admin/recovery/restore', data=form).status_code == 422
    assert client.post('/admin/recovery/restore', data=form | {'confirm': '1', 'code': '000000', 'password': 'wrong'}).status_code == 403
    restore = Mock(return_value={'restored': 'one.sql', 'safety_backup': 'safe.sql', 'verified': False})
    monkeypatch.setattr(backup_tools, 'restore', restore)
    assert client.post('/admin/recovery/restore', data=form | {'confirm': '1', 'code': fresh_code()}, follow_redirects=False).headers['location'] == '/admin/login'
    assert any('verification FAILED' in e['description'] for e in repo.rows(select(schema.events)))
    token = sign_in(client)
    for error, status in ((ValueError('Select a listed backup file.'), 422), (RuntimeError('mysql'), 500)):
        monkeypatch.setattr(backup_tools, 'restore', Mock(side_effect=error))
        assert client.post('/admin/recovery/restore', data=form | {'token': token, 'confirm': '1', 'code': fresh_code()}).status_code == status
    with FileLock(lock_path(client)):
        assert client.post('/admin/recovery/restore', data=form | {'token': token, 'confirm': '1', 'code': fresh_code()}).status_code == 409


def test_account_security(repo, client):
    token = sign_in(client)
    assert '0 unused codes remain' in client.get('/admin/accounts').text and 'Your password' in client.get('/admin/accounts').text
    assert client.post('/admin/settings/recovery-codes', data={'token': token, 'password': 'wrong', 'code': fresh_code()}).status_code == 403
    shown = client.post('/admin/settings/recovery-codes', data={'token': token, 'password': PASSWORD, 'code': fresh_code()})
    codes = re.findall(r'<code>([A-Z0-9-]{14})</code>', shown.text)
    assert len(codes) == 10 and shown.headers['referrer-policy'] == 'no-referrer' and 'Copy codes' in shown.text
    assert '10 unused codes remain' in client.get('/admin/accounts').text
    assert client.post('/admin/settings/password', data={'token': token, 'old': 'wrong', 'new': 'x' * 20}).status_code == 422
    assert client.post('/admin/settings/password', data={'token': token, 'old': PASSWORD, 'new': 'A much longer new password 2026'}, follow_redirects=False).status_code == 303
    client.cookies.clear()
    client.post('/admin/login', data={'username': 'admin', 'password': 'A much longer new password 2026'})
    assert client.post('/admin/login/verify', data={'code': codes[0]}, follow_redirects=False).headers['location'] == '/admin'
    client.cookies.clear()
    client.post('/admin/login', data={'username': 'admin', 'password': 'A much longer new password 2026'})
    assert client.post('/admin/login/verify', data={'code': codes[0]}).status_code == 401


def test_learn_guide(client):
    """The admin guide explains each page, the estimates, held revisions, training and accuracy in plain words."""
    sign_in(client)
    page = client.get('/admin/learn')
    assert page.status_code == 200
    for text in ('What Market Mirror does', 'What to do each week', 'Linear interpolation', 'Held revisions', 'MAPE (mean absolute percentage error)',
                 'MAE (mean absolute error)', 'Beta 1', 'Learning rate (alpha', 'Optimizer (weight update method)', 'No data leakage', 'Where training did well', 'href="/admin/learn"'):
        assert text in page.text, text
    assert 'href="/admin/learn#training"' in client.get('/admin/models').text


def test_training_center(repo, client, processes):
    """One dashboard to train, continue, test and watch models: meters, charts and events from the live job log."""
    token = sign_in(client)
    model(repo, 'a' * 32, 'approved', admin_tested=True, eligible=True)
    # Models and the training center are one page; the old address opens it.
    assert client.get('/admin/training', follow_redirects=False).headers['location'] == '/admin/models#train-model'
    page = client.get('/admin/models')
    assert page.status_code == 200 and page.text.count('Advanced settings') == 1 and 'id="job"' not in page.text
    # Testing is its own page with its own dashboard.
    testing = client.get('/admin/testing')
    assert testing.status_code == 200 and 'Advanced settings' not in testing.text and 'lossChart' not in testing.text
    both = page.text + testing.text
    assert 'Watch training</h2>' not in client.get('/admin/models').text, 'the card is already called Train and watch'
    for text in ('lossChart', 'scoreChart', 'detailTable', 'Train new model',
                 'data-job-select', 'Advanced settings', 'Default (recommended)', '/static/training.mjs', 'Test rules'):
        assert text in both, text
    from marketmirror.admin.pages import training
    parsed = training.parse_job_log('old\n=== Model training started x ===\nTraining five-output candidate abc\nEpoch 1/40: training loss 0.9; validation loss 1.0\n'
                                    'Epoch 2/40: training loss 0.8; validation loss 0.95\nEpoch 2: validation stopped improving; alpha 0.0001 -> 0.00015\n'
                                    'Epoch 3/40: training loss 0.7; validation loss 0.9\nIndependent downturn test: 2008-01 through 2008-12\nEpoch 1/40: training loss 5; validation loss 5\n'
                                    'Testing 3/5: independent downturn evaluation\n')
    assert [e['epoch'] for e in parsed['epochs']] == [1, 2, 3] and parsed['maximum'] == 40
    assert parsed['epochs'][0]['alpha'] == 0.0001 and parsed['epochs'][2]['alpha'] == 0.00015
    assert parsed['stage'] == {'number': 3, 'text': 'independent downturn evaluation'}
    assert [e['kind'] for e in parsed['events']] == ['note', 'alpha', 'note', 'stage']
    assert training.ranges_from(parsed['epochs'], 2)[0] == {'first': 1, 'last': 2, 'average': 0.975, 'lowest': 0.95, 'highest': 1.0, 'alpha': 0.0001}
    live = client.get('/admin/training/data').json()
    assert live['mode'] == 'live' and live['latest_model'] == 'a' * 32 and 'architecture' in live
    saved = client.get('/admin/training/data?model=' + 'a' * 32).json()
    assert saved['mode'] == 'model' and saved['accuracy'] and saved['id'] == 'a' * 32
    assert client.get('/admin/training/data?model=bad').status_code == 422
    assert client.post('/admin/models/settings/reset', data={'token': token}, follow_redirects=False).status_code == 303
    assert client.post('/admin/job/train', data={'token': token}, headers={'referer': 'http://testserver/admin/models'},
                       follow_redirects=False).headers['location'] == '/admin/models'


def test_calculation_settings_and_gap_methods(repo, client):
    """Settings > Calculations: presets, each value, reset; and how missing data points are filled."""
    from marketmirror.finance import calc_settings, loans
    from marketmirror.finance.expenses import defaults
    from marketmirror.data import estimates, gap_policy
    token = sign_in(client)
    page = client.get('/admin/settings').text
    for text in ('Calculations', 'Market Mirror defaults', 'Higher costs (cautious)', 'Restore defaults', '<summary>Loan rules</summary>', 'Get national numbers', 'name="terms" value="10, 15, 20, 25, 30"', '10, 20 and 25 are estimates'):
        assert text in page, text
    # FR-ADM-07: the refresh date and weekly tests are on Settings; the gap limit and hold limits are with the data, on Data updates > Sources and rules.
    sched = page[page.index('id="tab-schedule"'):page.index('id="tab-site"')]
    assert 'Next scheduled download:' in sched and 'name="time_zone"' in sched and 'Update time (P' in sched and 'Weekly test day' in sched
    rules = client.get('/admin/sources').text
    assert 'How gaps are filled' in rules and 'Steady growth' in rules and 'Missing data points' in rules and 'Hold limits for revisions' in rules
    assert 'href="/admin/sources"' in client.get('/admin/models').text and 'href="/admin/settings#tab-schedule"' in client.get('/admin/data').text
    assert client.post('/admin/settings/calculations', data={'token': token, 'preset': 'higher'}, follow_redirects=False).status_code == 303
    assert defaults(repo)[0]['closing'] == .04 and 'Higher costs' in client.get('/admin/settings').text
    custom = {k: str(v) for k, v in calc_settings.REPORT.items()} | {'token': token, 'conventional_pmi': '1%', 'insurance': '2,000'}
    assert client.post('/admin/settings/calculations', data=custom, follow_redirects=False).status_code == 303
    calc_settings.load(repo)
    assert loans.strategy('conventional').build(100000, 5000, 30).annual_mi == .01 and 'Your own numbers' in client.get('/admin/settings').text
    assert client.post('/admin/settings/calculations', data=custom | {'tax': '9%'}).status_code == 422
    assert client.post('/admin/settings/calculations', data={'token': token, 'preset': 'report'}, follow_redirects=False).status_code == 303
    assert calc_settings.load(repo) == calc_settings.REPORT
    # Gap filling: steady growth follows percent growth; carry forward repeats; the choice is saved.
    observed = {'2020-01': 100., '2020-04': 133.1}
    assert round(estimates.linear(observed, 'home', 3, 'growth')['2020-02']['value'], 6) == 110.
    assert estimates.linear(observed, 'home', 3, 'carry')['2020-03']['value'] == 100.
    assert estimates.linear(observed, 'home', 3)['2020-02']['method'] == 'Linear interpolation'
    assert client.post('/admin/settings/gaps', data={'token': token, 'consecutive': '3', 'method': 'growth'}, follow_redirects=False).status_code == 303
    assert gap_policy.load(repo) == gap_policy.GapPolicy(3, 'growth')
    assert client.post('/admin/settings/gaps', data={'token': token, 'consecutive': '3', 'method': 'lstm'}).status_code == 422


def test_admin_times_show_in_the_site_time_zone(monkeypatch):
    """Times are stored in UTC and shown in Pacific time (MM_DISPLAY_TZ) with the zone, not as raw UTC."""
    from marketmirror.admin import ui
    monkeypatch.delenv('MM_DISPLAY_TZ', raising=False)
    assert ui.when('2026-12-18T06:06:00+00:00') == 'December 17, 2026 at 10:06 PM PST'
    assert ui.when('2026-07-01 20:00:00') == 'July 1, 2026 at 1:00 PM PDT'
    assert ui.when('2026-09') == 'September 2026'
    monkeypatch.setenv('MM_DISPLAY_TZ', 'UTC')
    assert ui.when('2026-12-18T06:06:00+00:00') == 'December 18, 2026 at 6:06 AM UTC'


def test_training_and_testing_are_separate(client):
    """Train: settings first, then train and watch. Test: the rules first, then the new models, then watch a test."""
    token = sign_in(client)
    training, testing = client.get('/admin/models').text, client.get('/admin/testing').text
    assert training.index('1. Settings') < training.index('Settings file') < training.index('Use preset') < training.index('Save settings') < training.index('2. Train new model and watch') < training.index('lossChart')
    assert 'Test rules' not in training and 'accuracyChart' not in training and 'Save test settings' not in training
    # Three tabs: the models to test first, then the live test, then the rules.
    assert testing.index('>New models (') < testing.index('>Watch a test</button>') < testing.index('>Test rules</button>')
    assert testing.index('id="test-new"') < testing.index('id="test-watch"') < testing.index('scoreChart') < testing.index('id="test-rules"') < testing.index('Start from a preset')
    assert 'Advanced settings' not in testing and 'lossChart' not in testing and 'Default values' in testing
    assert '/static/training.mjs' in testing and 'href="/admin/testing"' in training
    assert client.post('/admin/models/test-settings', data={'token': token, 'limit_home_12': '4.5', 'limit_home_24': '9', 'margin': '0', 'tolerance': '0',
                       'downturn_allowance': '0', 'beat_baseline': 'true'}, follow_redirects=False).status_code == 303
    from marketmirror.forecasting import test_settings
    saved = test_settings.load(client.app.state.repo)
    assert saved.limit('home_lower') == 4.5 and saved.effective_limit('home', 24) == 8 and saved.looser_than_report('home', 24) and saved.acceptance('home_lower') == (12, 4.5)
    page = client.get('/admin/testing').text
    assert 'Looser than the standard limits' in page and 'yours is looser' in page and 'Table 10' not in page
    assert client.post('/admin/models/test-settings', data={'token': token, 'limit_home_12': '500'}).status_code == 422
    assert client.post('/admin/models/test-settings', data={'token': token, 'margin': '5', 'beat_baseline': 'true'}, follow_redirects=False).status_code == 303
    margin = test_settings.load(client.app.state.repo)
    assert margin.beats(5.2, 5.0) and not margin.beats(5.3, 5.0) and test_settings.meets_report(margin) and not test_settings.DEFAULTS.beats(5.0, 5.0)
    assert client.post('/admin/models/test-settings/reset', data={'token': token}, follow_redirects=False).status_code == 303
    assert test_settings.load(client.app.state.repo) == test_settings.DEFAULTS
    # Presets, Default first: stricter makes every limit 20% smaller; Default restores the report's rules.
    assert client.post('/admin/models/test-settings/preset', data={'token': token, 'preset': 'stricter'}, follow_redirects=False).status_code == 303
    assert test_settings.load(client.app.state.repo).limit_home_12 == 4.0 and test_settings.load(client.app.state.repo).limit_rent_120 == 20.0
    assert client.post('/admin/models/test-settings/preset', data={'token': token, 'preset': 'margin'}, follow_redirects=False).status_code == 303
    assert test_settings.load(client.app.state.repo).margin == 5.0
    assert client.post('/admin/models/test-settings/preset', data={'token': token, 'preset': 'nope'}).status_code == 422
    assert client.post('/admin/models/test-settings/preset', data={'token': token, 'preset': 'default'}, follow_redirects=False).status_code == 303
    assert test_settings.load(client.app.state.repo) == test_settings.DEFAULTS


def test_backups_can_be_deleted_and_storage_is_shown(client, monkeypatch, tmp_path):
    from marketmirror.operations import backup_tools
    import os, time
    folder = tmp_path / 'runtime' / 'backups'; folder.mkdir(parents=True)
    old, new = folder / 'old.sql', folder / 'new.sql'
    old.write_text('x'); new.write_text('y')
    os.utime(old, (time.time() - 100, time.time() - 100))
    monkeypatch.setattr(backup_tools, 'ROOT', tmp_path)
    token = sign_in(client)
    page = client.get('/admin/backups').text
    assert 'Storage used' in page and 'Protected copy, always kept' in page and 'Delete backup' in page and 'Whole disk' in page and 'Within Market Mirror' in page
    assert 'Memory used' in page and 'id="memory"' in page and page.index('Memory used') < page.index('Storage used') and 'forecasting library (PyTorch)' in page
    from marketmirror.admin.pages.recovery import memory_chart
    chart = memory_chart({'total_mb': 4096, 'used_mb': 1300, 'percent': 31.7}, [('Market Mirror site', 700), ('Database (MySQL)', 400)])
    assert '32% <small>of 4.0 GB in use</small>' in chart and 'Whole server' in chart and 'What is using it' in chart and 'Market Mirror site <strong>734.0 MB' in chart
    assert 'could not be read' in memory_chart({'total_mb': 0, 'used_mb': 0, 'percent': 0}, []) and 'What is using it' not in memory_chart({'total_mb': 10, 'used_mb': 1, 'percent': 10}, [])
    assert '/admin/backups#memory' in client.get('/admin').text
    assert page.index('>Open</a>') < page.index('>Restore</button>') < page.rindex('Delete backup')
    assert client.post('/admin/recovery/delete', data={'token': token, 'backup': 'new.sql'}).status_code == 422
    assert client.post('/admin/recovery/delete', data={'token': token, 'backup': '../x.sql'}).status_code == 422
    assert client.post('/admin/recovery/delete', data={'token': token, 'backup': 'old.sql'}, follow_redirects=False).status_code == 303
    assert not old.exists() and new.exists()
    a, b = folder / 'a.sql', folder / 'b.sql'
    a.write_text('a'); b.write_text('b')
    for path, age in ((a, 300), (b, 200)):
        os.utime(path, (time.time() - age, time.time() - age))
    page = client.get('/admin/backups').text
    assert 'id="backupBar" role="group" aria-label="Actions for the selected backups" hidden' in page and 'name="pick" form="backupDelete"' in page and '/static/backups.mjs' in page and 'data-pick-tools="backups"' in page and 'data-pick="backups"' in page
    assert client.post('/admin/recovery/delete-many', data={'token': token}).status_code == 422
    assert client.post('/admin/recovery/delete-many', data={'token': token, 'pick': 'new.sql'}).status_code == 422
    done = client.post('/admin/recovery/delete-many', data={'token': token, 'pick': ['a.sql', 'b.sql', 'new.sql']}, follow_redirects=False)
    assert done.status_code == 303 and not a.exists() and not b.exists() and new.exists()


def test_tests_and_logs_can_be_cleared(client):
    from marketmirror.database.design import test_runs
    from marketmirror.database.repository import now
    from marketmirror.operations import test_record
    from sqlalchemy import select
    token = sign_in(client)
    repo = client.app.state.repo
    test_record.record(repo, 'startup', now(), True, 'ok')
    assert 'Clear previous runs' in client.get('/admin/tests').text
    assert client.post('/admin/tests/clear-runs', data={'token': token}, follow_redirects=False).status_code == 303
    assert repo.rows(select(test_runs)) == []
    assert client.post('/admin/tests/logs/clear', data={'token': token, 'log': 'nope'}).status_code == 404
    assert client.post('/admin/tests/logs/clear', data={'token': token, 'log': 'scheduled'}, follow_redirects=False).status_code == 303


def test_classic_view_setting(client):
    """Four fixed views, chosen in one place: Week 1 proposal, Classic, Newer and Sidebar. No layout editor."""
    token = sign_in(client)
    assert client.get('/api/public/view').json()['view'] == 'modern'
    page = client.get('/admin/settings').text
    picks = page[page.index('id="siteLook"'):]
    assert picks.index('Week 1 proposal') < picks.index('Classic') < picks.index('Newer') and 'In a sidebar' in picks and 'id="sitePreview"' in page
    assert 'layoutEditor' not in page and 'layout_editor.mjs' not in page and 'Site layout (beta)' not in page
    for view in ('classic', 'week1', 'modern'):
        assert client.post('/admin/settings/view', data={'token': token, 'view': view}, follow_redirects=False).status_code == 303
        served = client.get('/api/public/view').json()
        assert served['view'] == view and served['layout']['beta'] is False
    assert client.post('/admin/settings/view', data={'token': token, 'view': 'modern', 'nav': 'sidebar'}, follow_redirects=False).status_code == 303
    served = client.get('/api/public/view').json()
    assert served['view'] == 'sidebar' and served['layout']['beta'] is True, 'Sidebar is Newer with the links in a left sidebar'
    assert 'value="sidebar" checked' in client.get('/admin/settings').text
    assert client.post('/admin/settings/view', data={'token': token, 'view': 'classic', 'nav': 'sidebar'}, follow_redirects=False).status_code == 303
    assert client.get('/api/public/view').json()['view'] == 'classic', 'The sidebar only goes with the Newer look'
    assert client.post('/admin/settings/view', data={'token': token, 'view': 'odd'}).status_code == 422
    assert client.post('/admin/settings/layout', data={'token': token, 'layout': '{}'}).status_code in (404, 405)
    assert client.get('/static/layout_editor.mjs').status_code == 404


def test_models_has_unnumbered_tabs_and_data_and_held_are_their_own_pages(client, repo):
    sign_in(client)
    page = client.get('/admin/models').text
    assert page.count('<span class="label">Models</span>') == 1 and 'aria-current="page"><span class="icon" aria-hidden="true">◈</span><span class="label">Models</span>' in page
    assert '<span class="label">Data</span>' in page and '<span class="label">Held revisions</span>' not in page and '>Held revisions</a>' in client.get('/admin/data').text
    tabs = page[page.index('class="workflow-tabs"'):page.index('</nav>', page.index('class="workflow-tabs"'))]
    at = 0
    for label in ('Train', 'Test', 'Saved models'):
        at = tabs.index(f'>{label}</a>', at)
    assert 'View training' not in tabs and 'wf-num' not in tabs and 'Model Tuning' not in page and client.get('/admin/scan').status_code == 404
    assert client.get('/admin/models/view', follow_redirects=False).headers['location'] == '/admin/models#train-model'
    assert 'class="workflow-tabs"' in client.get('/admin/data').text and 'class="workflow-tabs"' not in client.get('/admin').text
    from marketmirror.database.design import observation_revisions, data_updates, observations
    repo.replace(dict(key='home', url='u', retrieved_at=now(), sha256='a' * 64), [dict(source='home', region='San Diego, CA', month='2020-01', value=1.)])
    from marketmirror.data.maintenance import hold
    hold(repo, [dict(source='home', month='2020-01', old_value=1., new_value=9.)])
    page = client.get('/admin/models').text
    assert '<span class="label">Data</span><span class="nav-count"><span aria-hidden="true">1</span><span class="visually-hidden">1 held revisions waiting</span></span>' in page


def test_fred_key_is_status_only_on_settings(client, monkeypatch, tmp_path):
    from marketmirror.core import secrets
    monkeypatch.delenv('MM_FRED_API_KEY', raising=False)
    monkeypatch.setattr(secrets, 'ROOT', tmp_path)
    token = sign_in(client)
    page = client.get('/admin/sources').text
    assert 'Needs setup' in page and 'api/fred_key.py' in page and 'name="key"' not in page
    assert client.post('/admin/settings/fred-key', data={'token': token, 'key': 'a' * 32}).status_code in (404, 405)
    secrets.write(secrets.FRED_KEY, 'e' * 32, root=tmp_path)
    page = client.get('/admin/sources').text
    assert 'All set' in page and 'e' * 32 not in page and 'eeee' not in page


def test_models_page_lists_every_model(repo, client):
    sign_in(client)
    model(repo, 'a' * 32, 'approved', admin_tested=True, eligible=True)
    model(repo, 'b' * 32, 'retired', admin_tested=True, eligible=True)
    page = client.get('/admin/model-library').text
    assert 'In use now' in page and 'Can be used (' in page and 'Use this model' in page and '<h1 class="top-title">Saved models</h1>' in page
    assert 'Earlier and rejected models' not in client.get('/admin/models').text
    testing = client.get('/admin/testing').text
    assert 'Check with today' not in testing and 'New models (0)' in testing, 'the check sits beside the model in use on Saved models, not on Test'
    assert 'Check with today&#x27;s numbers' in page or "Check with today's numbers" in page


def test_automatic_testing_after_training_can_be_turned_off(client):
    token = sign_in(client)
    assert 'Test right away' in client.get('/admin/models').text and 'After retraining' in client.get('/admin/models').text
    assert client.post('/admin/models/flow', data={'token': token, 'auto_test': 'false'}, follow_redirects=False).status_code == 303
    from marketmirror.operations import automation
    assert automation.load(client.app.state.repo, 'training_flow') == {'auto_test': False}
    assert 'value="false" selected' in client.get('/admin/models').text


def test_job_bar_follows_training_into_testing():
    from marketmirror.admin.context import phase_of, progress_of
    log = ('=== Model training (new candidate) started x ===\nTraining started: y\nEpoch 3000/3000: a\nTraining finished: candidate b45a91a2b9\n'
           'Model testing started: b45a91a2b9\nTesting 1/5: s\nTesting 2/5: g\nTesting 3/5: independent\nTesting 3/5: downturn refit epoch 1500 of 3000')
    assert phase_of('Model training (new candidate)', log) == ('Testing model b45a91a2 · step 3 of 5', 'testing')
    assert progress_of(log) == 0.9175
    assert phase_of('Model training (new candidate)', '=== Model training ===\nTraining started\nEpoch 10/1000: x')[1] == 'training'


def test_settings_are_grouped_in_tabs_and_steps_show_the_workflow(client):
    sign_in(client)
    page = client.get('/admin/settings').text
    labels = __import__('re').findall(r'role="tab" id="tab-[^"]+"[^>]*>([^<]+)</button>', page)
    assert labels == ['Schedules and jobs', 'Site look', 'Calculations', 'Notifications', 'Maintenance'], 'five tabs (team review)'
    assert '>Server guides</button>' not in page and 'Server guides' in client.get('/admin/learn').text
    maintenance = page[page.index('id="tab-maintenance"'):]
    assert maintenance.index('Maintenance notices') < maintenance.index('<h2>Danger zone</h2>') < maintenance.index('Reset chosen settings') < maintenance.index('Clear all models')
    assert page.count('role="tabpanel"') == 5 and 'name="max_parallel"' in page and 'id="fred"' not in page and '>Site layout (beta)</button>' not in page
    site = page[page.index('id="tab-site"'):page.index('id="tab-calc"')]
    assert 'name="page_logo"' in site, 'pictures, charts and the logo are with the site look'
    assert 'How the public site looks' in page and page.index('How the public site looks') < page.index('id="items"') if 'id="items"' in page else True
    data = client.get('/admin/data').text
    assert 'aria-current="page"><span class="icon" aria-hidden="true">⇅</span><span class="label">Data</span>' in data and 'Last check:' in data
    assert 'class="workflow-tabs"' not in client.get('/admin/settings').text


def test_data_page_shows_when_the_last_check_ran(client):
    from marketmirror.database.repository import now
    sign_in(client)
    client.app.state.repo.event('loaded', 'home: loaded')
    client.app.state.repo.event('unchanged', 'rent: unchanged')
    page = client.get('/admin/data').text
    assert 'Last check:</strong>' in page and '1 downloaded, checked and loaded' in page and '1 checked; no new data' in page


def test_visitor_reports_arrive_in_the_messages_inbox(client):
    from sqlalchemy import select
    from marketmirror.database.design import problem_reports, alerts
    token = sign_in(client)
    repo = client.app.state.repo
    assert client.post('/api/problem', json={'category': 'data', 'message': 'The rent for March looks wrong'}).status_code == 201
    assert client.post('/api/problem', json={'category': 'calculation', 'message': 'The total seems off by $5'}).status_code == 201
    page = client.get('/admin/messages').text
    assert 'The total seems off by $5' in page and 'The rent for March looks wrong' in page and 'New (2)' in page
    assert 'new from visitors' in client.get('/admin').text
    reports = repo.rows(select(problem_reports).order_by(problem_reports.c.report_id))
    assert len(reports) == 2 and {r['category'] for r in reports} == {'data', 'calculation'}
    linked = {a['report_id'] for a in repo.rows(select(alerts))}
    assert linked == {r['report_id'] for r in reports}
    assert all('The total seems off' not in a['message'] for a in repo.rows(select(alerts)))
    new = next(r for r in reports if r['category'] == 'calculation')
    r = client.post('/admin/messages/update', data={'token': token, 'id': str(new['report_id']), 'status': 'resolved', 'note': 'Rounding; explained in Help.'}, follow_redirects=False)
    assert r.status_code == 303
    done = repo.rows(select(problem_reports).where(problem_reports.c.report_id == new['report_id']))[0]
    assert done['status'] == 'resolved' and done['team_note'] == 'Rounding; explained in Help.' and done['updated_by']
    assert repo.rows(select(alerts).where(alerts.c.report_id == new['report_id']))[0]['cleared_at'] is not None
    assert 'Resolved (1)' in client.get('/admin/messages').text
    assert client.post('/admin/messages/update', data={'token': token, 'id': str(new['report_id']), 'status': 'odd'}).status_code == 422
    other = next(r for r in reports if r['category'] == 'data')
    assert client.post('/admin/messages/delete', data={'token': token, 'id': str(other['report_id'])}, follow_redirects=False).status_code == 303
    page = client.get('/admin/messages').text
    assert 'The rent for March looks wrong' not in page and 'All (1)' in page


def test_training_waits_while_revisions_are_held(repo, client, processes, monkeypatch):
    token = sign_in(client)
    monkeypatch.setattr(maintenance, 'pending_revisions', lambda repo: [{'id': 1, 'source': 'home'}])
    page = client.get('/admin/models').text
    assert '1 data revision is held for review' in page and 'href="/admin/held"' in page
    refused = client.post('/admin/job/train', data={'token': token})
    assert refused.status_code == 409 and 'Held revisions' in refused.text and not processes
    monkeypatch.setattr(maintenance, 'pending_revisions', lambda repo: [])
    assert client.post('/admin/job/train', data={'token': token}, follow_redirects=False).status_code == 303 and processes


def test_models_can_be_named_and_renamed(repo, client):
    token = sign_in(client)
    model(repo, 'c' * 32, 'candidate')
    assert 'Model cccccccc' in client.get('/admin/testing').text
    saved = client.post('/admin/models/rename', data={'token': token, 'version': 'c' * 32, 'name': '  Spring   run '}, follow_redirects=False)
    assert saved.status_code == 303
    assert repo.models()[0]['metadata_json']['display_name'] == 'Spring run'
    library = client.get('/admin/testing').text
    assert 'Spring run' in library and 'cccccccc' in library
    detail = client.get('/admin/models/' + 'c' * 32).text
    assert 'value="Spring run"' in detail and 'name="name"' in detail
    assert 'Spring run' in client.get('/admin/testing').text
    assert client.post('/admin/models/rename', data={'token': token, 'version': 'c' * 32, 'name': 'x' * 61}).status_code == 422
    assert client.post('/admin/models/rename', data={'token': token, 'version': 'nope', 'name': 'a'}).status_code == 422
    assert client.post('/admin/models/rename', data={'token': token, 'version': 'd' * 32, 'name': 'a'}).status_code == 422
    assert client.post('/admin/models/rename', data={'token': token, 'version': 'c' * 32, 'name': ''}, follow_redirects=False).status_code == 303
    assert 'display_name' not in repo.models()[0]['metadata_json']
    assert 'Model cccccccc' in client.get('/admin/testing').text


def test_model_files_card_export_delete_and_cleanup(repo, client, processes):
    token = sign_in(client)
    model(repo, 'a' * 32, 'approved')
    model(repo, 'c' * 32, 'candidate')
    page = client.get('/admin/model-library').text
    assert 'Model files' in page and '3. Model files' not in page and 'Total model storage' in page and 'Import models' in page and 'Automatic cleanup' in page
    assert 'Kept: in use or previous' in page and 'Files missing' in page
    assert page.count('data-pick-tools=') == 2 and 'data-pick-tools="untested"' in page and 'data-pick-tools="files"' in page, 'Select all and Clear for each list that can delete'
    assert f'name="pick_{"c" * 32}" value="1" form="del-untested" data-pick="untested"' in page and 'id="del-untested"' in page
    assert f'name="pick_{"a" * 32}" value="1" data-pick="files" disabled' in page, 'the model in use cannot be ticked'
    assert 'Select at least one' in client.post('/admin/models/files/delete', data={'token': token, 'confirm_delete': '1'}).text
    assert client.post('/admin/models/files/delete', data={'token': token, 'pick_' + 'c' * 32: '1'}).status_code == 422
    assert client.post('/admin/models/files/delete', data={'token': token, 'pick_' + 'a' * 32: '1', 'confirm_delete': '1'}).status_code == 422
    gone = client.post('/admin/models/files/delete', data={'token': token, 'pick_' + 'c' * 32: '1', 'confirm_delete': '1', 'back': 'untested'}, follow_redirects=False)
    assert gone.status_code == 303 and gone.headers['location'].endswith('#section-untested'), 'back to the list it was deleted from'
    assert [m['id'] for m in repo.models()] == ['a' * 32]
    assert client.post('/admin/models/files/export', data={'token': token, 'pick_' + 'a' * 32: '1'}).status_code == 422
    assert client.post('/admin/models/files/cleanup', data={'token': token, 'enabled': 'true', 'keep': '3', 'older_than_days': '30', 'every_days': '7'},
                       follow_redirects=False).status_code == 303
    assert '<option value="true" selected>On</option>' in client.get('/admin/model-library').text
    bad = client.post('/admin/models/files/import', files={'file': ('m.zip', b'not a zip', 'application/zip')}, data={'token': token})
    assert bad.status_code == 422 and 'not a Market Mirror' in bad.text
    assert client.post('/admin/models/files/import', files={'file': ('m.zip', b'x', 'application/zip')}, data={'token': 'wrong'}).status_code == 403


def test_hold_limits_form_on_held_revisions(repo, client):
    token = sign_in(client)
    page = client.get('/admin/sources').text
    assert 'Hold limits for revisions' in page and 'name="share_percent"' in page and 'value="50"' in page
    assert 'href="/admin/sources"' in client.get('/admin/held').text
    assert client.post('/admin/held/limits', data={'token': token, 'share_percent': '600', 'stock_points': '10'}).status_code == 422
    assert client.post('/admin/held/limits', data={'token': token, 'share_percent': '30', 'stock_points': '5'}, follow_redirects=False).status_code == 303
    assert maintenance.revision_limits(repo) == {'share': .3, 'stock_points': .05}
    assert 'value="30"' in client.get('/admin/sources').text


def test_stop_buttons_name_what_they_stop():
    from marketmirror.admin.context import stop_button
    assert 'Stop training' in stop_button('t', 'Model training (new candidate)') and 'partial model and checkpoints are deleted' in stop_button('t', 'Model training (new candidate)')
    assert 'Stop testing' in stop_button('t', 'Testing model b45a91a2 · step 3 of 5') and 'No score is saved' in stop_button('t', 'Model tests for b45a91a2')
    assert 'Stop download' in stop_button('t', 'Data update')


def test_backup_window_shows_the_tables_and_hides_sign_in_secrets(client, monkeypatch, tmp_path):
    from marketmirror.operations import backup_tools, backup_view
    folder = tmp_path / 'runtime' / 'backups'
    folder.mkdir(parents=True)
    dump = folder / 'one.sql'
    dump.write_text("-- MySQL dump 10.13  Distrib 8.0\n-- Host: 127.0.0.1    Database: marketmirror\n"
                    "CREATE TABLE `admins` (\n  `username` varchar(64) NOT NULL,\n  `password_hash` varchar(255) NOT NULL\n) ENGINE=InnoDB;\n"
                    "INSERT INTO `admins` VALUES ('admin','$argon2id$secret');\n"
                    "CREATE TABLE `events` (\n  `id` int NOT NULL,\n  `message` text NOT NULL,\n  `api_key` varchar(40)\n) ENGINE=InnoDB;\n"
                    "INSERT INTO `events` VALUES (1,'It\\'s a test, with (brackets)','k1'),(2,'Second\\nline',NULL),(3,'Doubled '' quote',NULL);\n"
                    "-- Dump completed on 2026-12-22 23:00:00\n", encoding='utf-8')
    monkeypatch.setattr(backup_tools, 'ROOT', tmp_path)
    tables = backup_view.read(dump)
    assert [t['name'] for t in tables] == ['admins', 'events'] and tables[0]['hidden'] and tables[0]['rows'] == [] and tables[0]['count'] == 1
    assert tables[1]['rows'] == [['1', "It's a test, with (brackets)", '•••'], ['2', 'Second\nline', None], ['3', "Doubled ' quote", None]] and tables[1]['masked'] == ['api_key']
    assert backup_view.summary(dump)['completed'] == '2026-12-22 23:00:00'
    sign_in(client)
    page = client.get('/admin/backups/view?backup=one.sql').text
    assert 'What is inside' in page and 'Hidden: sign-in secrets' in page and 'api_key masked' in page and 'Restore backup' in page and 'Delete' in page
    assert 'In plain words' in page and 'Models in this backup (0)' in page and 'The activity log' in page, 'what it holds, in plain words, with a note on each table'
    listing = client.get('/admin/backups').text
    assert 'What it holds' in listing and '0 models (0 in use, 0 tested, 0 not tested)' in listing and 'once a day when something changed' in listing
    rows = client.get('/admin/backups/view?backup=one.sql&table=events').text
    assert 'Doubled &#x27; quote' in rows and 'k1' not in rows
    hidden = client.get('/admin/backups/view?backup=one.sql&table=admins').text
    assert 'argon2id' not in hidden and 'holds sign-in secrets' in hidden
    assert client.get('/admin/backups/view?backup=../x.sql').status_code == 404


def test_no_blend_is_offered_or_accepted(repo, client):
    token = sign_in(client)
    model(repo, 'e' * 32, 'candidate', admin_tested=True)
    assert 'blend' not in client.get('/admin/testing').text.lower()
    assert client.post('/admin/models/blend', data={'token': token, 'version': 'e' * 32}).status_code in (404, 405)


def test_working_keeps_you_signed_in_but_a_sign_in_still_ends(repo, client):
    sign_in(client)
    with repo.engine.connect() as c:
        first = c.execute(select(schema.admin_sessions)).mappings().one()
    assert first['created_at'] is not None and abs((first['expires_at'] - first['created_at']) - auth.IDLE) < timedelta(seconds=5)
    def set_end(minutes, started=None):
        with repo.engine.begin() as c:
            values = {'expires_at': now() + timedelta(minutes=minutes)}
            if started is not None:
                values['created_at'] = started
            c.execute(schema.admin_sessions.update().values(**values))
    def end():
        with repo.engine.connect() as c:
            return c.execute(select(schema.admin_sessions.c.expires_at)).scalar_one()
    set_end(10)
    client.get('/admin/job')
    assert end() - now() < timedelta(minutes=11)
    client.get('/admin')
    assert end() - now() > timedelta(minutes=110)
    set_end(10, started=now() - auth.LONGEST + timedelta(minutes=30))
    client.get('/admin')
    assert timedelta(minutes=25) < end() - now() < timedelta(minutes=31)
    set_end(-1)
    assert client.get('/admin', follow_redirects=False).status_code in (302, 303, 401)
    assert auth.touch(repo, None) is None and auth.touch(repo, 'unknown') is None


def test_dashboard_lists_what_needs_attention_first(repo, client):
    sign_in(client)
    page = client.get('/admin').text
    assert 'Needs attention' not in page and '<table' not in page and 'Needs an update' in page and 'class="tile-badge' in page
    windows = page[page.index('windowsHeading'):]
    cards = __import__('re').findall(r'class="tile-label">([^<]+)<', windows) or __import__('re').findall(r'<span class="label">([^<]+)</span>', windows)
    assert '>Dashboard</h1>' in page
    labels = __import__('re').findall(r'<span class="stat-label">([^<]+?) ?(?:<|</span>)', windows)
    assert labels == ['Alerts', 'Held revisions', 'Data updates', 'Models', 'Latest system test', 'Server'], labels
    assert 'class="cards dash-tiles"' in page, 'six windows, three across, without the Settings and Accounts windows'
    from marketmirror.admin.pages.messages import record
    record(repo, 'general', 'The chart is blank', None)
    from marketmirror.operations.notify import notify
    notify(repo, 'failed', 'FRED download failed. The earlier data was kept.')
    model(repo, 'a' * 32, 'approved', display_name='Spring run')
    page = client.get('/admin').text
    # Messages are not listed on the Dashboard; the Alerts window shows a count and the messages are on its page.
    assert 'FRED download failed' not in page and '1 new from visitors' in page and '<span class="visually-hidden">2 to look at</span>' in page
    assert 'Spring run (aaaaaaaa)' in page

def test_every_public_page_gets_the_scheduled_maintenance_with_its_view(client):
    from datetime import datetime, timedelta
    from marketmirror.operations import notices
    assert client.get('/api/public/view').json()['maintenance'] == []
    start = datetime.utcnow() + timedelta(days=4)
    notices.schedule(client.app.state.repo, start, start + timedelta(hours=2), 'Server update', 'admin')
    served = client.get('/api/public/view').json()['maintenance']
    assert len(served) == 1 and served[0]['message'] == 'Server update' and served[0]['active'] is False


def test_months_filled_in_later_wait_in_held_revisions(repo, client, monkeypatch):
    """A later download that reports a month the series was missing does not load it: it waits on Held revisions until Accept."""
    from marketmirror.data.providers import FredAdapter
    from unittest.mock import patch
    token = sign_in(client)
    monkeypatch.setattr(maintenance, 'backup', Mock())
    a = FredAdapter('rate30', 'https://example.com/rate30')
    first = b'DATE,RATE\n2020-01-01,3\n2020-03-01,3.2\n'
    with patch.object(FredAdapter, 'download', return_value=first):
        maintenance.refresh(repo, [a], Mock())
    later = b'DATE,RATE\n2020-01-01,3\n2020-02-01,3.1\n2020-03-01,3.2\n2020-04-01,3.3\n'
    with patch.object(FredAdapter, 'download', return_value=later):
        maintenance.refresh(repo, [a], Mock())
    months = {r['month'] for r in repo.rows(select(schema.observations))}
    assert months == {'2020-01', '2020-03', '2020-04'}, 'a new latest month loads; the filled-in gap does not'
    [held] = maintenance.pending_revisions(repo)
    assert held['month'] == '2020-02' and held['old_value'] is None and held['new_value'] == 3.1 and held['id'] < 0
    page = client.get('/admin/held').text
    assert 'Missing (estimated)' in page and 'Filled in' in page and 'months that were missing but a later update filled in' in page
    assert '<span class="visually-hidden">1 held revisions waiting</span>' in page
    assert client.post('/admin/revision-decision', data={'token': token, 'id': str(held['id']), 'decision': 'accept'}, follow_redirects=False).status_code == 303
    assert '2020-02' in {r['month'] for r in repo.rows(select(schema.observations))} and maintenance.pending_revisions(repo) == []
    assert client.post('/admin/revision-decision', data={'token': token, 'id': str(held['id']), 'decision': 'reject'}).status_code == 422


def test_rejected_filled_in_month_is_not_held_again(repo, client, monkeypatch):
    from marketmirror.data.providers import FredAdapter
    from unittest.mock import patch
    token = sign_in(client)
    monkeypatch.setattr(maintenance, 'backup', Mock())
    a = FredAdapter('rate30', 'https://example.com/rate30')
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,3\n2020-03-01,3.2\n'):
        maintenance.refresh(repo, [a], Mock())
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,3\n2020-02-01,3.1\n2020-03-01,3.2\n'):
        maintenance.refresh(repo, [a], Mock())
    [held] = maintenance.pending_revisions(repo)
    assert client.post('/admin/revision-decision', data={'token': token, 'id': str(held['id']), 'decision': 'reject'}, follow_redirects=False).status_code == 303
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,3\n2020-02-01,3.1\n2020-03-01,3.2\n '):
        maintenance.refresh(repo, [a], Mock())
    assert maintenance.pending_revisions(repo) == [] and '2020-02' not in {r['month'] for r in repo.rows(select(schema.observations))}


def test_national_numbers_by_year_feed_the_calculations(repo, client, monkeypatch):
    """Property tax and renters insurance can follow a national number: the newest year (kept up to date) or a chosen year."""
    from marketmirror.finance import calc_settings, national_values
    token = sign_in(client)

    class Reply:
        def __init__(self, data, code=200):
            self.data, self.status_code = data, code
        def json(self):
            return self.data
        def raise_for_status(self):
            pass

    def get(url, params=None, **_):
        if 'census' in url:
            year = int(url.split('/data/')[1][:4])
            return Reply([['B25103_001E', 'B25077_001E', 'us'], [str(2000 + year - 2000 + 1000), '250000', '1']]) if year in (2019, 2023) else Reply(None, 404)
        months = [{'date': f'{y}-{m:02d}-01', 'value': str(100 if y == 2024 else 110)} for y in (2024, 2025) for m in range(1, 13)]
        return Reply({'observations': months + [{'date': '2026-01-01', 'value': '120'}]})
    monkeypatch.setenv(national_values.CENSUS_KEY, 'k' * 40)
    monkeypatch.setenv('MM_FRED_API_KEY', 'f' * 32)
    table = national_values.refresh(repo, get=get)
    assert table['tax'] == {'2019': round(3019 / 250000, 5), '2023': round(3023 / 250000, 5)}
    assert table['renter_insurance'] == {'2024': round(240 * 100 / 110, 2), '2025': 240.0}, 'only full years; the default year is the anchor'
    page = client.get('/admin/settings').text
    assert 'name="src_tax"' in page and 'National, 2019: 1.21%' in page and 'National, newest year (2023' in page
    form = {k: str(v) for k, v in calc_settings.REPORT.items()} | {'token': token, 'src_tax': 'latest', 'src_renter_insurance': '2024'}
    assert client.post('/admin/settings/calculations', data=form, follow_redirects=False).status_code == 303
    values = calc_settings.load(repo)
    assert values['tax'] == table['tax']['2023'] and values['renter_insurance'] == table['renter_insurance']['2024']
    assert client.post('/admin/settings/calculations', data=form | {'src_tax': '1999'}).status_code == 422
    # A preset goes back to typed numbers everywhere.
    assert client.post('/admin/settings/calculations', data={'token': token, 'preset': 'report'}, follow_redirects=False).status_code == 303
    assert national_values.sources(repo) == {'tax': 'typed', 'renter_insurance': 'typed'} and calc_settings.load(repo) == calc_settings.REPORT


def test_test_buttons_show_testing_now_and_land_on_the_test_charts(repo, client, processes):
    sign_in(client)
    model(repo, 'b' * 32, 'candidate', admin_tested=True, eligible=True)
    page = client.get('/admin/testing').text
    assert 'data-land="test-model"' in page and 'id="testView"' in page and 'Scorecard' in page
    from unittest.mock import patch
    from marketmirror.admin.context import Context
    with patch.object(Context, 'using', lambda self, v: v == 'b' * 32):
        assert 'Testing now…' in client.get('/admin/testing').text and 'Testing now…' in client.get('/admin/model-library').text
    train = client.get('/admin/models').text
    assert 'class="start-train"' in train and 'Train models with random settings' not in train and 'id="trainView"' in train and 'Guesses vs real' not in train and 'Model layout' not in train and 'What happened' not in train and 'Miss by output' in train



def test_training_log_gives_guesses_and_average_miss_by_output():
    import json
    from marketmirror.admin.pages.training import parse_job_log
    point = {'epoch': 10, 'months': ['2020-01', '2020-02'], 'series': {'home': {'actual': [1.0, None], 'predicted': [0.5, 2.0]}, 'rent': {'actual': [0.2, 0.4], 'predicted': [0.2, 0.2]}}}
    log = ('=== Model training (new candidate) started x ===\nEpoch 1/20: training loss 1.0; validation loss 2.0; alpha 0.0001\n'
           f'TrainChart {json.dumps(point)}\nEpoch 10/20: training loss 0.5; validation loss 1.0; alpha 0.0001\nTrainChart not json\n')
    parsed = parse_job_log(log)
    assert parsed['train_chart']['epoch'] == 10 and parsed['train_errors'] == [{'epoch': 10, 'errors': {'home': 0.5, 'rent': 0.1}}]
    assert len(parsed['epochs']) == 2 and not any('TrainChart' in m for m in parsed['messages']), 'chart lines stay out of the messages'


def test_a_test_that_stopped_early_says_so(repo, client, isolated_runtime, monkeypatch):
    """When Test again stops with an error, the table says so instead of showing the old scores as if they were new."""
    import json
    from marketmirror.forecasting import five_series
    sign_in(client)
    folder = isolated_runtime / 'runtime' / 'models' / ('c' * 32)
    folder.mkdir(parents=True)
    repo.candidate(dict(id='c' * 32, state='candidate', artifact=f'runtime/models/{"c" * 32}/model.pt',
                        metadata_json={'protocol': 'five-v1', 'trained_at': '2026-12-01T00:00:00', 'admin_tested': True, 'eligible': True, 'tested_at': '2026-12-02T00:00:00+00:00'}))
    monkeypatch.setattr('marketmirror.core.config.ROOT', isolated_runtime)
    (folder / 'TestingSummary.txt').write_text('TestingSummary\n' + json.dumps({'error': 'ValueError: Frozen candidate files do not match recorded checksums', 'tested_at': '2026-12-03T00:00:00+00:00'}))
    page = client.get('/admin/testing').text
    assert 'Last test stopped with a problem' in page and 'Frozen candidate files do not match' in page and 'id="testProblem"' in page


def test_tested_models_show_two_scores(repo, client):
    """Each tested model shows how many forecasts were within the allowed error and how many beat the simple baseline."""
    from marketmirror.admin.pages.models import two_scores
    meta = {'admin_tested': True, 'methods': {
        'home': {'lstm_error': 3.0, 'baseline_error': 4.0, 'error_limit': 5.0, 'method': 'lstm'}, 'rent': {'lstm_error': 6.0, 'baseline_error': 5.0, 'error_limit': 5.0},
        'stock': {'lstm_error': 2.0, 'baseline_error': 1.0, 'error_limit': 3.0}, 'home_lower': {'lstm_error': None}, 'home_upper': {'lstm_error': 4.0, 'baseline_error': 9.0, 'error_limit': 3.0}}}
    html = two_scores(meta)
    assert 'Within the allowed error: <strong>2 of 5</strong>' in html and 'Beat the simple baseline: <strong>2 of 5</strong>' in html
    assert html.index('Forecasts that qualify: <strong>1 of 5</strong>') < html.index('Within the allowed error') and 'About these scores' in html
    assert two_scores({'methods': meta['methods']}) == '', 'untested models show no scores'
    # Home values must also pass the downturn test: the count shows why a forecast that beat the baseline may still not qualify.
    down = dict(meta, downturn_evaluation={'series': {'home': {'lstm': 4.0, 'statistical': 5.0, 'coverage_passed': True}, 'home_lower': {'lstm': 6.0, 'statistical': 5.0, 'coverage_passed': True},
                                                      'home_upper': {'lstm': 5.2, 'statistical': 5.0, 'coverage_passed': True},
                                                      'rent': {'lstm': 1.0, 'statistical': 5.0, 'coverage_passed': True}}}, test_settings={'downturn_allowance': 5})
    assert 'Passed the downturn test: <strong>1 of 3</strong>' in two_scores(down), 'no allowance: 4.0 vs 5.0 passes; 6.0 and 5.2 vs 5.0 fail, even with an old saved allowance'
    assert 'Passed the downturn test: <strong>0 of 3</strong>' in two_scores(meta), 'tested with no earlier downturn: missing evidence is not a pass'
    assert 'also passed the housing downturn test' in html
    sign_in(client)
    model(repo, 'b' * 32, 'candidate', admin_tested=True, eligible=True)
    assert 'Beat the simple baseline: <strong>1 of ' in client.get('/admin/testing').text


@pytest.mark.parametrize('env,expected', [
    ({}, 'https://brainiacly.github.io/MarketMirror/'),
    ({'MM_DEPLOYMENT': 'production', 'MM_LOCAL_FRONTEND_ORIGIN': 'http://127.0.0.1:5173'}, 'https://brainiacly.github.io/MarketMirror/'),
    ({'MM_DEPLOYMENT': 'development', 'MM_LOCAL_FRONTEND_ORIGIN': 'http://127.0.0.1:5173'}, 'http://127.0.0.1:5173/'),
    ({'MM_DEPLOYMENT': 'production', 'MM_PUBLIC_SITE_URL': 'https://example.org/mm'}, 'https://example.org/mm/'),
    ({'MM_DEPLOYMENT': 'production', 'MM_PUBLIC_SITE_URL': 'http://142.44.240.172:8080/'}, 'https://brainiacly.github.io/MarketMirror/'),
])
def test_main_site_links_go_to_github_pages_on_the_server(monkeypatch, env, expected):
    from marketmirror.admin import ui
    for name in ('MM_DEPLOYMENT', 'MM_LOCAL_FRONTEND_ORIGIN', 'MM_PUBLIC_SITE_URL'):
        monkeypatch.delenv(name, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert ui.public_site() == expected


def test_the_session_survives_a_link_from_the_public_site(repo, client):
    # The public site is another site (GitHub Pages): a Strict cookie is not sent on its Admin link, so a signed-in admin saw the sign-in page
    # until a reload. Lax sends it on that top-level link while still keeping it off other sites' form posts; forms also carry a token.
    first = client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD}, follow_redirects=False)
    assert 'samesite=strict' in first.headers['set-cookie'].lower(), 'the half-finished sign-in stays Strict'
    done = client.post('/admin/login/verify', data={'code': fresh_code()}, follow_redirects=False)
    cookie = done.headers['set-cookie'].lower()
    assert cookie.startswith('mm_admin=') and 'samesite=lax' in cookie and 'httponly' in cookie
    assert client.get('/admin', headers={'Referer': 'https://brainiacly.github.io/MarketMirror/'}, follow_redirects=False).status_code == 200


@pytest.mark.parametrize('value,scale,text', [(1209751.0, 1, '1209751'), (216390.25, 1, '216390.25'), (0.012, 100, '1.2'), (0.01234567, 100, '1.234567'),
                                              (0.0, 1, '0'), (-0.5, 1, '-0.5'), (5, 1, '5'), (True, 1, 'True'), (1e-05, 1, '0.00001')])
def test_editable_boxes_keep_every_digit(value, scale, text):
    from marketmirror.admin import ui
    assert ui.exact(value, scale) == text


def test_a_large_calculation_setting_saves_back_unchanged(repo, client):
    token = sign_in(client)
    page = client.get('/admin/settings').text
    form = dict(re.findall(r'<input name="([a-z_]+)" inputmode="decimal" value="([^"]*)"', page))
    form.update(token=token, fha_high_balance='1209751', tax='1.234567%', insurance='2345.67')
    assert client.post('/admin/settings/calculations', data=form, follow_redirects=False).status_code == 303
    page = client.get('/admin/settings').text
    assert 'value="1209751"' in page and 'value="1.234567%"' in page and 'value="2345.67"' in page and 'e+06' not in page


def test_failed_runs_name_what_failed_and_the_page_shows_one_answer(repo, client):
    from datetime import datetime
    from marketmirror.operations import test_record
    started = datetime(2026, 12, 27, 18, 15)
    output = ('[Critical] tests/a.py::test_ok PASSED (0.1s)\nFAILED (0.003s) tests/a.py::test_b - AssertionError\n'
              '[Python] FAILED tests/c.py::test_d\nERROR    marketmirror:api.py:110 Public request failed\nnot ok 4 - chart picker remembers the choice\n')
    named = test_record.record(repo, 'manual', started, False, output)
    assert sorted(test_record.one(repo, named)['failures']) == sorted(['tests/a.py::test_b', 'tests/c.py::test_d', 'chart picker remembers the choice'])
    gate = test_record.record(repo, 'weekly', started, False, 'Python: 600 passed\nIncomplete Python coverage: marketmirror/x.py\n')
    assert test_record.one(repo, gate)['failures'] == ['Run stopped: Incomplete Python coverage: marketmirror/x.py']
    silent = test_record.record(repo, 'startup', started, False, 'nothing useful')
    assert test_record.one(repo, silent)['failures'][0].startswith('Run stopped: no reason was printed')
    ok = test_record.record(repo, 'startup', started, True, 'FAILED tests/flaky.py::t\n')
    sign_in(client)
    page = client.get('/admin/tests').text
    assert f'The last recorded run (#{ok}, critical tests at server start) passed.' in page and 'Last run passed' in page
    test_record.record(repo, 'manual', started, False, 'STARTUP BLOCKED: RuntimeError: tests failed\n')
    page = client.get('/admin/tests').text
    assert 'Last run failed' in page and 'Last run passed' not in page and 'Run stopped: STARTUP BLOCKED: RuntimeError: tests failed' in page


def test_info_buttons_open_a_short_explanation_without_script():
    from marketmirror.admin import ui
    html = ui.info('About this chart', '<p>One.</p><ul><li>Two</li></ul>')
    target = html.split('popovertarget="')[1].split('"')[0]
    assert f'id="{target}" popover' in html and 'aria-label="About this chart"' in html
    assert '• Two' in html and 'popovertargetaction="hide"' in html and '<ul>' not in html
    assert ui.info('About this chart', '<p>Other</p>') != html


def test_row_actions_open_a_full_width_panel_without_dots():
    from marketmirror.admin import ui
    html = ui.dialog('Remove', 'Remove cwoods', '<form></form>', 'danger', intro='cwoods can no longer sign in.')
    target = html.split('popovertarget="')[1].split('"')[0]
    assert f'id="{target}" popover' in html and 'class="btn btn-danger dialog-open"' in html and '>Remove</button>' in html
    assert 'popovertargetaction="hide"' in html and 'cwoods can no longer sign in.' in html and '…' not in html


def test_tests_page_shows_the_last_server_start_and_the_latest_full_suite_apart(repo, client):
    from marketmirror.operations import test_record
    sign_in(client)
    assert 'None recorded yet.' in client.get('/admin/tests').text
    from datetime import datetime
    test_record.record(repo, 'startup', datetime(2026, 12, 28, 4, 43), True, '178 passed')
    test_record.record(repo, 'manual', datetime(2026, 12, 28, 5, 0), False, 'FAILED tests/a.py::test_b - boom\n1 failed')
    page = client.get('/admin/tests').text
    boxes = page[page.index('class="run-boxes"'):page.index('id="tests-run"')]
    assert boxes.index('Last server start') < boxes.index('Critical tests at server start') < boxes.index('Latest full suite') < boxes.index('tests/a.py::test_b')
    assert 'About system tests' in page


def test_saved_models_are_one_line_each_with_aligned_buttons(repo, client):
    sign_in(client)
    model(repo, 'c' * 32, 'retired', admin_tested=True, eligible=True)
    page = client.get('/admin/model-library').text
    assert 'class="row-more"><summary>All scores</summary>' in page and '<div class="model-actions">' in page and 'Forecasts that qualify' in page


def test_backup_window_more_rows_than_shown_empty_tables_and_odd_dumps(client, monkeypatch, tmp_path):
    from marketmirror.operations import backup_tools, backup_view
    folder = tmp_path / 'runtime' / 'backups'
    folder.mkdir(parents=True)
    dump = folder / 'two.sql'
    many = ','.join(f"({i},_binary 'x{i}')" for i in range(150))
    dump.write_text("CREATE TABLE `events` (\n  `id` int NOT NULL,\n  PRIMARY KEY (`id`)\n) ENGINE=InnoDB;\nCREATE TABLE `events` (\n  `id` int NOT NULL,\n  `blob` blob\n) ENGINE=InnoDB;\n"
                    f"INSERT INTO `events` VALUES {many};\nINSERT INTO `events` VALUES (999,'late');\n"
                    "INSERT INTO `orphans` (`a`, `b`) VALUES (1,2);\nCREATE TABLE `empty` (\n  `id` int\n) ENGINE=InnoDB;\n", encoding='utf-8')
    tables = backup_view.read(dump)
    assert [t['name'] for t in tables] == ['events', 'orphans', 'empty'] and tables[0]['count'] == 151 and len(tables[0]['rows']) == 100
    assert tables[0]['rows'][0] == ['0', 'x0'] and tables[1]['columns'] == ['a', 'b']
    assert backup_view.summary(dump)['completed'] is None
    monkeypatch.setattr(backup_tools, 'ROOT', tmp_path)
    sign_in(client)
    assert 'Showing the first 100 of 151 rows' in client.get('/admin/backups/view?backup=two.sql&table=events').text
    assert 'was empty when the backup was made' in client.get('/admin/backups/view?backup=two.sql&table=empty').text
    (folder / 'good.sql').write_text('-- Dump completed on 2026-12-01 00:00:00\n')
    assert 'Latest verified restore point' in client.get('/admin/backups').text
    t = sign_in(client)
    monkeypatch.setattr(client.app.state.admin, 'busy', lambda: True)
    assert client.post('/admin/recovery/delete', data={'token': t, 'backup': 'two.sql'}).status_code == 409
    assert client.post('/admin/recovery/delete-many', data={'token': t, 'pick': 'two.sql'}).status_code == 409
    short = folder / 'short.sql'
    short.write_text('-- MySQL dump 10.13\n')
    assert backup_view.summary(short)['completed'] is None
    from marketmirror.admin.pages.recovery import backup_check
    assert 'Cannot read' in backup_check(folder / 'missing.sql')


def test_alerts_filters_links_and_message_refusals(repo, client):
    from datetime import datetime
    from sqlalchemy import insert
    from marketmirror.database.design import alerts
    from marketmirror.admin.pages.messages import record
    t = sign_in(client)
    now = datetime(2026, 12, 1)
    report = record(repo, 'general', 'Broken chart')
    with repo.engine.begin() as c:
        c.execute(insert(alerts), [dict(created_at=now, category='problem', message='A visitor reported a problem', email_status='off', report_id=report, cleared_at=None),
                                   dict(created_at=now, category='failed', message='Download failed', email_status='off', report_id=None, cleared_at=None),
                                   dict(created_at=now, category='odd_kind', message='Something else', email_status='off', report_id=None, cleared_at=now)])
    open_page = client.get('/admin/alerts').text
    assert f'/admin/messages#report-{report}' in open_page and 'Retry update' in open_page
    assert 'Cleared' in client.get('/admin/alerts?show=cleared').text and 'Odd kind' in client.get('/admin/alerts?show=all&kind=odd_kind').text
    assert 'Recent events' in client.get('/admin/alerts?events=failed').text
    assert client.post('/admin/messages/update', data={'token': t, 'id': str(report), 'status': 'new', 'note': 'x' * 2001}).status_code == 422
    assert client.post('/admin/messages/update', data={'token': t, 'id': '99999', 'status': 'new'}).status_code == 404
    assert client.post('/admin/messages/update', data={'token': t, 'id': str(report), 'status': 'progress'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/messages/delete', data={'token': t, 'id': 'x'}).status_code == 422


def test_dashboard_survives_odd_dates_and_update_needs_a_ticked_box(repo, client, processes, monkeypatch):
    from marketmirror.operations import automation
    from marketmirror.data import prepared_market
    t = sign_in(client)
    monkeypatch.setattr(automation, 'due_at', lambda *a: (_ for _ in ()).throw(TypeError('no schedule')))
    monkeypatch.setattr(prepared_market, 'published', lambda repo: {'version': 'v', 'created_at': 'not a date'})
    assert client.get('/admin').status_code == 200
    assert client.post('/admin/job/update', data={'token': t, 'picked': '1'}).status_code == 422
    from marketmirror.data.maintenance import active_adapters
    key = active_adapters()[0].key
    assert client.post('/admin/job/update', data={'token': t, 'picked': '1', 'm_' + key: '1'}, follow_redirects=False).status_code == 303
    assert f'market={key}' in ' '.join(map(str, processes[-1].args[0]))


def test_train_and_data_page_helpers_with_odd_values(repo, client, monkeypatch):
    from marketmirror.admin.pages import training, data
    from marketmirror.data import prepared_market, maintenance
    assert training._number('fast') is None and training._number('nan') is None and training._number('0.5') == .5
    assert training.ranges_from([{'epoch': 1, 'validation_loss': None}, {'epoch': 2, 'validation_loss': 1.0}], 2) == []
    view = training.model_view({'id': 'a' * 32, 'state': 'candidate', 'metadata_json': {'training_summary': {'history': [
        {'epoch': 1, 'alpha': .001}, {'epoch': 2, 'alpha': .0005}, {'epoch': 3, 'alpha': .0005}]}}})
    assert [e['text'] for e in view['events'] if e['kind'] == 'alpha'] == ['alpha 0.001 → 0.0005']
    assert 'download timed out' in data.result_cell({'status': 'failed', 'message': 'FRED: Error: download timed out; stored data kept'})
    sign_in(client)
    assert client.get('/admin/training/data?model=' + 'f' * 32).status_code == 404
    monkeypatch.setattr(prepared_market, 'published', lambda r: {'verified': {'home': {'2020-01': 1.0}}, 'estimates': {'home': {'2019-12': {'value': 1.0, 'method': 'Carried back'}, '2019-11': {'value': 1.0}}}})
    held = [{'id': 7, 'source': 'home', 'region': 'San Diego, CA', 'month': '2020-02', 'old_value': None, 'new_value': 2.0, 'reason': 'A sudden jump', 'status': 'pending'}]
    monkeypatch.setattr(maintenance, 'pending_revisions', lambda r: held)
    page = client.get('/admin/data/home').text
    assert 'Carried back' in page and 'A sudden jump. Accept loads it as reported.' in page


def test_tests_page_status_and_clearing_logs_in_use_or_missing(client, monkeypatch, tmp_path):
    t = sign_in(client)
    ctx = client.app.state.admin
    monkeypatch.setattr(ctx, 'reports', tmp_path)
    assert 'label' in client.get('/admin/tests/status').json()
    monkeypatch.setattr(ctx, 'busy', lambda: True)
    assert client.post('/admin/tests/logs/clear', data={'token': t, 'log': 'jobs'}).status_code == 409
    monkeypatch.setattr(ctx, 'busy', lambda: False)
    assert client.post('/admin/tests/logs/clear', data={'token': t, 'log': 'jobs'}, follow_redirects=False).status_code == 303
    assert not (tmp_path / 'admin-jobs.log').exists()
    (tmp_path / 'admin-jobs.log').write_text('old output')
    assert client.post('/admin/tests/logs/clear', data={'token': t, 'log': 'jobs'}, follow_redirects=False).status_code == 303
    assert (tmp_path / 'admin-jobs.log').read_text() == ''


def test_sign_in_with_a_bad_code_and_setup_pages_without_a_pending_sign_in(client, monkeypatch):
    import builtins
    from marketmirror.admin.pages import signin
    failed = client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD, 'code': '000000'})
    assert 'Sign-in failed' in failed.text
    assert client.get('/admin/login/setup', follow_redirects=False).headers['location'] == '/admin/login'
    assert 'The setup step timed out' in client.post('/admin/login/setup', data={'new': 'x'}).text
    real = builtins.__import__
    monkeypatch.setattr(builtins, '__import__', lambda name, *a, **k: (_ for _ in ()).throw(ImportError('no segno')) if name == 'segno' else real(name, *a, **k))
    assert signin.qr_svg('otpauth://totp/x') == ''


def test_a_saved_model_shows_its_loss_by_epoch_from_its_file(tmp_path, monkeypatch):
    import marketmirror.core.config as config
    from marketmirror.admin.pages import training
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    folder = tmp_path / 'runtime' / 'models' / 'run-1'
    folder.mkdir(parents=True)
    (folder / 'TrainingEpochs.csv').write_text('epoch,training_loss,validation_loss,gradient_norm_before_clip,alpha\n1,0.9,1.1,2,0.001\n2,0.7,,2,0.0005\nx,1,1,1,1\n')
    m = {'id': 'a' * 32, 'state': 'candidate', 'artifact': 'runtime/models/run-1/weights.pt', 'metadata_json': {'training_summary': {}}}
    view = training.model_view(m)
    assert [e['epoch'] for e in view['epochs']] == [1, 2] and view['epochs'][1]['validation_loss'] is None and view['epochs'][1]['alpha'] == .0005
    assert [e['text'] for e in view['events'] if e['kind'] == 'alpha'] == ['alpha 0.001 → 0.0005']
    assert training.saved_epochs(dict(m, artifact='../outside.pt')) == [] and training.saved_epochs(dict(m, artifact='runtime/models/none/w.pt')) == []


def test_starting_biases_window_says_when_a_model_has_none():
    from marketmirror.admin.pages import start_values
    from marketmirror.forecasting.training_settings import TrainingSettings
    html = start_values.editor(TrainingSettings(hidden=8, bias=False), 5, 'c', exact={'weight': {'head.weight': [[0.1] * 8] * 5}, 'bias': {}})
    assert 'This model has no biases' in html and '40 weights for 8 hidden units' in html and 'biass' not in html


def test_a_running_test_shows_its_scores_and_downturn_result_as_soon_as_each_step_has_them():
    """Testing prints its scores after step 1 and the downturn result after step 3; the Test page shows them before the test finishes."""
    import json
    from marketmirror.admin.pages import training
    scores = {k: {'lstm_error': 5.0, 'baseline_error': 4.0, 'error_limit': 5.0, 'error_allowance': 5.0, 'method': 'statistical'} for k in ('home', 'home_lower', 'home_upper', 'rent')}
    scores['stock'] = {'lstm_error': float('nan'), 'baseline_error': 1.9, 'error_limit': 4.0, 'method': 'none'}
    log = ('=== Model testing started x ===\nTesting 1/5: scoring\nTestScores ' + json.dumps(scores) + '\nTesting 3/5: downturn\n'
           'TestDownturn ' + json.dumps({'first': '2022-07', 'last': '2023-06', 'series': {'home': {'lstm': 6.0, 'statistical': 5.0, 'coverage_passed': True},
                                                                                       'rent': {'lstm': 1.0, 'statistical': 2.0, 'coverage_passed': True}}}) + '\nTestScores not json\n')
    parsed = training.parse_job_log(log)
    assert [a['key'] for a in parsed['live_accuracy']] == ['home_lower', 'home', 'home_upper', 'rent', 'stock'] and parsed['live_accuracy'][4]['lstm'] is None
    assert parsed['live_downturn'] == [{'key': 'home', 'name': training.SERIES['home'], 'lstm': 6.0, 'baseline': 5.0, 'covered': True}]
    assert parsed['live_period'] == ['2022-07', '2023-06'] and not any('TestScores' in m for m in parsed['test_messages']), 'data lines stay out of the messages'
    assert training.parse_job_log('nothing')['live_accuracy'] is None


def test_saved_models_list_deleted_models_kept_on_record(repo, client):
    from marketmirror.database import model_store
    token = sign_in(client)
    model(repo, 'a' * 32, 'approved', admin_tested=True, eligible=True)
    model(repo, 'b' * 32, 'candidate')
    with repo.engine.begin() as c:
        model_store.mark_deleted(c, 'b' * 32)
    page = client.get('/admin/model-library').text
    deleted = page[page.index('Deleted, kept on record (1)'):page.index('files-box')]
    assert 'b' * 8 in deleted and 'Files deleted: record only' in deleted and 'a' * 8 not in deleted
    assert 'data-pick-tools="records"' in deleted and 'Remove from record' in deleted and f'name="pick_{"b" * 32}" value="1" form="del-records"' in deleted
    assert client.post('/admin/models/records/remove', data={'token': token, 'pick_' + 'a' * 32: '1'}).status_code == 422, 'a model that is not deleted keeps its record'
    assert client.post('/admin/models/records/remove', data={'token': token}).status_code == 422
    gone = client.post('/admin/models/records/remove', data={'token': token, 'pick_' + 'b' * 32: '1'}, follow_redirects=False)
    assert gone.status_code == 303 and [m['id'] for m in repo.models()] == ['a' * 32]
    assert 'Deleted, kept on record' not in client.get('/admin/model-library').text


def test_query_values_never_come_back_as_markup(client, repo):
    sign_in(client)
    attack = '"><script>alert(91)</script>'
    for path in ('/admin/tests?log=', '/admin/tests?runs_shown=', '/admin/models?clone=', '/admin/testing?test=', '/admin/models?job=', '/admin/models?loaded='):
        assert '<script>alert(91)' not in client.get(path + attack).text, path


def test_buttons_are_a_standard_size_and_never_stretch():
    from pathlib import Path
    css = Path('admin_ui/assets/css/admin/components.css').read_text(encoding='utf-8')
    tail = css[css.index('/* Standard buttons'):]
    assert '{ width: auto; flex: 0 0 auto; }' in tail and '.btn { min-width: 7.5rem; height: 40px;' in tail
    assert 'td .btn { min-width: 6rem; height: 36px;' in tail, 'buttons in a row of a table are one even size'
