# /tests/data/test_prepared_market_edges.py
"""Forecast and publication edges: refused models, missing data, stopped series, ranges, cancelled preparation and a broken publication."""
import json
from dataclasses import asdict
import numpy as np
import pandas as pd
import pytest
import torch
from sqlalchemy import create_engine
from marketmirror.data import prepared_market as pm
from marketmirror.data import estimates as ge
from marketmirror.database.repository import Repository, now
from marketmirror.forecasting.training_settings import TrainingSettings


def sample(periods=240):
    dates = pd.period_range('2000-01', periods=periods, freq='M').astype(str)
    return {k: {m: .005 if k == 'stock' else (100 + j * 20) * (1.002) ** i for i, m in enumerate(dates)} for j, k in enumerate(ge.SERIES)}


def frozen_model(tmp_path, monkeypatch, data, **methods_extra):
    monkeypatch.setattr(pm, 'ROOT', tmp_path)
    settings = TrainingSettings(lookback=6, hidden=8)
    _, a, series, features = pm.five.prepare(pm.market_rows(data))
    tr, va = pm.five.split(a, 6)
    folder = tmp_path / 'runtime' / 'models' / 'edge'
    folder.mkdir(parents=True, exist_ok=True)
    w, f = folder / 'weights.pt', folder / 'training-data.json'
    torch.save(pm.five.FiveOutputNet(5, 8).state_dict(), w)
    f.write_text(json.dumps(dict(series=series, features=list(features), settings=asdict(settings), split=[tr, va])), encoding='utf8')
    methods = {k: {'method': 'statistical', 'baseline_eligible': True, 'error_limit': 1., **methods_extra} for k in pm.five.TARGETS}
    down = {k: {'coverage_passed': True, 'statistical': 0.} for k in methods}
    meta = dict(protocol='five-v1', baseline_policy=pm.five.BASELINE_POLICY, eligible=True, admin_tested=True, artifact_sha256=pm.five.sha(w),
                training_data_sha256=pm.five.sha(f), training_data_path=str(f.relative_to(tmp_path)), methods=methods,
                downturn_evaluation={'series': down}, mean=[0.] * 5, sd=[1.] * 5)
    return dict(id='edge', state='approved', metadata_json=meta, artifact=str(w.relative_to(tmp_path)))


def filled_repo(data):
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    for k, s in data.items():
        repo.replace(dict(key=k, url='https://example.com', retrieved_at=now(), sha256='x' * 64),
                     [dict(source=k, region=ge.CITY if k in ge.LOCAL else 'US', month=m, value=v) for m, v in s.items()])
    return repo


def test_forecast_years_without_a_database_or_with_a_broken_setting(monkeypatch):
    assert pm.forecast_years(None) == pm.FORECAST_YEARS
    from marketmirror.operations import automation

    class Repo:
        engine = None
    monkeypatch.setattr(automation, 'load', lambda *a: (_ for _ in ()).throw(RuntimeError('db')))
    assert pm.forecast_years(Repo()) == pm.FORECAST_YEARS


def test_refusals_before_any_forecast(tmp_path, monkeypatch):
    data = sample()
    record = frozen_model(tmp_path, monkeypatch, data)
    old = dict(record, metadata_json=dict(record['metadata_json'], baseline_policy='legacy'))
    with pytest.raises(ValueError, match='earlier baseline policy'):
        pm.forecast(data, {}, old, lambda _: None)
    with pytest.raises(ValueError, match='Verified history is missing'):
        pm.forecast(dict(data, rent={}), {}, record, lambda _: None)
    with pytest.raises(ValueError, match='No months to forecast'):
        pm.forecast(data, {}, record, lambda _: None, horizon=0)
    nothing = dict(record, metadata_json=dict(record['metadata_json'], methods={k: {'method': 'none'} for k in pm.five.TARGETS}))
    with pytest.raises(ValueError, match='No series qualified'):
        pm.forecast(data, {}, nothing, lambda _: None)
    broken = dict(record, metadata_json=dict(record['metadata_json'], artifact_sha256='0' * 64))
    with pytest.raises(ValueError, match='do not match frozen checksums'):
        pm.read_projection_model(broken)
    with pytest.raises(ValueError, match='Insufficient forecast context'):
        pm.recursive(None, np.zeros((2, 5)), TrainingSettings(lookback=6), None, None, {}, None, 1)
    no_cpi = dict(data, cpi={m: 1.0 for m in list(data['cpi'])[-5:]})
    with pytest.raises(ValueError, match='Insufficient verified CPI'):
        pm.forecast(no_cpi, {}, record, lambda _: None, horizon=2)


def test_ranges_a_series_ahead_of_the_others_a_stopped_series_and_no_rates(tmp_path, monkeypatch):
    data = sample()
    record = frozen_model(tmp_path, monkeypatch, data, baseline_residual_quantile=4.0)
    # Rent already has two later months: they stay as published, not forecast.
    last = max(data['rent'])
    for m in pd.period_range(pd.Period(last, 'M') + 1, periods=2, freq='M').astype(str):
        data['rent'][m] = data['rent'][last]
    data['rate15'] = {}
    # A baseline that falls to nothing stops home lower at its first invalid month.
    real = pm.five.baseline
    monkeypatch.setattr(pm.five, 'baseline', lambda a, tr, policy: np.where(np.arange(5) == 1, -2.0, real(a, tr, policy)))
    projections, evidence = pm.forecast(data, {}, record, lambda _: None, horizon=6)
    first = min(projections['home'])
    assert projections['home'][first]['low'] < projections['home'][first]['value'] < projections['home'][first]['high']
    assert projections['stock'][min(projections['stock'])]['low'] < projections['stock'][min(projections['stock'])]['high']
    assert not projections['rate15'] and 'Forecast stopped at' in evidence['unavailable_outputs'].get('home_lower', 'Forecast stopped at')
    assert all(m > max(data['rent']) for m in projections['rent'])


def test_preflight_runs_the_real_publication_steps_without_saving(tmp_path, monkeypatch):
    data = sample()
    record = frozen_model(tmp_path, monkeypatch, data)
    repo = filled_repo(data)
    evidence = pm.preflight_candidate(repo, record, progress=lambda _: None)
    assert evidence['horizon_months'] > 0 and pm.published(repo) == {}
    monkeypatch.setattr(pm, 'forecast', lambda *a, **k: ({k: {} for k in data}, {}))
    with pytest.raises(ValueError, match='No qualified forecast outputs'):
        pm.preflight_candidate(repo, record, progress=lambda _: None)
    repo.engine.dispose()


def test_prepare_cancelled_blocked_and_minimum_cash_failing(tmp_path, monkeypatch):
    data = sample()
    record = frozen_model(tmp_path, monkeypatch, data)
    repo = filled_repo(data)
    with pytest.raises(RuntimeError, match='cancelled'):
        pm.prepare(repo, progress=lambda _: None, stop_requested=lambda: True)
    asked = []
    with pytest.raises(RuntimeError, match='cancelled'):
        pm.prepare(repo, progress=lambda _: None, stop_requested=lambda: asked.append(1) or len(asked) > 1)
    repo.candidate(record)
    first = pm.prepare(repo, progress=lambda _: None)
    assert first['model_id'] == 'edge'
    said = []
    monkeypatch.setattr(pm, 'forecast', lambda *a, **k: (_ for _ in ()).throw(ValueError('model files missing')))
    from marketmirror.finance import comparison
    monkeypatch.setattr(comparison, 'refresh_minimum_cash', lambda repo, progress: (_ for _ in ()).throw(RuntimeError('no data')))
    second = pm.prepare(repo, progress=said.append)
    assert second['model_id'] is None and second['report']['forecast']['blocked'] == 'model files missing'
    assert any('Previous forecasts archived' in s for s in said) and any('Minimum cash not worked out yet' in s for s in said)
    said.clear()
    assert pm.prepare(repo, progress=said.append)['model_id'] is None and not any('archived' in s for s in said), 'nothing left to archive'
    assert pm.active(object()) == {}
    repo.engine.dispose()


def test_a_publication_whose_files_are_gone_is_refused(tmp_path, monkeypatch):
    data = sample()
    frozen_model(tmp_path, monkeypatch, data)
    repo = filled_repo(data)
    from marketmirror.database import market_store
    monkeypatch.setattr(market_store, 'load', lambda *a: {})
    pm.automation.save(repo, pm.ACTIVE, {'version': 'gone'})
    with pytest.raises(ValueError, match='incomplete'):
        pm.published(repo)
    repo.engine.dispose()


def test_minimum_cash_is_worked_out_when_missing_and_skips_months_without_a_price(tmp_path, monkeypatch):
    from sqlalchemy import delete
    from marketmirror.finance import comparison as service
    from marketmirror.database.design import start_prices, minimum_cash
    from marketmirror.web.api import Scenario
    monkeypatch.setattr(pm, 'ROOT', tmp_path)
    data = sample()
    repo = filled_repo(data)
    assert service.minimum_cash_lookup(repo) == {}, 'nothing published yet'
    pm.prepare(repo, progress=lambda _: None)
    with repo.engine.begin() as c:
        c.execute(delete(minimum_cash))
        c.execute(delete(start_prices))
    real = service.target_value
    monkeypatch.setattr(service, 'target_value', lambda data, forecasts, key, month, gaps: (_ for _ in ()).throw(ValueError('none')) if month.startswith('2005')
                        else (0, 'verified') if month.startswith('2006') else real(data, forecasts, key, month, gaps))
    table = service.minimum_cash_lookup(repo)
    assert '2004' in table and '2005' not in table and '2006' not in table and table['2004']['middle']['conventional']['total_cash'] > 0
    assert service.minimum_cash_lookup(repo) == table, 'read back as stored'
    with pytest.raises(ValueError, match='supports at most'):
        service.compare(repo, Scenario(city=ge.CITY, year=2090, years=50, cash=100000))
    # A period longer than the data allows is reported as limited.
    limited = service.coverage_limit(repo, Scenario(city=ge.CITY, year=2090, years=50, cash=100000))
    assert limited['coverage_limited'] and limited['needed_from'] == '2090-01'
    assert service.coverage_limit(repo, Scenario(city=ge.CITY, year=2005, years=2, cash=100000)) is None
    # With no verified stock data, there is no verified range.
    monkeypatch.setattr(service, '_published_context', lambda *a: ({k: {} for k in pm.five.TARGETS},))
    assert service.verified_range(repo) == {'verified_start': None, 'verified_end': None}
    repo.engine.dispose()
