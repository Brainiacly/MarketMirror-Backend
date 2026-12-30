# /tests/forecasting/test_training_settings_checks.py
"""Every training setting is checked: each wrong value gets its own plain message; random settings skip sizes the server cannot train."""
import random
import pytest
from marketmirror.forecasting import training_settings as ts
from marketmirror.forecasting.training_settings import TrainingSettings


@pytest.mark.parametrize('field, value, message', [
    ('learning_rate', 1.0, 'Alpha'), ('hidden', 4, 'hidden must be'), ('hidden', 8.0, 'hidden must be'),
    ('weight_scope', 'some', 'by node or each'), ('weight_value', 11, 'from -10 to 10'), ('bias_value', 'x', 'from -10 to 10'),
    ('weight_nodes', '{bad', 'could not be read'), ('weight_nodes', '[]', 'number from -10 to 10'), ('bias_each', '{"a": [true]}', 'number from -10 to 10'),
    ('weight_each', '[[1, 20]]', 'number from -10 to 10'), ('max_epochs', -1, 'Most epochs'), ('adam_beta1', 1.5, 'adam_beta1 must be'),
    ('weight_decay', float('nan'), 'weight_decay'), ('recovery_factor', .95, 'Recovery factor'), ('automatic', 1, 'Smart alpha'),
    ('bias', 'yes', 'Bias must be'), ('bias_init', 2.0, 'Initial bias'), ('bias_init', float('inf'), 'Initial bias'),
])
def test_each_wrong_setting_is_refused_with_its_own_message(field, value, message):
    with pytest.raises(ValueError, match=message):
        TrainingSettings(**{field: value})


def test_hand_set_values_that_are_fine_are_kept():
    s = TrainingSettings(weight_mode='set', weight_scope='each', weight_each='{"a": [[0.1, -0.2]]}', bias_nodes='[0.5, 0]')
    assert s.weight_each and s.bias_nodes


def test_the_form_refuses_an_unknown_bias_choice_and_a_model_too_big_for_the_server():
    with pytest.raises(ValueError, match='Invalid bias setting'):
        TrainingSettings.from_form({'bias': 'maybe'}, 1000)
    with pytest.raises(ValueError, match='MB of memory'):
        ts.settings_from_form({'epochs': '1000', 'hidden': str(ts.MOST_HIDDEN), 'layers': str(ts.MOST_LAYERS), 'lookback': '600'})


def test_random_settings_skip_heavy_and_refused_sizes_and_give_up_when_nothing_fits(monkeypatch):
    sizes = iter([{'heavy': True, 'too_big': False}] + [{'heavy': False, 'too_big': False}] * 10)
    monkeypatch.setattr(ts, 'size_estimate', lambda *a, **k: next(sizes))
    real = ts.settings_from_form
    calls = []

    def once_refused(values):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError('refused')
        return real(values)
    monkeypatch.setattr(ts, 'settings_from_form', once_refused)
    assert ts.random_settings(240, 10, rng=random.Random(4))['hidden']
    monkeypatch.setattr(ts, 'size_estimate', lambda *a, **k: {'heavy': True, 'too_big': True})
    with pytest.raises(ValueError, match='No random settings fit'):
        ts.random_settings(240, 10, rng=random.Random(4), tries=3)


def test_the_baseline_rule_its_words_and_loading_old_or_broken_test_settings(monkeypatch):
    from marketmirror.forecasting import test_settings as rules
    from marketmirror.operations import automation
    # Table 10 fixes these: an old saved switch, tolerance or downturn allowance is ignored, and the LSTM must still beat the baseline.
    off = rules.validate({'beat_baseline': 'off', 'tolerance': 20, 'downturn_allowance': 50})
    assert not off.beats(9.0, 1.0) and off.rule_text() == 'lower than the baseline'
    assert off.tolerance == 0 and off.downturn_allowance == 0 and off.beat_baseline is True and off.tolerance_factor == 1 and off.downturn_factor == 1
    assert [f[0] for f in rules.OTHER_FIELDS] == ['margin']
    margin = rules.validate({'margin': 10})
    assert margin.beats(1.1, 1.0) and not margin.beats(1.2, 1.0) and 'within 10%' in margin.rule_text()
    assert not rules.DEFAULTS.beats(None, 1.0) and not rules.DEFAULTS.beats(1.0, None) and rules.DEFAULTS.rule_text() == 'lower than the baseline'
    assert rules.validate({'limit_home': 7}).limit_home_12 == 7, 'older saved names still load'
    with pytest.raises(ValueError, match='must be a number'):
        rules.validate({'margin': 'lots'})
    monkeypatch.setattr(automation, 'load', lambda repo, key: {'margin': 'lots'})
    assert rules.load(None) is rules.DEFAULTS


def test_month_checks_and_the_longest_run_skip_bad_months_and_values():
    from marketmirror.forecasting.forecast_policy import month_index, series_limit
    with pytest.raises(ValueError, match='YYYY-MM'):
        month_index('2020/01')
    found = series_limit({'2020-01': 1.0, '2020-02': 0.0, '2020-13': 1.0, '2020-03': 1.0, '2020-04': 1.0})
    assert found['verified_months'] == 3 and found['continuous_months'] == 2 and found['last_verified'] == '2020-04'
