# /tests/admin/test_route_protection.py
# Every admin route: refused without sign-in, every form send refused without its token, and no signed-in page fails with a server error.
import re
import pytest
from test_admin_pages import repo, processes, client, sign_in  # noqa: F401  (shared fixtures)

OPEN = {'/admin/login', '/admin/login/verify', '/admin/login/recovery', '/admin/setup', '/admin/setup/verify', '/admin/logout', '/admin/password/reset'}
FILL = {'version': 'f' * 32, 'ident': 'f' * 32, 'key': 'none', 'name': 'none', 'item': 'none', 'kind': 'none', 'path': 'none', 'id': '1', 'job': 'none'}


def admin_routes(app):
    for r in app.routes:
        path, methods = getattr(r, 'path', ''), getattr(r, 'methods', None) or set()
        if path.startswith('/admin') and path not in OPEN and not path.startswith('/admin/login'):
            url = re.sub(r'\{(\w+)(?::[^}]*)?\}', lambda m: FILL.get(m.group(1), 'none'), path)
            for method in sorted(methods - {'HEAD'}):
                yield method, path, url


def test_every_admin_route_refuses_without_sign_in(client):
    routes = list(admin_routes(client.app))
    assert len(routes) > 100
    leaks = []
    for method, path, url in routes:
        res = client.request(method, url, follow_redirects=False)
        where = res.headers.get('location', '')
        # Old addresses forward to their new pages (which ask for sign-in themselves); sign-out goes to the public site; a malformed number is refused first.
        ok = (res.status_code in (401, 403, 404, 405, 422) or (res.status_code in (302, 303, 307) and where.startswith('/admin/login'))
              or (res.status_code == 308 and where.startswith('/admin/') and not where.startswith('/admin/login'))
              or (path == '/admin/signout' and res.status_code == 303 and '?admin=0' in where))
        if res.status_code == 200:
            ok = False
        if not ok:
            leaks.append(f'{method} {path} -> {res.status_code}')
    assert not leaks, leaks


def test_every_form_send_needs_its_token(client):
    sign_in(client)
    missing = []
    for method, path, url in admin_routes(client.app):
        if method != 'POST':
            continue
        res = client.post(url, data={'anything': '1'}, follow_redirects=False)
        if res.status_code not in (400, 403, 404, 405, 413, 422):
            missing.append(f'POST {path} -> {res.status_code}')
    assert not missing, missing


def test_no_signed_in_page_fails_with_a_server_error(client):
    sign_in(client)
    broken = []
    for method, path, url in admin_routes(client.app):
        if method != 'GET':
            continue
        try:
            res = client.get(url, follow_redirects=False)
        except Exception as exc:  # a crash inside the app reaches the test client
            broken.append(f'GET {path} raised {type(exc).__name__}: {exc}')
            continue
        if res.status_code >= 500:
            broken.append(f'GET {path} -> {res.status_code}')
    assert not broken, broken


def test_pages_send_safe_headers(client):
    sign_in(client)
    for url in ('/admin', '/admin/models', '/admin/testing', '/admin/accounts', '/admin/login'):
        res = client.get(url)
        assert res.headers.get('x-content-type-options') == 'nosniff', url
        assert res.headers.get('x-frame-options') == 'DENY', url
        assert 'no-store' in res.headers.get('cache-control', ''), url
