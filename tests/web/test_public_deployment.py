# /tests/web/test_public_deployment.py
import re
from fastapi.testclient import TestClient
from marketmirror.web.api import create_app
from page_fixture import exported,page_repo,ROOT
import pytest

def test_export_excludes_admin_backend_and_secrets(exported):
    for path in exported.rglob('*'):
        if path.is_file():
            assert path.suffix in {'.html','.mjs','.js','.css','.png','.svg','.webp',''} and ('admin' not in path.name or path.name in ('admin-link.mjs','admin.html')) and not path.name.startswith('.env'),path
    # admin.html is only the empty frame that shows the admin pages from the server (report section 3.3.4.1); no admin page is published.
    shell = exported/'admin.html'
    if shell.exists():
        text = shell.read_text(encoding='utf-8')
        assert 'data-admin-shell' in text and '<form' not in text and 'password' not in text.lower()
    assert not (exported/'admin.mjs').exists() and not (exported/'templates').exists() and not (exported/'tests').exists()
    assert 'API_ORIGIN = "https://api.example.test"' in (exported/'js'/'core'/'Config.mjs').read_text(encoding="utf-8")
    assert all('href="/admin' not in p.read_text(encoding="utf-8") for p in exported.glob('*.html'))
    assert not (ROOT/'frontend').exists()
    assert not (ROOT/'scripts'/'export_frontend.py').exists()

def test_pages_cors_exact_origin(page_repo,monkeypatch):
    monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN','https://brainiacly.github.io')
    with TestClient(create_app(page_repo)) as c:
        headers={'Origin':'https://brainiacly.github.io','Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type'}
        r=c.options('/api/compare',headers=headers);assert r.status_code==200 and r.headers['access-control-allow-origin']=='https://brainiacly.github.io';assert 'access-control-allow-credentials' not in r.headers
        r=c.options('/api/compare',headers=headers|{'Origin':'https://untrusted.example'});assert r.status_code==400 and 'access-control-allow-origin' not in r.headers
        assert c.get('/api/health',headers={'Origin':'https://brainiacly.github.io'}).headers['access-control-allow-origin']=='https://brainiacly.github.io'
    monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN','https://brainiacly.github.io/MarketMirror/')
    with pytest.raises(ValueError):create_app(page_repo)

@pytest.mark.parametrize('deployment,expected',[('development',200),('production',400)])
def test_local_preview_cors_not_enabled_in_production(page_repo,monkeypatch,deployment,expected):
    monkeypatch.setenv('MM_DEPLOYMENT',deployment)
    monkeypatch.setenv('MM_PUBLIC_FRONTEND_ORIGIN','https://brainiacly.github.io')
    monkeypatch.setenv('MM_LOCAL_FRONTEND_ORIGIN','http://127.0.0.1:5173')
    with TestClient(create_app(page_repo)) as c:
        h={'Origin':'http://127.0.0.1:5173','Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type'}
        response=c.options('/api/compare',headers=h)
        assert response.status_code==expected
        assert ('access-control-allow-origin' in response.headers)==(deployment=='development')
        assert 'access-control-allow-credentials' not in response.headers
        assert c.options('/api/compare',headers=h|{'Origin':'http://127.0.0.1:9999'}).status_code==400
        assert c.options('/api/compare',headers=h|{'Origin':'https://brainiacly.github.io'}).status_code==200

def test_reject_invalid_local_preview_origin(page_repo,monkeypatch):
    monkeypatch.setenv('MM_LOCAL_FRONTEND_ORIGIN','http://0.0.0.0:5173')
    with pytest.raises(ValueError,match='MM_LOCAL_FRONTEND_ORIGIN'):create_app(page_repo)


def test_backend_does_not_serve_public_pages(page_repo):
    with TestClient(create_app(page_repo)) as client:
        for route in ('/', '/learn', '/model', '/status', '/help', '/problem', '/calculations', '/data/view', '/static/app.mjs', '/static/index.html', '/static/templates/admin-shell.html'):
            assert client.get(route).status_code == 404, route
        assert client.get('/admin/login').status_code == 200
        assert client.get('/static/admin.mjs').status_code == 200
        assert client.get('/static/hero.png').headers['content-type'].startswith('image/png')
        assert client.get('/static/css/admin.css').status_code == 200 and client.get('/static/css/admin/layout.css').status_code == 200
        assert client.get('/api/health').status_code == 200

# Exercise the public checkout and the comparison API across two real HTTP origins.
from page_fixture import browser_sites

def test_connected_frontend_and_backend_http(browser_sites):
    import json
    from urllib.request import Request, build_opener, ProxyHandler
    site, api, _ = browser_sites
    origin = site.removesuffix('/pages/')
    opener = build_opener(ProxyHandler({}))
    with opener.open(site + 'index.html', timeout=10) as response:
        assert response.status == 200 and b'id="startComparison"' in response.read()
    with opener.open(site + 'js/core/Config.mjs', timeout=10) as response:
        assert api in response.read().decode()
    request = Request(api + '/api/compare', method='OPTIONS', headers={
        'Origin': origin, 'Access-Control-Request-Method': 'POST',
        'Access-Control-Request-Headers': 'content-type'})
    with opener.open(request, timeout=10) as response:
        assert response.headers['Access-Control-Allow-Origin'] == origin
    scenario = dict(city='San Diego, CA', year=2020, years=2, cash=80000)
    request = Request(api + '/api/compare', data=json.dumps(scenario).encode(),
                      headers={'Origin': origin, 'Content-Type': 'application/json'})
    with opener.open(request, timeout=10) as response:
        assert response.headers['Access-Control-Allow-Origin'] == origin
        assert len(json.load(response)['monthly']) == 24




def test_public_status_lights_and_charts():
    """Status: server and database lights, data freshness by source and chart series for the public page."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from fastapi.testclient import TestClient
    from marketmirror.database.repository import Repository
    from marketmirror.web.api import create_app
    repo = Repository(create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False}))
    repo.initialize()
    with TestClient(create_app(repo)) as client:
        data = client.get('/api/public/status').json()
    assert data['server']['online'] is True and data['database']['online'] is True and data['database']['latency_ms'] >= 0
    assert data['server']['uptime_seconds'] is not None
    assert [c['key'] for c in data['charts']] == ['home', 'rent', 'rate30', 'stock']
    assert {'behind', 'months', 'estimated'} <= set(data['sources'][0])


def test_status_publishes_how_the_model_was_made_but_not_its_weights():
    from marketmirror.web.public_api import model_details
    row = {'id': 'a' * 32, 'metadata_json': {'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'], 'hidden': 32, 'layers': 1, 'lookback': 24,
           'training_summary': {'weights': 5536, 'biases': 261, 'epochs_completed': 1000, 'best_epoch': 875, 'settings': {'learning_rate': .0001, 'optimizer': 'adam'},
                                'ranges': [{'first': 1, 'last': 20, 'average': 2.7, 'alpha': .0001}, {'first': 21, 'last': 40, 'average': 1.2, 'alpha': .00015}]},
           'methods': {'home': {'method': 'lstm', 'lstm_error': 4.4, 'baseline_error': 4.8, 'error_limit': 5, 'error_allowance': 5.5, 'horizon_months': 12}},
           'training_data_path': 'runtime/models/x/training-data.json', 'artifact_sha256': 'secret-ish'}}
    d = model_details(row)
    assert d['architecture']['input_count'] == 5 and d['architecture']['hidden'] == 32 and d['architecture']['weights'] == 5536
    assert d['training']['alpha_start'] == .0001 and d['training']['alpha_end'] == .00015 and d['training']['chosen_epoch'] == 875
    assert d['testing']['series'][0]['method'] == 'lstm' and d['data']['estimates_used_for_training'] is False
    text = str(d)
    assert 'runtime/models' not in text and 'secret-ish' not in text and 'state_dict' not in text


def test_the_public_api_runs_alone_without_admin_pages():
    """NFR-PA-06: the visitor processes serve every public route but no Admin page, and nginx sends public requests to them."""
    from marketmirror.web.api import public_app, app
    public = {r.path for r in public_app.routes}
    assert '/api/compare' in public and '/api/public/view' in public and not any(p.startswith('/admin') for p in public)
    assert any(r.path.startswith('/admin') for r in app.routes)
    from pathlib import Path
    conf = (Path(__file__).resolve().parents[2] / 'docs' / 'nginx-marketmirror-api.conf').read_text()
    # Only the public API block points at the visitor processes; admin pages and their files stay on the main app (port 8000).
    chunks = [c.split('{', 1) for c in conf.split('location ')[1:]]
    by_port = {loc.strip(): ('8002' if '127.0.0.1:8002' in body else '8000' if '127.0.0.1:8000' in body else None) for loc, body in chunks}
    assert by_port[next(k for k in by_port if k.startswith('~ ^/api/'))] == '8002'
    assert by_port['~ ^/admin(?:/|$)'] == '8000' and by_port['/static/'] == '8000'
    assert conf.count('127.0.0.1:8002') == 1


def test_start_runs_the_visitor_processes_on_port_8002(monkeypatch):
    import start
    made = []
    monkeypatch.setattr(start.subprocess, 'Popen', lambda args, cwd=None: made.append(args) or 'process')
    monkeypatch.setenv('MM_PUBLIC_WORKERS', '4')
    assert start.public_process() == 'process'
    assert 'marketmirror.web.api:public_app' in made[0] and made[0][made[0].index('--workers') + 1] == '4' and '8002' in made[0]
    monkeypatch.setenv('MM_PUBLIC_WORKERS', '0')
    assert start.public_process() is None
    monkeypatch.setenv('MM_PUBLIC_WORKERS', '99')
    assert start.public_worker_count() == 8


def test_warming_builds_each_price_level_once(monkeypatch):
    from marketmirror.finance import comparison
    seen = []
    monkeypatch.setattr(comparison, 'context', lambda repo, city, term, tier: seen.append((city, term, tier)))
    comparison.warm(object())
    assert len(seen) == len(comparison.CITIES) * 6
    monkeypatch.setattr(comparison, 'context', lambda *a: (_ for _ in ()).throw(RuntimeError('no data')))
    comparison.warm(object())


def test_the_admin_error_page_uses_a_stylesheet_that_exists(page_repo):
    # A refused admin action shows a plain page; its stylesheet must be a real file, not a 404 that browsers refuse as the wrong type.
    with TestClient(create_app(page_repo)) as c:
        page = c.get('/admin/no-such-page').text
        href = re.search(r'<link rel="stylesheet" href="([^"]+)"', page).group(1)
        css = c.get(href)
        assert css.status_code == 200 and css.headers['content-type'].startswith('text/css')
