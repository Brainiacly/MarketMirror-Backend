# /tests/forecasting/test_trust_dial.py
"""The hybrid's trust dial, its tie-allowed pass rule, and the warning signs that widen the likely range."""
import numpy as np
import torch

from marketmirror.forecasting import five_series as f
from marketmirror.forecasting import hybrid, warning_signs
from marketmirror.forecasting.test_settings import TestSettings
from marketmirror.forecasting.training_settings import TrainingSettings


def market(n=150):
    rng = np.random.default_rng(7)
    a = rng.normal(0.003, 0.004, (n, 7))
    a[:, 2] = rng.normal(0.008, 0.04, n)
    a[:, 5] = 6 + np.cumsum(rng.normal(0, 0.1, n))
    a[:, 6] = 250 + np.arange(n) * 0.4
    return a


SETTINGS = TrainingSettings(hidden=8, lookback=12, min_epochs=20, max_epochs=0, patience=3)


def test_the_hybrid_gets_a_dial_between_zero_and_one_for_every_forecast():
    a = market()
    said, found = [], {}
    net, mean, sd, _ = f.fit_model(a, SETTINGS, 20, 96, 126, seed=5, progress=said.append, formula=True, diagnostics=found)
    dial = net.trust.numpy()
    assert dial.shape == (5,) and ((dial >= 0) & (dial <= 1)).all()
    assert found['trust'] == [float(w) for w in dial]
    assert any(m.startswith('Trust dial: home ') for m in said)


def test_a_plain_model_has_no_dial():
    a = market()
    found = {}
    net, *_ = f.fit_model(a, SETTINGS, 20, 96, 126, seed=5, diagnostics=found)
    assert 'trust' not in found and not hasattr(net, 'trust')


def test_the_dial_at_zero_is_the_formula_alone_and_at_one_adds_the_whole_correction():
    a = market()
    net, *_ = f.fit_model(a, SETTINGS, 20, 96, 126, seed=5, formula=True)
    x = torch.randn(4, 12, 14, dtype=torch.float64)
    with torch.no_grad():
        net.trust.fill_(0.0)
        alone = net(x)
        assert torch.allclose(alone, net.formula_guess(x))
        net.trust.fill_(1.0)
        full = net(x)
        correction = net.head(net.projection(net.lstm(x)[0][:, -1, :]))
        assert torch.allclose(full, net.formula_guess(x) + correction)


def test_the_dial_is_saved_and_restored_with_the_weights():
    a = market()
    net, *_ = f.fit_model(a, SETTINGS, 20, 96, 126, seed=5, formula=True)
    net.trust.copy_(torch.tensor([0.0, 0.3, 1.0, 0.5, 0.2], dtype=torch.float64))
    back = f.restore_net(7, SETTINGS, net.state_dict())
    assert torch.equal(back.trust, net.trust)


def test_a_hybrid_saved_before_the_dial_loads_fully_trusted():
    a = market()
    net, *_ = f.fit_model(a, SETTINGS, 20, 96, 126, seed=5, formula=True)
    old = {k: v for k, v in net.state_dict().items() if k != 'trust'}
    back = f.restore_net(7, SETTINGS, old)
    assert torch.equal(back.trust, torch.ones(5, dtype=torch.float64))


def test_a_tie_with_the_baseline_passes_for_the_hybrid_but_not_for_the_model():
    test = TestSettings()
    assert hybrid.passes(2.0, 2.0, 5.0, test)
    assert not hybrid.passes(2.0, 2.0, 5.0, test, ties=False)
    assert not hybrid.passes(2.1, 2.0, 5.0, test)
    assert not hybrid.passes(6.0, 7.0, 5.0, test)
    assert test.beats(1.9, 2.0) and not test.beats(2.0, 2.0)


def test_series_misses_are_shares_of_each_limit():
    real = np.array([[0.10, 0.0, 0.0, 0.0, 0.0]])
    guess = np.array([[0.10 + 0.055, 0.06, 0.04, 0.0, 0.0]])
    out = f.series_misses(guess, real)
    assert np.isclose(out[0], 5.0 / 5.0) and np.isclose(out[1], 1.0) and np.isclose(out[2], 1.0) and out[3] == 0


def months(first, n):
    import pandas as pd
    return [str(p) for p in pd.period_range(first, periods=n, freq='M')]


def test_no_warning_signs_in_a_calm_market():
    ms = months('2010-01', 180)
    data = {'home': {m: 300000 * (1.002 ** i) for i, m in enumerate(ms)}, 'rate30': {m: 4.0 for m in ms}, 'cpi': {m: 220 * (1.002 ** i) for i, m in enumerate(ms)}}
    found = warning_signs.check(data)
    assert found['signs'] == [] and found['widen'] == 1.0


def test_a_rate_shock_and_a_payment_squeeze_widen_the_range_but_never_move_the_forecast():
    ms = months('2010-01', 180)
    rate = {m: 3.0 if i < 168 else 3.0 + (i - 167) * 0.3 for i, m in enumerate(ms)}
    data = {'home': {m: 300000 * (1.004 ** i) for i, m in enumerate(ms)}, 'rate30': rate, 'cpi': {m: 220 for m in ms}}
    found = warning_signs.check(data)
    assert {s['key'] for s in found['signs']} == {'rate_shock', 'payment_burden'} and found['widen'] == warning_signs.WIDEN_BOTH
    projections = {'home': {'2025-02': {'value': 100.0, 'low': 90.0, 'high': 110.0}}, 'stock': {'2025-02': {'value': 0.01, 'low': -0.02, 'high': 0.04}}}
    warning_signs.widen(projections, found)
    home = projections['home']['2025-02']
    assert home['value'] == 100.0 and home['low'] == 80.0 and home['high'] == 120.0 and home['widened'] == 2.0
    assert projections['stock']['2025-02'] == {'value': 0.01, 'low': -0.02, 'high': 0.04}


def test_one_sign_widens_by_half_and_the_low_end_never_goes_below_zero():
    projections = {'rent': {'m': {'value': 10.0, 'low': 1.0, 'high': 19.0}}}
    warning_signs.widen(projections, {'widen': warning_signs.WIDEN_ONE})
    assert projections['rent']['m']['low'] == 0.0 and projections['rent']['m']['high'] == 23.5
