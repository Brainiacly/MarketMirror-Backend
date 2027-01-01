# /tests/admin/test_every_page_with_junk_queries.py
# Every signed-in admin page opened with every address value the pages read set to markup, path tricks and huge text:
# never a server error, and the markup never comes back as markup.
from test_admin_pages import repo, processes, client, sign_in  # noqa: F401  (shared fixtures)
from test_route_protection import admin_routes

NAMES = ('model', 'test', 'loaded', 'job', 'clone', 'table', 'show', 'runs_shown', 'recovery', 'part', 'log', 'kind', 'events', 'backup', 'p', 'page', 'q', 'tab')
JUNK = ('"><script>mm1</script>', "'-alert(1)-'", '../../../etc/passwd', '%00', 'x' * 400, '-1', '1e999', 'NaN')


def test_no_admin_page_breaks_or_echoes_markup_from_its_address(client):
    sign_in(client)
    problems = []
    for method, path, url in admin_routes(client.app):
        if method != 'GET' or path in ('/admin/signout', '/admin/logout'):
            continue
        for junk in JUNK:
            try:
                res = client.get(url, params={n: junk for n in NAMES}, follow_redirects=False)
            except Exception as exc:
                problems.append(f'{path} {junk[:12]!r} raised {type(exc).__name__}: {exc}')
                continue
            if res.status_code >= 500:
                problems.append(f'{path} {junk[:12]!r} -> {res.status_code}')
            elif '<script>mm1</script>' in res.text:
                problems.append(f'{path} echoes {junk[:12]!r}')
    assert not problems, problems[:30]
