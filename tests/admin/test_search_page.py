# /tests/admin/test_search_page.py
"""Models > Search: the tab, the start form, starting and stopping a search, the trials table and the winner's final check."""
import json
from marketmirror.forecasting import search
from tests.admin.test_admin_pages import sign_in, model  # noqa: F401
from tests.admin.test_job_lanes import client, made, roomy, repo, Proc  # noqa: F401


def test_the_search_tab_starts_a_search_and_shows_its_trials(repo, client, made, roomy, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda r: [])
    token = sign_in(client)
    page = client.get('/admin/search').text
    assert 'href="/admin/search"' in page and 'Start a search' in page and 'name="trials"' in page and 'Sized to each layer (Xavier)' in page
    assert 'Let the search try both' in page and 'name="starts"' in page
    bad = client.post('/admin/search/start', data={'token': token, 'trials': '99', 'parallel': '2', 'starts': '1', 'init': 'random'})
    assert bad.status_code == 422 and 'Trials must be from 4' in bad.text
    done = client.post('/admin/search/start', data={'token': token, 'trials': '4', 'parallel': '2', 'starts': '1', 'init': 'both'}, follow_redirects=False)
    assert done.status_code == 303
    ctx = client.app.state.admin
    state = search.load(ctx.root)
    assert state['status'] == 'running' and len(state['trials']) == 2 and len(made) == 2
    page = client.get('/admin/search').text
    assert 'This search' in page and '0 of 4 trials done' in page
    assert 'Waiting for a slot' in page or 'Training' in page
    assert 'Stop search' in page and 'Final check of the winner' not in page
    assert client.post('/admin/search/stop', data={'token': token}, follow_redirects=False).status_code == 303
    assert search.load(ctx.root)['status'] == 'stopping'
    assert client.post('/admin/search/stop', data={'token': token}).status_code == 409


def test_a_finished_search_shows_the_winner_and_trains_it_with_five_starts(repo, client, made, roomy, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda r: [])
    token = sign_in(client)
    ctx = client.app.state.admin
    model(repo, 'c' * 32, 'candidate', admin_tested=True, downturn_evaluation={'series': {'home': {'lstm': 6.0, 'statistical': 5.0}}})
    values = {'hidden': 16, 'layers': 1, 'lookback': 24, 'learning_rate': 0.0001, 'patience': 20, 'weight_decay': 0.0, 'start_from': 'zero'}
    search.save(ctx.root, {'id': 'abcd', 'seed': 1, 'status': 'done', 'config': {'trials': 4, 'parallel': 2, 'starts': 1, 'init': 'xavier'},
                           'trials': [{'n': 1, 'name': 'Search abcd trial 1', 'values': values, 'why': 'even spread', 'status': 'scored', 'objective': 112.5, 'version': 'c' * 32,
                                       'details': {'forecasts_every_period': 1, 'forecasts': 5, 'periods_passed': 9, 'periods_possible': 20, 'beat_baseline_by': 4.2}}]})
    page = client.get('/admin/search').text
    assert '★ Best so far' in page and '1 of 5 forecasts passed every period' in page and 'Final check of the winner' in page
    assert 'Newest held-out months' in page and 'Housing downturn' in page and 'Train the winner with five starts' in page
    assert client.post('/admin/search/confirm', data={'token': token}, follow_redirects=False).status_code == 303
    path = made[-1].args[0][-1].split('=', 1)[1]
    sent = json.loads(open(path, encoding='utf-8').read())
    assert sent['settings']['starts'] == 5 and sent['settings']['weight_mode'] == 'xavier' and sent['settings']['hidden'] == 16 and 'winner, 5 starts' in sent['name']


def test_unfinished_trials_can_be_run_again_from_the_search_tab(repo, client, made, roomy, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda r: [])
    token = sign_in(client)
    ctx = client.app.state.admin
    values = {'hidden': 16, 'layers': 1, 'lookback': 24, 'learning_rate': 0.0001, 'patience': 20, 'weight_decay': 0.0, 'start_from': 'zero'}
    search.save(ctx.root, {'id': 'abcd', 'seed': 1, 'status': 'running', 'config': {'trials': 4, 'parallel': 1, 'starts': 1, 'init': 'random'},
                           'trials': [{'n': 1, 'name': 'Search abcd trial 1', 'values': values, 'status': 'failed', 'objective': None, 'details': {'reason': 'x'}}]})
    page = client.get('/admin/search').text
    assert 'Run the 1 unfinished trial again' in page
    assert client.post('/admin/search/retry', data={'token': token}, follow_redirects=False).status_code == 303
    state = search.load(ctx.root)
    assert state['trials'][0]['status'] == 'lost' and state['trials'][1]['why'].startswith('trial 1 again') and len(made) == 1
