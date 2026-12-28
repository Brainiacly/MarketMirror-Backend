# /tests/web/test_admin_shell.py
"""The admin as the report describes it: the Pages admin page reaches the admin pages; other sites and the server's own address do not."""
import json

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.testclient import TestClient

from marketmirror.web import admin_shell
from marketmirror.web.admin_shell import AdminShell

PAGES = 'https://brainiacly.github.io'
SHELL = {'Origin': PAGES, 'X-MM-Shell': '1'}


def small_app():
    app = FastAPI()

    @app.get('/admin/echo')
    def echo(request: Request):
        return {'cookie': request.headers.get('cookie'), 'referer': request.headers.get('referer'), 'shell': request.headers.get('x-mm-cookie')}

    @app.post('/admin/login')
    def login():
        response = RedirectResponse('/admin/models?saved=1', 303)
        response.set_cookie('mm_admin', 'tok', httponly=True)
        response.set_cookie('mm_admin_pending', 'p', path='/admin/login')
        return response

    @app.get('/admin')
    def home():
        return HTMLResponse('<p>Admin</p>')

    @app.get('/static/admin.mjs')
    def script():
        return PlainTextResponse('export {}', media_type='text/javascript')

    @app.get('/api/data')
    def data():
        return {'ok': True}

    app.add_middleware(AdminShell)
    return app


def test_pages_origin_must_be_a_plain_https_origin(monkeypatch):
    for value, expected in ((PAGES, PAGES), ('http://brainiacly.github.io', ''), ('https://brainiacly.github.io/MarketMirror', ''), ('', ''), ('https://', '')):
        monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN', value)
        assert admin_shell.pages_origin() == expected
    monkeypatch.setenv('MM_ADMIN_SHELL_ONLY', 'TRUE')
    assert admin_shell.shell_only()
    monkeypatch.setenv('MM_ADMIN_SHELL_ONLY', 'false')
    assert not admin_shell.shell_only()
    monkeypatch.delenv('MM_ADMIN_SHELL_ONLY')
    assert not admin_shell.shell_only()
    assert admin_shell.cookie_lines([(b'content-type', b'x')]) == ''
    assert admin_shell.merged([(b'a', b'1')], [(b'a', b'2'), (b'b', b'3')]) == [(b'a', b'1'), (b'b', b'3')]


def test_the_pages_admin_page_carries_the_tab_sign_in_as_headers(monkeypatch):
    monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN', PAGES)
    client = TestClient(small_app(), base_url='https://142.44.240.172')
    preflight = client.options('/admin/echo', headers={'Origin': PAGES, 'Access-Control-Request-Method': 'POST'})
    assert preflight.status_code == 204 and preflight.headers['access-control-allow-origin'] == PAGES
    assert 'X-MM-Cookie' in preflight.headers['access-control-allow-headers']
    seen = client.get('/admin/echo', headers={**SHELL, 'X-MM-Cookie': 'mm_admin=tok', 'X-MM-Page': '/admin/models', 'Cookie': 'mm_admin=browser', 'Referer': 'https://evil.test/'})
    assert seen.json() == {'cookie': 'mm_admin=tok', 'referer': 'https://142.44.240.172/admin/models', 'shell': None}, 'only the tab sign-in counts, never a browser cookie'
    assert seen.headers['access-control-allow-origin'] == PAGES and 'X-MM-Location' in seen.headers['access-control-expose-headers']
    bare = client.get('/admin/echo', headers={**SHELL, 'X-MM-Page': 'https://evil.test/admin', 'Cookie': 'mm_admin=browser'})
    assert bare.json() == {'cookie': None, 'referer': None, 'shell': None}
    signed = client.post('/admin/login', headers=SHELL, follow_redirects=False)
    assert signed.status_code == 200 and signed.headers['x-mm-location'] == '/admin/models?saved=1'
    assert 'location' not in signed.headers and 'set-cookie' not in signed.headers
    assert [c.split(';')[0] for c in json.loads(signed.headers['x-mm-set-cookie'])] == ['mm_admin=tok', 'mm_admin_pending=p']
    assert 'x-mm-set-cookie' not in client.get('/admin', headers=SHELL).headers


def test_other_sites_and_the_server_address_follow_the_settings(monkeypatch):
    monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN', PAGES)
    client = TestClient(small_app(), base_url='https://142.44.240.172')
    other = client.get('/admin/echo', headers={'Origin': 'https://evil.test', 'X-MM-Shell': '1', 'X-MM-Cookie': 'mm_admin=tok'})
    assert 'access-control-allow-origin' not in other.headers and other.json()['cookie'] is None
    assert client.options('/admin/echo', headers={'Origin': 'https://evil.test'}).status_code == 405
    assert client.get('/static/admin.mjs', headers={'Origin': PAGES}).headers['access-control-allow-origin'] == PAGES
    plain = client.get('/static/admin.mjs').headers
    assert plain['access-control-allow-origin'] == PAGES and 'Origin' in plain['vary'], 'a saved copy works for the Pages admin page too'
    assert client.get('/api/data').json() == {'ok': True}
    assert client.get('/admin').text == '<p>Admin</p>', 'open at the server address until MM_ADMIN_SHELL_ONLY is set'
    monkeypatch.setenv('MM_ADMIN_SHELL_ONLY', 'true')
    closed = client.get('/admin')
    assert closed.status_code == 404 and 'Market Mirror website' in closed.text
    assert client.get('/admin/echo', headers={'X-MM-Shell': '1'}).status_code == 404, 'the header alone is not enough without the Pages address'
    assert client.get('/admin', headers=SHELL).text == '<p>Admin</p>'
    assert client.get('/static/admin.mjs').status_code == 200, 'styles and scripts stay available to the Pages admin page'
    monkeypatch.delenv('MM_PUBLIC_FRONTEND_ORIGIN')
    assert client.get('/admin', headers=SHELL).status_code == 404, 'with no Pages address set, nothing is answered across sites'
    assert 'access-control-allow-origin' not in client.get('/static/admin.mjs', headers={'Origin': PAGES}).headers


def test_the_real_app_answers_the_pages_admin_page(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from sqlalchemy import create_engine
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from api_fixture import create_app
    from marketmirror.database.repository import Repository
    from marketmirror.web import api
    url = f'sqlite:///{tmp_path / "a.db"}'
    Repository(create_engine(url)).initialize()
    monkeypatch.setattr(api, 'database_url', lambda test=False: url)
    monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN', PAGES)
    monkeypatch.setenv('MM_ADMIN_PASSWORD', 'Shell-Test-Password-1')
    with TestClient(create_app(None), base_url='https://142.44.240.172') as client:
        page = client.get('/admin/login', headers=SHELL)
        assert page.status_code == 200 and page.headers['access-control-allow-origin'] == PAGES
        assert page.headers['vary'].count('Origin') <= 1
        assert client.get('/admin', headers=SHELL).headers['x-mm-location'] == '/admin/login'
        assert client.get('/api/health', headers={'Origin': PAGES}).headers['access-control-allow-origin'] == PAGES


def test_the_not_completed_page_without_admin_pages_or_a_readable_sign_in(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from sqlalchemy import create_engine
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from api_fixture import create_app
    from marketmirror.database.repository import Repository
    from marketmirror.web import api
    url = f'sqlite:///{tmp_path / "e.db"}'
    Repository(create_engine(url)).initialize()
    monkeypatch.setattr(api, 'database_url', lambda test=False: url)
    monkeypatch.setenv('MM_ADMIN_PASSWORD', 'Shell-Test-Password-1')
    with TestClient(create_app(None, admin=False)) as client:
        plain = client.get('/admin/anything')
        assert plain.status_code == 404 and '<h1>Not completed</h1>' in plain.text and 'href="/admin"' in plain.text, 'the visitor-only app has no admin frame'
    with TestClient(create_app(None)) as client:
        def broken(request):
            raise RuntimeError('database busy')
        monkeypatch.setattr(client.app.state.admin, 'session', broken)
        framed = client.get('/admin/no-such-page')
        assert framed.status_code == 404 and 'Not completed' in framed.text and 'class="site-footer admin-footer"' in framed.text
        assert 'id="sidebarToggle"' not in framed.text, 'no sign-in could be read, so no menu'
