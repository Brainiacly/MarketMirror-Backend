# /tests/forecasting/test_hybrid_designs.py
"""The hybrid designs test: the FHFA splice, the six sections, every design scored, carrying on after a restart, and the leaderboard rules."""
import math

import numpy as np
import pandas as pd
import pytest

from marketmirror.forecasting import hybrid_designs as hd

CITY = 'San Diego, CA'


def market_rows():
    """26 years of made-up San Diego months with a boom, a slide and a recovery, quarterly FHFA from 1990, and US rates and prices."""
    months = [str(p) for p in pd.period_range('1990-01', '2026-10', freq='M')]
    rng = np.random.default_rng(4)
    level, rows = 200000.0, []
    for n, m in enumerate(months):
        year = int(m[:4])
        drift = 0.012 if 2003 <= year <= 2005 else -0.015 if 2007 <= year <= 2009 else -0.006 if m >= '2022-07' and m <= '2023-06' else 0.004
        level *= 1 + drift + rng.normal(0, 0.002)
        if n % 3 == 0:
            rows.append({'source': 'fhfa', 'region': CITY, 'month': f'{m}-01', 'value': level / 1000})
        if m >= '2000-01':
            for key, scale in (('home', 1.0), ('home_lower', 0.6), ('home_upper', 1.8)):
                rows.append({'source': key, 'region': CITY, 'month': m, 'value': level * scale})
        if m >= '2015-01':
            rows.append({'source': 'rent', 'region': CITY, 'month': m, 'value': level / 250})
        rows.append({'source': 'rate30', 'region': 'US', 'month': m, 'value': 7 + 2 * math.sin(n / 40)})
        rows.append({'source': 'rate15', 'region': 'US', 'month': m, 'value': 6.3 + 2 * math.sin(n / 40)})
        rows.append({'source': 'cpi', 'region': 'US', 'month': m, 'value': 130 * 1.0025 ** n})
        rows.append({'source': 'stock', 'region': 'US', 'month': m, 'value': 0.006})
    return rows


@pytest.fixture(scope='module')
def rows():
    return market_rows()


def test_fhfa_quarters_carry_the_home_values_back_before_2000_and_meet_zillow(rows):
    f = hd.frame_from_rows(rows)
    assert f.index[0] <= '1990-02' and f.index[-1] == '2026-10'
    zillow = {r['month']: r['value'] for r in rows if r['source'] == 'home'}
    assert f.loc['2000-03', 'home'] == pytest.approx(zillow['2000-03'])
    assert np.isfinite(f.loc['1995-05', 'home']) and 0.9 < f.loc['1999-12', 'home'] / f.loc['2000-01', 'home'] < 1.1
    assert f.loc['1995-05', 'home_upper'] / f.loc['1995-05', 'home'] == pytest.approx(1.8, rel=1e-6)


def test_the_six_sections_are_found_the_test_pages_way(rows):
    f = hd.frame_from_rows(rows)
    labels = [label for *_, label in hd.sections(f)]
    assert labels[0] == 'Newest 2024-11 to 2026-10'
    assert [label.split()[0] for label in labels] == ['Newest', 'Earlier', 'Earlier', 'Earlier', 'Earlier', 'Downturn']
    assert labels[1] == 'Earlier 2022-11 to 2024-10' and labels[4] == 'Earlier 2016-11 to 2018-10'


def test_made_up_years_are_built_from_earlier_months_only(rows):
    f = hd.frame_from_rows(rows)
    frames = hd.made_up_years(f, 200, 60, np.random.default_rng(1))
    assert len(frames) == 3 and all(len(x) == 240 for x in frames)
    assert all(x['rate30'].between(2, 18).all() for x in frames)
    real = np.diff(np.log(f['home'].to_numpy()[:200]))
    made = np.diff(np.log(frames[0]['home'].to_numpy()))
    assert np.abs(made).max() < np.abs(real).max() * 1.3 + 0.01


def test_every_design_is_scored_on_every_section_and_a_restart_carries_on(rows):
    kept = {}
    out = hd.run(rows, seeds=1, years=20, trees=20, jobs=1, progress=lambda m: None, save=kept.update)
    board = out['board']['home']
    assert {r['design'] for r in board} == {name for name, *_ in hd.DESIGNS}
    assert all(r['sections'] == 6 and len(r['means']) == 6 for r in board)
    assert all(0 <= r['every_seed'] <= r['passed'] <= 6 for r in board)
    assert [r['one_event'] for r in board if r['design'] == 'blend_strain'] == [True]
    assert {'blend_strain_boom', 'blend_strain_boom15'} <= {r['design'] for r in board}
    assert len(kept) == 6
    assert out['first'] == 0 and out['history'].startswith('19')

    def never():
        raise AssertionError('a scored section was scored again')
    again = hd.run(rows, seeds=1, years=20, trees=20, jobs=1, progress=lambda m: None, stop=never, saved=kept)
    assert again['board'] == out['board']


def test_the_flat_guess_is_scored_against_the_real_numbers(rows):
    f = hd.frame_from_rows(rows)
    X, y = hd.features(f, 'home')
    c, length, _ = hd.sections(f)[0]
    test = [o for o in range(c - 1, c - 1 + length - 12 + 1)]
    expected = np.mean([abs(math.exp(-y[o]) - 1) * 100 for o in test])
    assert hd.miss(np.zeros(len(test)), y, test) == pytest.approx(expected)


def test_the_leaderboard_counts_passes_on_average_and_on_every_seed():
    labels = ['A', 'B']
    results = {'home': {'flat': {'A': [4.0, 5.5], 'B': [2.0, 3.0]}, 'anchor': {'A': [4.0, 4.5], 'B': [5.5, 5.2]}}}
    rows = {r['design']: r for r in hd.board(results, labels)['home']}
    assert rows['flat']['passed'] == 2 and rows['flat']['every_seed'] == 1
    assert rows['anchor']['passed'] == 1 and rows['anchor']['every_seed'] == 1
    assert hd.board(results, labels)['home'][0]['design'] == 'flat'


def test_the_decline_trigger_holds_back_when_prices_are_still_rising():
    X = np.zeros((3, 17))
    X[0, 1], X[0, 12], X[0, 0], X[0, 3] = -0.01, 2, -0.002, 0.01
    X[1, 1], X[1, 12], X[1, 0], X[1, 3] = -0.01, 2, 0.001, 0.01
    X[2, 1], X[2, 12], X[2, 0], X[2, 3] = -0.01, 2, -0.002, 0.05
    out = hd.trigger(np.array([0.04, 0.04, 0.04]), X, [0, 1, 2])
    assert out[0] == pytest.approx(0.5 * -0.02 + 0.5 * 0.04)
    assert out[1] == pytest.approx(0.04) and out[2] == pytest.approx(0.04)


def test_the_designs_job_saves_its_results_and_its_place_for_a_restart(tmp_path, monkeypatch):
    from marketmirror.operations import pipeline
    from marketmirror.forecasting.five_series import Suspended
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    monkeypatch.setenv('MM_RESUME_DIR', str(tmp_path / 'resume'))
    flag = tmp_path / 'suspend.flag'
    monkeypatch.setenv('MM_SUSPEND_FILE', str(flag))
    seen = []

    def fake(rows, seeds, years, tiers, trees, jobs, progress, stop, saved, save, first):
        seen.append((seeds, years, tiers, trees, dict(saved), first))
        saved = dict(saved)
        saved['home|0|Newest'] = {'flat': 1.0}
        save(saved)
        stop()
        return {'board': {'home': [{'title': 'Flat guess (reference)', 'passed': 1, 'sections': 1}]}, 'tiers': tiers}

    class Repo:
        def snapshot(self):
            return [], []
    monkeypatch.setattr(hd, 'run', fake)
    flag.write_text('')
    with pytest.raises(Suspended):
        pipeline.designs(Repo(), {'seeds': '99', 'years': '400', 'trees': '10', 'tiers': 'home,nonsense'}, progress=lambda m: None)
    assert seen[0][:4] == (10, 400, ['home'], 50) and seen[0][5] == 0
    flag.unlink()
    out = pipeline.designs(Repo(), {'seeds': '2', 'first': '5'}, progress=lambda m: None)
    assert seen[1][5] == 5
    assert seen[1][4] == {'home|0|Newest': {'flat': 1.0}} and out['finished']
    assert len(list((tmp_path / 'runtime' / 'designs').glob('*.json'))) == 1 and not (tmp_path / 'resume' / 'designs.json').exists()


def test_the_boom_trigger_needs_hot_housing_and_cheap_money_together():
    reference = np.random.default_rng(2).normal(size=(400, 17))
    X = np.zeros((2, 17))
    X[:, [1, 3, 5]] = 5.0
    X[0, [6, 8, 13, 14, 15]] = -5.0
    X[1, [6, 8, 13, 14, 15]] = 5.0
    b = hd.boom(reference, X, [0, 1])
    assert b[0] > 0.9 and b[1] < 0.1
