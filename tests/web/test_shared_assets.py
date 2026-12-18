# /tests/web/test_shared_assets.py
from html_fixture import ROOT, Document, re

def test_source_path_headers():
    paths=[ROOT/'start.py']
    for directory in ('marketmirror','scripts','admin_ui','tests'):
        paths.extend(p for p in (ROOT/directory).rglob('*') if p.suffix in ('.py','.js','.mjs','.cjs','.sql','.html','.css'))
    for path in paths:
        assert '/'+path.relative_to(ROOT).as_posix() in path.read_text(encoding='utf-8').splitlines()[0], str(path)


def test_css_has_responsive_focus_and_print_contracts():
    css='\n'.join(p.read_text(encoding='utf-8') for p in sorted((ROOT/'admin_ui'/'assets'/'css').rglob('*.css')))
    assert re.search(r'@media\s*\(min-width:\s*600px\)',css) and re.search(r'@media\s*\(min-width:\s*900px\)',css)
    assert ':focus-visible' in css and 'outline:' in css
    assert css.count('{')==css.count('}')




def test_private_brand_fallback():
    from api_fixture import FixtureRepo, TestClient, create_app
    with TestClient(create_app(FixtureRepo())) as client:
        # The administrator header uses the original Market Mirror logo.
        response = client.get('/static/hero.png')
        assert response.status_code == 200 and response.headers['content-type'] == 'image/png'
        assert response.content.startswith(b'\x89PNG')


