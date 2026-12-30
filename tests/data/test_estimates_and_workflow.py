# /tests/data/test_estimates_and_workflow.py
# Table 15 estimation methods (FR-MISS-01), FR-FC-05 inflation, the data/model workflow and the CLI.
from pathlib import Path
from unittest.mock import Mock
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.data import estimates
from marketmirror.data import gap_policy
from marketmirror.operations import pipeline
from marketmirror.operations import pipeline_cli
from marketmirror.data import prepared_market
from marketmirror.web.api import create_app
from marketmirror.database.repository import Repository, now


def make_repo():
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    return r


def test_linear_interpolation_respects_gap_limit():
    data = {'2020-01': 100., '2020-03': 120., '2020-07': 200.}
    found = estimates.linear(data, 'rent', 1)
    assert found == {'2020-02': {'value': 110., 'source': 'rent', 'method': 'Linear interpolation', 'left': '2020-01', 'right': '2020-03'}}
    assert set(estimates.linear(data, 'rent', 3)) == {'2020-02', '2020-04', '2020-05', '2020-06'}
    assert estimates.linear(data, 'rent', 0) == {}


def test_index_to_dollars_and_rent_backfill():
    homes = estimates.index_to_dollars({'2000-01': 200000., '2000-02': 210000.}, {'1999-12': 90., '2000-01': 100.})
    assert homes['1999-12']['value'] == 180000 and homes['1999-12']['method'] == 'FHFA index scaled to Zillow home value'
    assert estimates.index_to_dollars({'2000-01': 200000.}, {'1999-12': 90.}) == {}
    rents = estimates.rent_backfill({'1999-12': 180000., '2000-01': 200000., '2000-02': 210000.}, {'2000-02': 2100.})
    assert rents['1999-12']['value'] == pytest.approx(1800) and '2000-02' not in rents
    assert estimates.rent_backfill({'2000-01': 1.}, {}) == {}


def test_reconstruct_labels_all_three_methods():
    months = [str(m) for m in pd.period_range('2000-01', '2005-12', freq='M')]
    data = {k: {} for k in estimates.SERIES}
    data['fhfa'] = {m: 100 + i for i, m in enumerate(months)}
    data['home'] = {m: 1000. * (100 + i) for i, m in enumerate(months) if m >= '2002-01' and m != '2003-05'}
    data['rent'] = {m: 10. * (100 + i) for i, m in enumerate(months) if m >= '2004-01'}
    messages = []
    found, report = estimates.reconstruct(data, gap_policy.GapPolicy(2), messages.append)
    assert found['home']['2003-05']['method'] == 'Linear interpolation'
    assert found['home']['2001-01']['method'] == 'FHFA index scaled to Zillow home value'
    assert found['rent']['2001-01']['method'] == 'Mean rent-to-home-value ratio'
    assert {r['method'] for r in report} == {'Linear interpolation', 'Index to dollars', 'Rent backfill'} and len(messages) == 3


def test_inflation_uses_ten_year_compound_growth():
    cpi = {str(m): 100 * 1.03 ** (i / 12) for i, m in enumerate(pd.period_range('2010-01', '2020-01', freq='M'))}
    rate, first, last = estimates.inflation_basis(cpi)
    assert rate == pytest.approx(.03) and (first, last) == ('2010-01', '2020-01')
    assert estimates.inflation_basis({}) is None and estimates.inflation_basis({'2020-01': 1.}) is None
    assert estimates.inflation_value(cpi, '2021-01', rate) == pytest.approx(cpi['2020-01'] * 1.03)
    assert estimates.inflation_value(cpi, '2015-01') == cpi['2015-01'] and estimates.inflation_value(cpi, '2021-01') is None


def test_gap_policy_settings():
    r = make_repo()
    assert gap_policy.load(r).consecutive == 2 and gap_policy.load(object()).consecutive == 2
    assert gap_policy.save(r, {'consecutive': '5'}).consecutive == 5 and gap_policy.load(r).consecutive == 5
    with pytest.raises(ValueError):
        gap_policy.save(r, {'consecutive': '13'})
    with pytest.raises(ValueError):
        gap_policy.save(r, {})
    from marketmirror.operations import automation
    with pytest.raises(ValueError):
        automation.save(r, gap_policy.KEY, {'consecutive': 'x'})
    assert gap_policy.load(r).consecutive == 5
    assert 'up to 2 missing months' in gap_policy.GapPolicy().text()
    r.engine.dispose()


def test_pipeline_steps_use_one_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    calls = []
    monkeypatch.setattr(pipeline, 'refresh', lambda repo, progress, stop_requested=None, force=False, only=None: calls.append('refresh'))
    monkeypatch.setattr(prepared_market, 'prepare', lambda repo, progress, stop_requested=None: calls.append('prepare'))
    # National numbers are brought up to date after the data, whether or not this machine has service keys.
    from marketmirror.core import secrets
    from marketmirror.finance import national_values
    monkeypatch.setattr(secrets, 'fred_key', lambda root=None: 'k')
    monkeypatch.setattr(national_values, 'refresh', lambda repo, progress=None, **_: calls.append('national'))
    # The BLS rent indexes that fill San Diego rent before Zillow come with every full update.
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'download', lambda repo, progress=None, stop_requested=None, force=False, only=None: calls.append('rent indexes ' + ','.join(only)))
    pipeline.update_data(Mock(), calls.append)
    assert calls[1:] == ['refresh', 'rent indexes rent_cpi_sd,rent_cpi_us', 'prepare', 'national', 'Data update finished']
    calls.clear()
    pipeline.update_data(Mock(), calls.append, only=['home'])
    assert not any(c.startswith('rent indexes') for c in calls), 'a partial update leaves the rent indexes alone'
    calls.clear()
    def broken(*a, **kw):
        raise RuntimeError('offline')
    monkeypatch.setattr(indicators, 'download', broken)
    pipeline.update_data(Mock(), calls.append)
    assert 'Rent indexes not updated: RuntimeError; stored values kept' in calls and 'prepare' in calls
    calls.clear()
    pipeline.update_data(Mock(), calls.append, stop_requested=lambda: True)
    assert calls[-1].startswith('Data update stopped') and 'prepare' not in calls
    pipeline.publish(Mock(), calls.append)
    assert calls[-1] == 'prepare'
    from marketmirror.forecasting import five_series
    trained = []
    monkeypatch.setattr(five_series, 'train_candidate', lambda repo, epochs, settings, progress, stop_requested=None, optional=(): trained.append((epochs, settings.hidden)) or 'a' * 32)
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda repo: ())
    monkeypatch.setattr(indicators, 'choices', lambda repo: {})
    from marketmirror.forecasting import training_settings
    from marketmirror.forecasting.training_settings import TrainingSettings
    monkeypatch.setattr(training_settings, 'load_saved', lambda repo: (TrainingSettings(hidden=16), 80))
    # Training is followed straight away by the Table 10 test of the new candidate.
    tested = []
    monkeypatch.setattr(five_series, 'test_candidate', lambda repo, row, progress, stop_requested=None: tested.append(row['id']) or {'eligible': True, 'reason': 'ok'})
    monkeypatch.setattr(pipeline, 'download_due', lambda repo: False)
    from marketmirror.data import maintenance
    repo = Mock(); repo.models.return_value = [{'id': 'a' * 32}]
    monkeypatch.setattr(maintenance, 'pending_revisions', lambda repo: [{'id': 1}, {'id': 2}])
    with pytest.raises(ValueError, match='2 data revisions are held for review'):
        pipeline.train(repo, 3, calls.append)
    assert trained == []
    monkeypatch.setattr(maintenance, 'pending_revisions', lambda repo: [])
    assert pipeline.train(repo, 3, calls.append) == 'a' * 32
    assert pipeline.train(repo, None, calls.append) == 'a' * 32
    assert trained == [(3, 16), (80, 16)] and tested == ['a' * 32] * 2
    deleted = []
    monkeypatch.setattr(five_series, 'delete_model', lambda repo, version: deleted.append(version))
    with pytest.raises(five_series.Canceled, match='no candidate was saved'):
        pipeline.train(repo, 3, calls.append, stop_requested=lambda: True)
    assert deleted == ['a' * 32] and tested == ['a' * 32] * 2
    repo = Mock()
    repo.models.return_value = [{'id': 'b' * 32, 'state': 'candidate', 'metadata_json': {'protocol': 'five-v1'}}]
    monkeypatch.setattr(five_series, 'test_candidate', lambda repo, row, progress, stop_requested=None: {'eligible': True})
    assert pipeline.test(repo, 'b' * 32, calls.append) == {'eligible': True} and calls[-1].endswith('eligible for approval')
    with pytest.raises(ValueError):
        pipeline.test(repo, 'bad')
    with pytest.raises(ValueError):
        pipeline.test(repo, 'c' * 32)


def test_pipeline_cli(monkeypatch, tmp_path, capsys):
    repo = Mock()
    monkeypatch.setattr(pipeline_cli, 'Repository', Mock(connect=Mock(return_value=repo)))
    monkeypatch.setattr(pipeline_cli, 'database_url', lambda: 'sqlite://')
    done = []
    monkeypatch.setattr(pipeline, 'update_data', lambda r, p, s, force=False, only=None: done.append(('update-force' if force else 'update') + (':' + ','.join(only) if only else '')))
    monkeypatch.setattr(pipeline, 'update_indicators', lambda r, p, s, force=False, only=None: done.append('indicators:' + ','.join(only or [])))
    monkeypatch.setattr(pipeline, 'train', lambda r, e, p, s, settings_file=None: done.append(('train', e) + ((settings_file,) if settings_file else ())))
    monkeypatch.setattr(pipeline, 'test', lambda r, v, p, s=None: done.append(('test', v)))
    marker = tmp_path / 'stop.flag'
    marker.write_text('')
    monkeypatch.setenv('MM_TRAIN_STOP_FILE', str(marker))
    assert pipeline_cli.main(['update']) == 0 and not marker.exists()
    monkeypatch.delenv('MM_TRAIN_STOP_FILE')
    assert pipeline_cli.main(['update', 'force']) == 0
    assert pipeline_cli.main(['train', '7']) == 0 and pipeline_cli.main(['test', 'x']) == 0
    assert done == ['update', 'update-force', ('train', 7), ('test', 'x')]
    # The Data page's two columns: only the ticked market sources and indicators are downloaded.
    done.clear()
    assert pipeline_cli.main(['update', 'market=home,rent', 'indicators=yield10']) == 0
    assert pipeline_cli.main(['update', 'indicators=gas_west']) == 0
    assert pipeline_cli.main(['train', 'settings=/tmp/once.json']) == 0
    assert done == ['update:home,rent', 'indicators:yield10', 'indicators:gas_west', ('train', None, '/tmp/once.json')]
    from marketmirror.forecasting.five_series import Canceled
    def canceled(*args, **kwargs):
        raise Canceled('Training canceled.')
    monkeypatch.setattr(pipeline, 'train', canceled)
    assert pipeline_cli.main(['train']) == pipeline_cli.CANCELED == 3
    assert 'Canceled: Training canceled.' in capsys.readouterr().out
    assert pipeline_cli.main(['unknown']) == 1 and 'Job failed' in capsys.readouterr().out
    assert [c.args[0] for c in repo.event.call_args_list] == ['admin', 'failed']
    monkeypatch.setattr('sys.argv', ['cli', 'nothing'])
    assert pipeline_cli.main() == 1


def test_status_overview_lists_sources_and_model():
    r = make_repo()
    from marketmirror.web.public_api import overview
    from sqlalchemy import insert
    r.replace(dict(key='home', url='https://example.com', retrieved_at=now(), sha256='a' * 64), [dict(source='home', region='San Diego, CA', month='2020-01', value=1.)])
    prepared_market.prepare(r, progress=lambda _: None)
    if True:
        r.candidate(dict(id='m' * 32, state='approved', artifact='x', metadata_json={'trained_at': '2026-12-01', 'methods': {
            'home': {'method': 'lstm', 'lstm_error': 3.0, 'baseline_error': 4.0, 'error_limit': 5.0},
            'stock': {'method': 'statistical', 'lstm_error': 5.0, 'baseline_error': 2.0, 'error_limit': 4.0}, 'note': 'ignored'}}))
    data = overview(r)
    home = next(s for s in data['sources'] if s['key'] == 'home')
    assert home['latest'] == '2020-01' and home['downloaded'] and len(data['sources']) == 9
    assert next(s for s in data['sources'] if s['key'] == 'rent')['latest'] is None
    assert data['model']['accuracy'] == [{'series': 'home', 'method': 'lstm', 'error': 3.0, 'limit': 5.0, 'base_limit': None, 'setting_limit': None, 'allowance': None, 'months_ahead': None, 'label': 'LSTM qualified'},
                                         {'series': 'stock', 'method': 'statistical', 'error': 2.0, 'limit': 4.0, 'base_limit': None, 'setting_limit': None, 'allowance': None, 'months_ahead': None, 'label': 'Baseline used'}]
    from marketmirror.web.public_api import method_label
    assert method_label({'method': 'statistical'}) == 'Baseline used' and method_label({}) == 'Not tested'
    with TestClient(create_app(r)) as client:
        assert client.get('/api/public/overview').json()['model']['id'] == 'm' * 32
        assert client.get('/api/public/monthly').status_code == 404 and client.get('/api/public/formulas').status_code == 404
    r.engine.dispose()


def test_pdf_report_contents():
    from api_fixture import FixtureRepo
    from marketmirror.web import report_pdf
    from marketmirror.finance import comparison as service
    from marketmirror.web.api import Scenario
    result = service.compare(FixtureRepo(), Scenario(city='San Diego, CA', year=2020, years=2, cash=80000, closing=.02, years_in_home=1))
    result['forecast_ranges'] = [{'month': '2021-12', 'series': 'home', 'value': 1., 'low': .5, 'high': 2., 'method': 'lstm'},
                                 {'month': '2021-12', 'series': 'stock', 'value': .01, 'low': 0., 'high': .02, 'method': 'lstm'}]
    result['model_version'] = 'v1'
    pdf = report_pdf.render(result)
    assert pdf.startswith(b'%PDF') and len(pdf) > 2000
    assert any('Not included' in line for line in report_pdf.factors(result))
    assert report_pdf.assumption('tax', .012) == '1.20%' and report_pdf.assumption('insurance', 1800) == '$1,800 per year'


def test_a_canceled_run_is_discarded_and_a_canceled_test_keeps_the_model(tmp_path, monkeypatch):
    from marketmirror.forecasting import five_series
    monkeypatch.setattr(five_series, 'ROOT', tmp_path)
    run = tmp_path / 'runtime' / 'models' / 'run-1'
    (run / 'checkpoints').mkdir(parents=True)
    (run / 'checkpoints' / 'epoch-000001.pt').write_bytes(b'x')
    outside = tmp_path / 'keep'
    outside.mkdir()
    five_series._discard(outside)
    five_series._discard(tmp_path / 'runtime' / 'models')
    assert outside.is_dir() and (tmp_path / 'runtime' / 'models').is_dir()
    five_series._discard(run)
    assert not run.exists()
    record = {'id': 'f' * 32, 'artifact': 'runtime/models/none/weights.pt', 'metadata_json': {}}
    monkeypatch.setattr(five_series, '_test_candidate', lambda *a: (_ for _ in ()).throw(five_series.Canceled('Testing canceled.')))
    with pytest.raises(five_series.Canceled):
        five_series.test_candidate(None, record, print, lambda: True)
    assert not (tmp_path / 'runtime' / 'models' / 'none').exists()


def test_pdf_report_with_forecast_months_sources_and_no_monthly_data():
    from api_fixture import FixtureRepo
    from marketmirror.web import report_pdf
    from marketmirror.finance import comparison as service
    from marketmirror.web.api import Scenario
    result = service.compare(FixtureRepo(), Scenario(city='San Diego, CA', year=2020, years=2, cash=80000))
    for m in result['monthly'][-3:]:
        m['month_data_type'] = 'Forecast'
        m['market_provenance'] = dict(m.get('market_provenance') or {}, rent={'value': 2000., 'classification': 'Forecast', 'method': 'lstm'})
    result['monthly'][0]['market_provenance'] = dict(result['monthly'][0].get('market_provenance') or {}, rate={'value': None})
    result.pop('plain_story', None)
    result['sources'] = [{'key': 'home', 'retrieved_at': '2026-01-02T00:00:00', 'url': 'https://example.com/home', 'sha256': 'a' * 64},
                         {'key': 'rent', 'retrieved_at': '2026-01-02T00:00:00', 'url': 'https://example.com/rent'}]
    result['forecast_ranges'] = [{'month': '2021-06', 'series': 'home', 'value': 1., 'low': .5, 'high': 2.},
                                 {'month': '2021-07', 'series': 'home', 'value': 1., 'low': .5, 'high': 2.}]
    picture = result.get('monthly_picture')
    for p in (None, dict(picture or {}, budget=3000, budget_growth=0) if picture else None, dict(picture or {}, budget=3000, budget_growth=2.0, last_budget=3500) if picture else None):
        result['monthly_picture'] = p
        assert report_pdf.render(result).startswith(b'%PDF')
    assert report_pdf.forecast_methods(result['monthly'])[0][0] == 'Rent'
    result['monthly'], result['forecast_ranges'] = [], []
    assert report_pdf.render(result).startswith(b'%PDF')
