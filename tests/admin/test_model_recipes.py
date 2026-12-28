# /tests/admin/test_model_recipes.py
"""A model's exact settings can be copied into a new Training draft, downloaded, and loaded back from a file; the model itself never changes."""
import io
import json
from test_admin_pages import repo, client, processes, sign_in
from marketmirror.forecasting.training_settings import load_saved
from marketmirror.data import indicators


def trained(repo, ident, **settings):
    from marketmirror.database import model_store
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings
    meta = {'protocol': 'five-v1', 'epochs': 1200, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
            'training_summary': {'settings': asdict(TrainingSettings(**settings)), 'targets': {'on': True, 'met': True, 'met_at': 1100, 'restarts': 1}}}
    with repo.engine.begin() as c:
        model_store.add(c, ident, 'candidate', f'runtime/models/{ident}/weights.pt', meta)


def test_clone_download_and_load_settings(repo, client):
    token = sign_in(client)
    ident = 'c' * 32
    trained(repo, ident, hidden=64, layers=2, lookback=36, learning_rate=.0003, weight_decay=.01)
    page = client.get(f'/admin/models/{ident}').text
    assert 'Exact settings and inputs' in page and 'Start a new candidate from these settings' in page and 'Keep weights small' in page and 'Train to target' not in page
    before = json.dumps(repo.models()[0]['metadata_json'], sort_keys=True)
    assert client.post('/admin/models/clone', data={'token': token, 'version': ident}, follow_redirects=False).headers['location'].endswith('/admin/models#train')
    settings, epochs = load_saved(repo)
    assert (settings.hidden, settings.layers, settings.lookback, epochs) == (64, 2, 36, 1200) and indicators.chosen(repo) == ()
    assert json.dumps(repo.models()[0]['metadata_json'], sort_keys=True) == before
    recipe = client.get(f'/admin/models/{ident}/settings.json').json()
    assert recipe['format'] == 'market-mirror-training-settings' and recipe['settings']['hidden'] == 64
    current = client.get('/admin/models/settings.json').json()
    current['settings']['hidden'] = 128
    loaded = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(json.dumps(current).encode()), 'application/json')}, follow_redirects=False)
    assert loaded.status_code == 303 and load_saved(repo)[0].hidden == 128
    bad = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(b'{"x": 1}'), 'application/json')})
    assert bad.status_code == 422 and 'not a Market Mirror training settings file' in bad.text
    assert client.post('/admin/models/clone', data={'token': token, 'version': 'd' * 32}).status_code == 422
    current['inputs'] = ['nonsense']
    odd = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(json.dumps(current).encode()), 'application/json')})
    assert odd.status_code == 422 and 'inputs this site does not have' in odd.text


def test_copy_with_the_same_starting_weights_uses_the_seed_once(repo, client, monkeypatch):
    from marketmirror.operations import automation, pipeline
    from marketmirror.database import model_store
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings
    token = sign_in(client)
    ident = 'e' * 32
    meta = {'protocol': 'five-v1', 'epochs': 1000, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
            'training_summary': {'settings': asdict(TrainingSettings(start_from='baseline')), 'seed': 8_123_456_789_012_345_678}}
    with repo.engine.begin() as c:
        model_store.add(c, ident, 'candidate', f'runtime/models/{ident}/weights.pt', meta)
    page = client.get(f'/admin/models/{ident}').text
    assert 'Copy with the same starting weights' in page and 'seed 8123456789012345678' in page
    client.post('/admin/models/clone', data={'token': token, 'version': ident, 'exact': '1'})
    assert automation.load(repo, 'next_training_seed') == {'seed': 8_123_456_789_012_345_678, 'from': ident}
    assert load_saved(repo)[0].start_from == 'baseline', 'the starting point is saved with the other settings'
    used = []
    monkeypatch.setattr(pipeline, 'train_candidate', lambda *a, seed=None, **k: used.append(seed) or 'f' * 32, raising=False)
    import marketmirror.forecasting.five_series as fs
    monkeypatch.setattr(fs, 'train_candidate', lambda *a, seed=None, **k: used.append(seed) or 'f' * 32)
    client.post('/admin/models/clone', data={'token': token, 'version': ident})
    assert automation.load(repo, 'next_training_seed') == {}, 'a plain copy clears an earlier exact start'
