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
    assert 'Exact settings and inputs' in page and f'href="/admin/models?clone={ident}#train-model">Clone</a>' in page and 'Keep weights small' in page and 'Train to target' not in page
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


def test_clone_opens_the_whole_recipe_in_train_new_model_and_trains_from_it(repo, client, processes):
    from marketmirror.database import model_store
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings
    import json
    token = sign_in(client)
    ident = 'e' * 32
    meta = {'protocol': 'five-v1', 'epochs': 1200, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
            'training_summary': {'settings': asdict(TrainingSettings(hidden=48, start_from='baseline')), 'seed': 8_123_456_789_012_345_678}}
    with repo.engine.begin() as c:
        model_store.add(c, ident, 'candidate', f'runtime/models/{ident}/weights.pt', meta)
    page = client.get(f'/admin/models?clone={ident}').text
    window = page[page.index(f'id="clone-{ident[:12]}"'):]
    assert 'data-open-now' in page[page.index(f'id="clone-{ident[:12]}"') - 300:page.index(f'id="clone-{ident[:12]}"') + 200], 'Clone on a model page opens its window on Train'
    assert 'These are the settings this model was trained with' in window and 'name="hidden"' in window and 'value="48"' in window and 'value="1200"' in window
    assert 'Start from the same weights as this model (seed 8123456789012345678)' in window and '>Train and test</button>' in window and '>Cancel</button>' in window
    assert f'data-popover="clone-{ident[:12]}"' in page, 'the Clone picker opens the same window'
    form = {k: v for k, v in {**{f: str(getattr(TrainingSettings(hidden=48), f)) for f in ('learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'max_epochs')}}.items()}
    test_too = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'same_start': '1', 'then': 'train_test', **form, 'hidden': '64'}, follow_redirects=False)
    assert test_too.status_code == 303 and test_too.headers['location'] == '/admin/testing#test-model'
    once = json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())
    assert once['settings']['hidden'] == 64 and once['seed'] == 8_123_456_789_012_345_678 and once['auto_test'] is True and once['from'] == ident
    only = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'then': 'train', **form}, follow_redirects=False)
    assert only.headers['location'] == '/admin/models#train-model'
    assert client.post(f'/admin/models/{"9" * 32}/clone', data={'token': token, 'epochs': '1200'}).status_code == 404
    assert client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '5'}).status_code == 422


def test_train_new_model_uses_the_form_or_random_settings(repo, client, processes):
    import json
    token = sign_in(client)
    page = client.get('/admin/models').text
    assert 'Train uses the settings above as they are now.' in page and 'Save and train' not in page and 'not saved)' not in page
    from_form = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'from_form': '1', 'then': 'train', 'epochs': '1000', 'hidden': '40'}, follow_redirects=False)
    assert from_form.headers['location'] == '/admin/models#train-model'
    once = json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())
    assert once['settings']['hidden'] == 40 and once['auto_test'] is False and load_saved(repo)[0].hidden != 40, 'trains what is on the page without saving it'
    saved = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'then': 'train_test'}, follow_redirects=False)
    assert saved.headers['location'] == '/admin/testing#test-model'
    assert client.post('/admin/models/start', data={'token': token, 'from': 'default'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/models/start', data={'token': token, 'from': 'clone:' + 'a' * 32}, follow_redirects=False).headers['location'].startswith('/admin/models?clone=aaaa')
    before = len(processes)
    many = client.post('/admin/models/start', data={'token': token, 'from': 'random', 'count': '3', 'then': 'train'}, follow_redirects=False)
    assert many.status_code == 303 and len(processes) >= before, 'three random models start or wait in the queue for slots and memory'
    assert client.post('/admin/models/start', data={'token': token, 'from': 'random', 'count': '50'}).status_code == 422
    assert client.post('/admin/models/start', data={'token': token, 'from': 'random', 'count': 'x'}).status_code == 422
    assert client.post('/admin/models/start', data={'token': token, 'from': 'current', 'from_form': '1', 'epochs': '5'}).status_code == 422
