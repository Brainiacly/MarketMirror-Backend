# /tests/forecasting/test_replacement_marks.py
"""A model better than the one in use is brought to the top: ** for the candidate for replacement, * for the runner-up."""
from marketmirror.forecasting import standings


def result(entries):
    return {'order': [e[0] for e in entries], 'by': {name: {'entry': {'id': ident, 'twin': twin}, 'overall': overall, 'summary': 'x.'} for name, ident, twin, overall in entries}}


def meta(lstm):
    return {'methods': {k: {'method': 'lstm' if i < lstm else 'statistical'} for i, k in enumerate(('home', 'rent', 'stock', 'home_lower', 'home_upper'))}}


def test_better_models_are_marked_and_moved_to_the_top():
    r = result([('Twin', 'a', True, 90), ('In use', 'u', False, 60), ('A', 'a', False, 55), ('B', 'b', False, 70), ('C', 'c', False, 65), ('D', 'd', False, 40)])
    metas = {'u': meta(1), 'a': meta(3), 'b': meta(1), 'c': meta(1), 'd': meta(0)}
    out = standings.replacement_marks(r, metas, 'u')
    assert out['marks'] == {'A': '**', 'B': '*'}, 'more qualifying forecasts first, then the higher rating'
    assert out['order'][:2] == ['A', 'B'] and 'Twin' not in out['marks']
    assert out['by']['A']['summary'].startswith('Candidate for replacement') and out['by']['B']['summary'].startswith('Runner-up')


def test_nothing_is_marked_when_no_model_beats_the_one_in_use():
    r = result([('In use', 'u', False, 60), ('A', 'a', False, 50)])
    assert standings.replacement_marks(r, {'u': meta(2), 'a': meta(2)}, 'u')['marks'] == {}
    unrated = result([('A', 'a', False, 90)])
    assert standings.replacement_marks(unrated, {'u': meta(0), 'a': meta(0)}, 'u')['marks'] == {}, 'an unrated model in use needs more qualifying forecasts'
    assert standings.replacement_marks(result([('A', 'a', False, 90)]), {'u': meta(0), 'a': meta(1)}, 'u')['marks'] == {'A': '**'}
