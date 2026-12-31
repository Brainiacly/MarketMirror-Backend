# /tests/forecasting/test_standings.py
# Every tested model and its hybrid twin compared section by section (one forecast in one test period), then overall, in plain words.
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting import hybrid as hy
from marketmirror.forecasting import standings
from tests.forecasting.test_train_and_test_end_to_end import setup, SMALL  # noqa: F401


def meta(home, period, downturn, limit=5.0):
    return {'methods': {'home': {'lstm_error': home, 'baseline_error': 9.0, 'error_limit': limit}},
            'split_months': {'first': '2022-01', 'last': '2025-12'},
            'past_periods': {'periods': [{'first': '2014-01', 'last': '2015-12', 'series': {'home': {'lstm': period, 'baseline': 9.0, 'limit': limit}}}]},
            'downturn_evaluation': {'first': '2007-01', 'last': '2007-12', 'series': {'home': {'lstm': downturn, 'statistical': 9.0}}}}


def test_each_model_gets_a_plain_place_in_every_section_and_overall():
    twin = {'periods': [{'kind': 'holdout', 'first': '2022-01', 'last': '2025-12', 'series': {'home': {'hybrid': 2.0, 'hybrid_passed': True, 'limit': 5.0}}},
                        {'kind': 'earlier', 'first': '2014-01', 'last': '2015-12', 'series': {'home': {'hybrid': 2.5, 'hybrid_passed': True, 'limit': 5.0}}},
                        {'kind': 'downturn', 'first': '2007-01', 'last': '2007-12', 'series': {'home': {'hybrid': 4.0, 'hybrid_passed': True, 'limit': 5.0}}}]}
    people = standings.entries([('a', 'Alpha', meta(3.0, 4.0, 6.0)), ('b', 'Beta', meta(4.0, 3.0, 4.5))], lambda i: twin if i == 'a' else None)
    assert [p['name'] for p in people] == ['Alpha', 'Alpha (hybrid twin)', 'Beta']
    result = standings.compare(people)
    assert result['order'] == ['Alpha (hybrid twin)', 'Beta', 'Alpha'], 'most sections passed first, then the best places'
    alpha = result['by']['Alpha']
    first = alpha['lines'][0]
    assert first['section'] == 'Home values (middle), newest test months 2022-01 to 2025-12'
    assert first['text'].startswith('Missed by 3.00% on average and passed (limit 5.00%). 2nd of 3.')
    assert 'Missed less than Beta (4.00%).' in first['text'] and 'Missed more than Alpha (hybrid twin) (2.00%).' in first['text']
    assert alpha['lines'][-1]['text'].startswith('Missed by 6.00% on average and did not pass'), 'the downturn miss is over the limit'
    versus = {h['other']: h for h in alpha['head_to_head']}
    assert versus['Beta']['text'] == 'Behind Beta: missed less in 1 of 3 shared sections, more in 2.'
    assert versus['Alpha (hybrid twin)']['lost'] == 3
    assert result['by']['Alpha (hybrid twin)']['summary'].startswith('1st of 3 overall. Passed 3 of 3 sections (every one).')
    assert 'fall back to the baseline' in alpha['summary']
    twin = result['by']['Alpha (hybrid twin)']
    assert twin['ratings'] == {'holdout': 100, 'earlier': 100, 'downturn': 100} and twin['overall'] == 100, 'passed and best everywhere'
    assert alpha['ratings']['downturn'] == 0 and alpha['ratings']['holdout'] == 75, 'failed and last; passed and second of three'


def test_models_on_different_months_are_not_ranked_against_each_other():
    other = meta(1.0, 1.0, 1.0)
    other['split_months'] = {'first': '2023-01', 'last': '2026-06'}
    result = standings.compare(standings.entries([('a', 'Alpha', meta(3.0, 4.0, 4.0)), ('b', 'Gamma', other)], lambda i: None))
    holdout = result['by']['Alpha']['lines'][0]
    assert holdout['of'] == 1 and 'No other model was tested on these months.' in holdout['text']


def test_real_trained_and_tested_models_compare_with_their_twins(setup):
    repo, root = setup
    made = [fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None, seed=s) for s in (5, 6)]
    said = []
    for version in made:
        fs.test_candidate(repo, next(m for m in repo.models() if m['id'] == version), progress=said.append)
    assert sum(s.startswith('TwinPeriod ') for s in said) >= 4, 'the twin reports each test period as it finishes'
    tested = [(m['id'], m['id'][:6], m['metadata_json']) for m in repo.models() if m['id'] in made]
    assert all(t[2].get('split_months', {}).get('first') for t in tested), 'the test months are saved so models can be lined up'
    result = standings.compare(standings.entries(tested, lambda i: hy.for_model(root, i)))
    assert len(result['order']) == 4 and all(result['by'][n]['lines'] for n in result['order'])
    shared = result['by'][result['order'][0]]['lines'][0]
    assert shared['of'] == 4, 'all four were tested on the same newest months'
