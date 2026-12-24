# /tests/forecasting/test_training_targets.py
"""Train to target stops only when one checkpoint meets every active target, restarts from the best checkpoint on a plateau, and records why it
stopped. Optimizer presets set the exact constants, and the constants can still be set one by one."""
import numpy as np
import pytest
from sqlalchemy import create_engine
from marketmirror.database.repository import Repository
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting.training_settings import TrainingSettings, save_from_form, load_saved, admin_defaults, form_value, SAVED, OPTIMIZER_PRESETS, preset_of


def data():
    rng = np.random.default_rng(1)
    t = np.arange(160)
    return np.stack([100 + t * .5 + rng.normal(0, 1, 160), 99 + t * .5, 101 + t * .5, 50 + t * .2, rng.normal(0, .01, 160), 200 + t], axis=1)


def run(**kw):
    diag = {}
    fs.fit_model(data(), TrainingSettings(hidden=8, layers=1, lookback=12, min_epochs=5, patience=3, train_to_target=True, **kw), 5, 100, 130, seed=1, diagnostics=diag)
    return diag


def test_met_targets_stop_training_on_that_checkpoint():
    diag = run(target_loss=50.0, max_epochs=200)
    assert diag['stop_reason'].startswith('Targets met at epoch 5') and diag['targets']['met'] and diag['targets']['met_at'] == 5 and diag['best_epoch'] == 5
    both = run(target_loss=50.0, target_error=99.0, max_epochs=50)
    assert 'validation MAPE, middle home values (%)' in both['stop_reason']


def test_a_plateau_restarts_from_the_best_checkpoint_then_the_budget_runs_out():
    diag = run(target_loss=1e-9, min_improvement=.5, stale_epochs=10, max_restarts=1, max_epochs=300)
    assert diag['stop_reason'].startswith('Budget ran out') and not diag['targets']['met'] and diag['targets']['restarts'] == 1
    [step] = diag['targets']['adjustments']
    assert 'back to the best checkpoint' in step['reason'] and 'alpha 0.0001 -> 5e-05' in step['reason']


def test_target_rules_are_checked():
    with pytest.raises(ValueError, match='needs a validation loss target'):
        TrainingSettings(train_to_target=True)
    with pytest.raises(ValueError, match='max_restarts'):
        TrainingSettings(max_restarts=11)
    assert TrainingSettings(**{k: v for k, v in TrainingSettings().__dict__.items() if k not in ('train_to_target', 'target_loss')}).train_to_target is False


def test_presets_set_the_exact_constants_and_custom_keeps_typed_values():
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    form = {'epochs': '1000'} | {k: str(form_value(admin_defaults(), k)) for k in SAVED}
    form.pop('train_to_target')
    save_from_form(repo, form | {'optimizer_preset': 'regularized'})
    settings, _ = load_saved(repo)
    assert preset_of(settings) == 'regularized' and settings.weight_decay == OPTIMIZER_PRESETS['regularized'][2]['weight_decay']
    save_from_form(repo, form | {'optimizer_preset': 'custom', 'adam_beta1': '0.85'})
    settings, _ = load_saved(repo)
    assert preset_of(settings) == 'custom' and settings.adam_beta1 == .85
    assert preset_of(admin_defaults()) == 'recommended'
