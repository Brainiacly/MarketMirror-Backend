# /tests/web/test_public_checks.py
"""Data and checks page: every data source, and every forecast behind the model in use's scores, recomputed and shown to visitors."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'tests' / 'forecasting'))


def test_checks_list_the_sources_without_a_model():
    from api_fixture import FixtureRepo, TestClient, create_app
    with TestClient(create_app(FixtureRepo())) as client:
        data = client.get('/api/public/status?part=checks').json()
    assert data['model'] is None
    names = {s['key']: s for s in data['sources']}
    assert names['home']['provider'] == 'Zillow Home Value Index' and names['stock']['provider'].startswith('Robert Shiller') and names['rate30']['url'].endswith('MORTGAGE30US')
    with TestClient(create_app(FixtureRepo())) as client:
        assert 'server' in client.get('/api/public/status').json(), 'the plain status answer is unchanged'


def test_checks_show_the_model_in_use_with_every_forecast(tmp_path, monkeypatch):
    import test_evidence
    from marketmirror.web import public_api
    (tmp_path / 'root').mkdir()
    root, record = test_evidence.build(tmp_path / 'root')
    record = dict(record, state='approved', metadata_json=record['metadata_json'] | {'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper', 'cpi'], 'tested_at': '2026-12-02T00:00:00'})

    class Repo:
        def models(self):
            return [record]
    monkeypatch.setattr(public_api, 'published', lambda repo: {'verified': {}})
    data = public_api.checks(Repo(), root)
    model = data['model']
    assert model['all_match'] and model['files_unchanged'] and len(model['forecasts']) == 5
    home = next(f for f in model['forecasts'] if f['key'] == 'home')
    assert home['forecasts'] == len(home['rows']) == 13 and home['better_by'] is not None and home['rows'][0]['start_value'] > 0
    assert abs(home['lstm'] - home['saved_lstm']) < 1e-9
    assert (tmp_path / 'root' / 'runtime' / 'audit').is_dir(), 'the check is saved so visitors do not repeat it'
