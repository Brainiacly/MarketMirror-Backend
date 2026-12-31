# /tests/forecasting/test_hybrid_side_by_side.py
# The hybrid side-by-side test: the formula, the safety weights, the FHFA metro file checks, and one real run against a tested model on a
# small made-up market (a tiny network so it runs in seconds), scored on the model's own periods and saved without touching the model.
import json
import numpy as np
import pytest
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting import hybrid as hy
from tests.forecasting.test_train_and_test_end_to_end import setup, SMALL, MONTHS  # noqa: F401


def metro_text(count=120, start=1975):
    """A made-up FHFA metro file: no header, name, CBSA code, year, quarter, index, standard error; '-' before each metro's data begins."""
    rng = np.random.default_rng(5)
    lines = []
    codes = ['41740'] + [str(10000 + n) for n in range(count)]
    for c in codes:
        level = 100.0
        drift = .01 if c == '41740' else rng.uniform(.004, .016)
        for year in range(start, 2020):
            for q in range(1, 5):
                level *= 1 + drift + rng.normal(0, .004) - (.03 if 2007 <= year <= 2009 else 0)
                value = '-' if (c != '41740' and year < 1980 and int(c) % 3 == 0) else f'{level:.2f}'
                lines.append(f'"Metro {c}, XX",{c},{year},{q},{value},(1.00)')
    return '\n'.join(lines)


def test_the_metro_file_is_read_and_a_wrong_one_is_refused():
    found = hy.parse_metros(metro_text())
    assert hy.SAN_DIEGO_CBSA in found and len(found) == 121 and '1975-01' in found['41740'][1] and '1975-04' in found['41740'][1]
    with pytest.raises(ValueError, match='only'):
        hy.parse_metros('"A",1,2000,1,100,(1)\n')
    with pytest.raises(ValueError, match='unexpected row'):
        hy.parse_metros('Metro,CBSA,Year,Quarter,Index\n')
    with pytest.raises(ValueError, match='San Diego'):
        hy.parse_metros(metro_text().replace(',41740,', ',41741,'))
    with pytest.raises(ValueError, match='positive'):
        hy.parse_metros(metro_text().replace(',100.', ',-100.', 1))


def test_quarterly_growth_spreads_each_quarter_over_its_three_months():
    g = hy.quarterly_growth({'2000-01': 100.0, '2000-04': 103.0, '2000-10': 110.0})
    assert set(g) == {'2000-02', '2000-03', '2000-04'}, 'a missing quarter leaves its months out'
    assert np.isclose((1 + g['2000-02']) ** 3, 1.03)


def test_the_formula_follows_a_trend_and_lets_it_fade():
    g = np.r_[np.full(60, .002), np.linspace(.002, .01, 60)]
    formula = hy.fit_formula(g, 120)
    assert formula['kind'] == 'damped' and 0 < formula['phi'] < 1
    one, paths = hy.formula_paths(g, formula)
    assert np.all(np.diff(paths[-1]) <= 1e-12) or np.all(np.diff(paths[-1]) >= -1e-12)
    steps = np.diff(paths[-1])
    assert abs(steps[-1]) <= abs(steps[0]) + 1e-15, 'the trend fades with each month ahead'
    stock = hy.fit_formula(np.array([.01, .03, -.01, np.nan]), 4, constant=True)
    assert stock == {'kind': 'mean', 'mean': pytest.approx(.01)}


def test_safety_weights_switch_the_lstm_off_where_it_did_not_help():
    target = np.array([[1.0, 1.0], [2.0, -1.0]])
    correction = np.array([[1.0, 1.0], [2.0, 1.0]])
    w = hy.safety_weights(correction, target, np.ones((2, 2), bool))
    assert w[0] == 1.0 and w[1] == 0.0
    assert hy.safety_weights(np.zeros((2, 2)), target, np.ones((2, 2), bool)).tolist() == [0.0, 0.0]


def test_a_failed_download_keeps_the_saved_copy(tmp_path):
    said = []
    assert hy.load_metros(tmp_path, said.append, fetch=lambda: (_ for _ in ()).throw(OSError('offline'))) == {}
    assert 'not downloaded: OSError' in said[-1]
    assert hy.SAN_DIEGO_CBSA in hy.load_metros(tmp_path, said.append, fetch=metro_text)
    (tmp_path / 'runtime' / 'hybrid' / hy.METRO_FILE).touch()
    import os, time
    old = time.time() - 40 * 86400
    os.utime(tmp_path / 'runtime' / 'hybrid' / hy.METRO_FILE, (old, old))
    assert hy.SAN_DIEGO_CBSA in hy.load_metros(tmp_path, said.append, fetch=lambda: 'broken')
    assert 'the copy already saved is used' in said[-1]


def test_a_real_side_by_side_run_uses_the_models_periods_and_changes_nothing(setup, monkeypatch):
    repo, root = setup
    monkeypatch.setattr(hy, 'EPOCHS', 3)
    monkeypatch.setattr(hy, 'FINE_EPOCHS', 2)
    monkeypatch.setattr(hy, 'NEIGHBORS', 5)
    version = fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None)
    record = next(m for m in repo.models() if m['id'] == version)
    fs.test_candidate(repo, record, progress=lambda _: None)
    before = next(m for m in repo.models() if m['id'] == version)['metadata_json']
    said = []
    result = hy.run(repo, version, said.append, root=root, seeds=2, fetch=metro_text)
    after = next(m for m in repo.models() if m['id'] == version)['metadata_json']
    assert after == before, 'the tested model is not changed'
    kinds = [p['kind'] for p in result['periods']]
    assert kinds[0] == 'holdout' and 'downturn' in kinds and kinds.count('earlier') == len(before['past_periods']['periods'])
    hold = result['periods'][0]['series']['home']
    assert hold['current'] == pytest.approx(before['methods']['home']['lstm_error']) and hold['limit'] == before['methods']['home']['error_limit']
    assert hold['hybrid'] is not None and hold['origins'] > 0 and len(hold['weights']) == hy.HORIZON and all(0 <= w <= 1 for w in hold['weights'])
    assert set(result['summary']) == set(fs.TARGETS) and result['neighbors_used'] == 5 and result['seeds'] == [1000, 8919]
    assert result['periods'][0]['neighbors'] and 'Metro' in result['periods'][0]['neighbors'][0]
    saved = json.loads((root / 'runtime' / 'hybrid' / 'latest.json').read_text())
    assert saved['reference'] == version and hy.latest(root)['made_at'] == result['made_at']
    assert any(s.startswith('Side by side 1 of') for s in said) and said[-1] == 'Side-by-side test finished'
    assert any('BLS rent indexes are not downloaded' in n for n in result['notes'])
    with pytest.raises(ValueError, match='not saved'):
        hy.run(repo, 'f' * 32, root=root)
