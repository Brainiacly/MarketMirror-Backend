# /tests/web/test_api_edges.py
"""Public API edges: the visitor-only app, the live preview's read-only guard, the rate limit, a request that fails inside the server,
and every refusal path of the comparison routes."""
import sys
from pathlib import Path
import pytest
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api_fixture import FixtureRepo, TestClient, create_app  # noqa: E402
from marketmirror.web import api  # noqa: E402
from marketmirror.finance import comparison as service  # noqa: E402

SCENARIO = dict(city='San Diego, CA', year=2020, cash=80000, years=2)
FORM = {'city': 'San Diego, CA', 'year': '2020', 'cash': '80000', 'years': '2', 'loan': 'conventional', 'term': '30', 'price_tier': 'middle'}


def test_the_visitor_only_app_opens_its_own_database_and_warms_comparisons(tmp_path, monkeypatch):
    from marketmirror.database.repository import Repository
    url = f'sqlite:///{tmp_path / "v.db"}'
    Repository(create_engine(url)).initialize()
    monkeypatch.setattr(api, 'database_url', lambda test=False: url)
    warmed = []
    monkeypatch.setattr(service, 'warm', lambda repo: warmed.append(repo))
    with TestClient(create_app(None, admin=False)) as client:
        assert client.get('/api/health').json() == {'status': 'ok'}
    assert warmed


def test_the_live_preview_is_read_only(tmp_path, monkeypatch):
    from marketmirror.database.repository import Repository
    url = f'sqlite:///{tmp_path / "p.db"}'
    Repository(create_engine(url)).initialize()
    monkeypatch.setattr(api, 'database_url', lambda test=False: url)
    monkeypatch.setattr(api, 'live_preview', lambda: True)
    with TestClient(create_app(None)) as client:
        refused = client.get('/admin/login')
        assert refused.status_code == 403 and 'read-only' in refused.json()['detail']
        assert client.post('/api/feedback', json={'answer': 'yes'}).status_code == 403


def test_too_many_requests_and_a_request_that_fails_inside_the_server(monkeypatch):
    from marketmirror.web import rate_limit
    from marketmirror.admin import context
    monkeypatch.setattr(rate_limit.RateLimiter, 'allow', lambda self, key: False)
    with TestClient(create_app(FixtureRepo())) as client:
        busy = client.post('/api/compare', json=SCENARIO)
        assert busy.status_code == 429 and busy.headers['retry-after'] == '60'
    monkeypatch.undo()
    monkeypatch.setattr(service, 'availability', lambda *a: (_ for _ in ()).throw(RuntimeError('broken')))
    monkeypatch.setattr(context.Context, 'page', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('page broke')))
    with TestClient(create_app(FixtureRepo())) as client:
        failed = client.get('/api/data')
        assert failed.status_code == 500 and 'could not finish' in failed.json()['detail']
        with pytest.raises(RuntimeError, match='page broke'):
            client.get('/admin/login')


def test_public_view_survives_broken_page_items_and_colors(monkeypatch):
    from marketmirror.web import page_items, chart_colors
    monkeypatch.setattr(page_items, 'public', lambda repo: (_ for _ in ()).throw(RuntimeError('x')))
    monkeypatch.setattr(chart_colors, 'public', lambda repo: (_ for _ in ()).throw(RuntimeError('x')))
    from sqlalchemy.pool import StaticPool
    from marketmirror.database.repository import Repository
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    repo.initialize()
    with TestClient(create_app(repo)) as client:
        view = client.get('/api/public/view').json()
    assert view['items'] == {} and view['chart_colors'] == {}


def test_refusals_from_cash_check_report_compare_and_the_basic_form(monkeypatch):
    with TestClient(create_app(FixtureRepo())) as client:
        monkeypatch.setattr(service, 'cash_check_scenario', lambda repo, s: (_ for _ in ()).throw(ValueError('No cash data')))
        assert client.post('/api/cash-check', json=SCENARIO).json()['detail'] == 'No cash data'
        assert 'No cash data' in client.post('/api/basic/compare', data=FORM).text
        monkeypatch.setattr(service, 'cash_check_scenario', lambda repo, s: {'blocked': 'Not enough cash to buy'})
        blocked = client.post('/api/basic/compare', data=FORM)
        assert blocked.status_code == 422 and 'Not enough cash to buy' in blocked.text
        monkeypatch.setattr(service, 'compare', lambda repo, s: (_ for _ in ()).throw(ValueError('Too long')))
        assert client.post('/api/report.pdf', json=SCENARIO).status_code == 422
        limited = {'coverage_limited': True, 'data_start': '2000-01', 'data_end': '2030-12', 'needed_from': '2020-01', 'needed_through': '2070-01', 'longest_months': 12}
        monkeypatch.setattr(service, 'coverage_limit', lambda repo, s: limited)
        assert client.post('/api/compare', json=SCENARIO).json() == limited
        short = client.post('/api/basic/compare', data=FORM)
        assert short.status_code == 422 and 'not enough data for that period' in short.text


def test_status_with_the_database_down_months_behind_and_the_code_version(tmp_path, monkeypatch):
    from marketmirror.web import public_api
    import marketmirror.core.config as config

    class Down:
        class engine:
            @staticmethod
            def connect():
                raise RuntimeError('database restarting')
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    assert public_api._commit() is None, 'no git folder'
    (tmp_path / '.git' / 'refs' / 'heads').mkdir(parents=True)
    (tmp_path / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
    assert public_api._commit() is None, 'branch with no commit yet'
    (tmp_path / '.git' / 'refs' / 'heads' / 'main').write_text('abcdef1234567\n')
    assert public_api._commit() == 'abcdef1'
    (tmp_path / '.git' / 'HEAD').write_text('1234567890abc\n')
    down = public_api.status(Down())
    assert down['database'] == {'online': False} and down['server']['version'] == '1234567'
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    assert public_api._months_behind(f'{now.year - 1}-{now.month:02d}') == 12 and public_api._months_behind('') is None
    # A source with no latest month recorded takes it from the published data.
    monkeypatch.setattr(public_api, 'overview', lambda repo: {'sources': [{'key': 'home', 'latest': None}, {'key': 'rent', 'latest': '2020-01'}], 'updated': None, 'maintenance': None, 'model': None, 'charts': {}})
    monkeypatch.setattr(public_api, 'published', lambda repo: {'verified': {'home': {'2020-01': 1.0, '2020-02': 2.0}}})
    from sqlalchemy import create_engine
    from marketmirror.database.repository import Repository
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    sources = public_api.status(repo)['sources']
    assert sources[0]['latest'] == '2020-02' and sources[1]['latest'] == '2020-01'
    repo.engine.dispose()


def test_public_model_card_gets_each_forecasts_limit_and_horizon():
    from dataclasses import asdict
    from marketmirror.forecasting.test_settings import DEFAULTS
    from marketmirror.web.public_api import public_rules
    rules = public_rules(asdict(DEFAULTS))
    assert (rules['limit_home'], rules['limit_rent'], rules['limit_stock']) == (5.0, 6.0, 4.0), 'Table 10 limits'
    assert rules['horizon_home'] == rules['horizon_rent'] == rules['horizon_stock'] == 12
    assert public_rules({'limit_home_12': 9, 'unknown': 1})['limit_home'] == 5.0, 'never looser than the report'
    assert public_rules({})['limit_rent'] == 6.0
