# /tests/admin/test_designs_page.py
"""Models > Designs: the tab, the start form, starting the hybrid designs test as a job, and the saved results table."""
import json

from tests.admin.test_admin_pages import sign_in  # noqa: F401
from tests.admin.test_job_lanes import client, made, roomy, repo, Proc  # noqa: F401


def saved(root):
    folder = root / 'runtime' / 'designs'
    folder.mkdir(parents=True, exist_ok=True)
    board = [{'design': 'blend_strain', 'title': 'Linear blend + fuzzy + strain rule to the downturn specialist', 'one_event': True,
              'means': [3.2, 3.9, 4.5, 1.3, 0.7, 4.2], 'passed': 6, 'every_seed': 6, 'sections': 6},
             {'design': 'flat', 'title': 'Flat guess (reference)', 'one_event': False,
              'means': [1.5, 7.6, 15.8, 3.7, 6.6, 5.1], 'passed': 2, 'every_seed': 2, 'sections': 6}]
    run = {'sections': ['Newest 2024-11 to 2026-10', 'Earlier 2022-11 to 2024-10', 'Earlier 2020-11 to 2022-10', 'Earlier 2018-11 to 2020-10',
                        'Earlier 2016-11 to 2018-10', 'Downturn 2022-07 to 2023-06'],
           'results': {}, 'seeds': 5, 'years': 250, 'trees': 300, 'tiers': ['home'], 'history': '1975-11 to 2026-10',
           'limit': {'home': 5.0}, 'board': {'home': board}, 'finished': '2027-01-02T10:00:00+00:00'}
    (folder / '20270102-100000.json').write_text(json.dumps(run), encoding='utf-8')


def test_the_designs_tab_starts_the_test_as_a_job(repo, client, made, roomy):
    token = sign_in(client)
    page = client.get('/admin/designs').text
    assert 'href="/admin/designs"' in page and 'Hybrid designs' in page and 'No runs yet.' in page and 'name="seeds"' in page
    bad = client.post('/admin/designs/start', data={'token': token, 'seeds': '50', 'years': '250', 'trees': '300'})
    assert bad.status_code == 422 and 'Seeds 1 to 10' in bad.text
    done = client.post('/admin/designs/start', data={'token': token, 'seeds': '3', 'first': '6', 'years': '400', 'trees': '200', 'tier_home': '1',
                                                     'tier_home_upper': '1'}, follow_redirects=False)
    assert done.status_code == 303
    args = made[-1].args[0]
    assert args[-6:] == ['designs', 'seeds=3', 'first=5', 'years=400', 'trees=200', 'tiers=home,home_upper']
    page = client.get('/admin/designs').text
    assert 'The test is running' in page and 'The hybrid designs test is running.' in page
    again = client.post('/admin/designs/start', data={'token': token, 'seeds': '3', 'years': '400', 'trees': '200'})
    assert again.status_code == 409


def test_saved_results_show_every_section_and_the_one_event_warning(repo, client):
    sign_in(client)
    saved(client.app.state.admin.root)
    page = client.get('/admin/designs').text
    assert 'seeds 1 to 5' in page and 'Latest results' in page and 'Middle homes' in page and '6 of 6' in page and 'Tested on one event' in page
    assert '4.20%' in page and '15.80%' in page and 'spring 2022' in page and 'Downturn: 2022-07 to 2023-06' in page


def test_the_designs_page_needs_a_signed_in_administrator(client):
    assert client.get('/admin/designs', follow_redirects=False).status_code in (303, 401, 403)
    assert client.post('/admin/designs/start', data={'seeds': '1'}, follow_redirects=False).status_code in (303, 401, 403)


def test_a_run_saved_with_a_month_in_place_of_its_first_seed_still_shows(repo, client):
    sign_in(client)
    root = client.app.state.admin.root
    saved(root)
    path = root / 'runtime' / 'designs' / '20270102-100000.json'
    run = json.loads(path.read_text(encoding='utf-8'))
    run['first'] = '1975-11'
    path.write_text(json.dumps(run), encoding='utf-8')
    page = client.get('/admin/designs')
    assert page.status_code == 200 and 'seeds 1 to 5' in page.text
