# /tests/forecasting/test_blend.py
"""The manual blended forecast: mostly LSTM, chosen on validation months, judged by the LSTM's rules, labeled as a blend."""
import numpy as np
import pytest
import torch
from torch import nn

from marketmirror.data import prepared_market
from marketmirror.forecasting import blend, five_series as five
from marketmirror.forecasting.test_settings import TestSettings
from marketmirror.forecasting.training_settings import TrainingSettings


class Constant(nn.Module):
    """Predicts the same scaled value for every series at every step."""

    def __init__(self, value):
        super().__init__()
        self.value = nn.Parameter(torch.tensor(float(value), dtype=torch.float64), requires_grad=False)

    def forward(self, x):
        return self.value.expand(x.shape[0], 5)


def data(months=200, growth=.004):
    a = np.full((months, 5), growth)
    a[:, 2] = .01
    return a


def test_labels_and_which_series_can_be_blended():
    assert blend.label(.75) == 'Blend: 75% LSTM, 25% baseline'
    assert blend.SHARES[0] == .55 and blend.SHARES[-1] == .95 and all(s > .5 for s in blend.SHARES)
    meta = {'methods': {'home': {'method': 'statistical', 'error_limit': 5.0, 'lstm_eligible': False}, 'rent': {'method': 'lstm', 'error_limit': 6.0, 'lstm_eligible': True},
                        'stock': {'method': 'none', 'error_limit': None}, 'home_lower': {'method': 'none', 'error_limit': 5.0}}}
    assert blend.candidates_for_blend(meta) == ['home', 'home_lower']


def test_a_blend_mixes_every_step_and_shifts_the_error_between_the_two_methods():
    a = data()
    settings = TrainingSettings(lookback=12)
    mean, sd = np.zeros(5), np.ones(5)
    base = five.baseline(a, 100)
    net = Constant(.008)
    lstm_only = five.recursive_errors(net, a, settings, mean, sd, base, 100, 200, 12)['home'][0].mean()
    mixed = five.recursive_errors(net, a, settings, mean, sd, base, 100, 200, 12, weights={'home': .5})['home'][0].mean()
    baseline_error = five.recursive_errors(net, a, settings, mean, sd, base, 100, 200, 12)['home'][1].mean()
    assert lstm_only > 0 and baseline_error > 0 and mixed < min(lstm_only, baseline_error)
    share, error = blend.choose_share(net, a, settings, mean, sd, base, 100, 150, 'home', 12)
    assert share == .55 and error == pytest.approx(five.recursive_errors(net, a, settings, mean, sd, base, 100, 150, 12, weights={'home': .55})['home'][0].mean())
    rules = TestSettings()
    judged = blend.judge(net, a, settings, mean, sd, base, 150, 'home', share, rules, 12, 0, True)
    assert judged['eligible'] and judged['error'] < judged['baseline_error'] and judged['supported_months'] >= 12
    assert not blend.judge(net, a, settings, mean, sd, base, 150, 'home', share, rules, 12, 0, False)['eligible']
    strict = TestSettings(limit_home_12=.0001)
    assert not blend.judge(net, a, settings, mean, sd, base, 150, 'home', share, strict, 12, 0, True)['eligible']


def test_publication_uses_the_saved_share_and_the_downturn_bound():
    a = data()
    settings = TrainingSettings(lookback=12)
    mean, sd = np.zeros(5), np.ones(5)
    base = five.baseline(a, 100)
    net = Constant(.008)
    methods = {'home': 'blend', 'rent': 'lstm', 'stock': 'statistical', 'home_lower': 'none', 'home_upper': 'none'}
    path = prepared_market.recursive(net, a[:12], settings, mean, sd, methods, base, 3, weights={'home': .75})
    assert path[0][0] == pytest.approx(.75 * .008) and path[0][1] == pytest.approx(.008) and path[0][2] == pytest.approx(base[2]) and np.isnan(path[0][3])
    assert np.isnan(prepared_market.recursive(net, a[:12], settings, mean, sd, methods, base, 1)[0][0])
    meta = {'methods': {'home': {'method': 'blend', 'blend_eligible': True, 'blend_weight': .75, 'error_limit': 5.0}},
            'downturn_evaluation': {'series': {'home': {'coverage_passed': True, 'lstm': 3.6, 'statistical': 3.5}}}, 'test_settings': {'downturn_allowance': 10}}
    chosen, allowed = prepared_market.qualified_methods(meta)
    assert chosen['home'] == 'blend' and 'blend' in allowed['home']
    assert prepared_market.blend_weights(meta, chosen) == {'home': .75}
    meta['downturn_evaluation']['series']['home']['lstm'] = 9.0
    assert prepared_market.qualified_methods(meta)[0]['home'] == 'none'


def test_try_blend_refuses_models_it_cannot_change():
    class Repo:
        def __init__(self, records):
            self.records = records

        def models(self):
            return self.records
    with pytest.raises(ValueError, match='tested candidate'):
        blend.try_blend(Repo([{'id': 'a' * 32, 'state': 'approved', 'metadata_json': {}}]), 'a' * 32)
    with pytest.raises(ValueError, match='Test this candidate first'):
        blend.try_blend(Repo([{'id': 'a' * 32, 'state': 'candidate', 'metadata_json': {}}]), 'a' * 32)
    with pytest.raises(ValueError, match='nothing to blend'):
        blend.try_blend(Repo([{'id': 'a' * 32, 'state': 'candidate', 'metadata_json': {'admin_tested': True, 'methods': {}}}]), 'a' * 32)
