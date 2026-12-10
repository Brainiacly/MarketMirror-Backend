# /tests/test_shared_assets.py
from html_fixture import ROOT, Document, re

def test_source_path_headers():
    paths=[ROOT/'start.py']
    for directory in ('marketmirror','scripts','admin_ui','tests'):
        paths.extend(p for p in (ROOT/directory).rglob('*') if p.suffix in ('.py','.js','.mjs','.cjs','.sql','.html','.css'))
    for path in paths:
        assert '/'+path.relative_to(ROOT).as_posix() in path.read_text(encoding='utf-8').splitlines()[0], str(path)


def test_css_has_responsive_focus_and_print_contracts():
    css='\n'.join(p.read_text(encoding='utf-8') for p in (ROOT/'admin_ui'/'assets'/'css').glob('*.css'))
    assert re.search(r'@media\s*\(max-width:\s*760px\)',css)
    assert re.search(r'@media\s+print',css)
    assert ':focus-visible' in css and 'outline:' in css
    assert 'clip-path:polygon' in css
    assert css.count('{')==css.count('}')




def test_private_brand_fallback():
    from api_fixture import FixtureRepo, TestClient, create_app
    with TestClient(create_app(FixtureRepo())) as client:
        for name in ('hero.png', 'brand.png'):
            response = client.get('/static/' + name)
            assert response.status_code == 200
            assert response.headers['content-type'].startswith('image/')
