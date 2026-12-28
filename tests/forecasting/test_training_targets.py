# /tests/forecasting/test_training_targets.py
"""Train to target is removed; the size presets follow their formulas with Default first; optimizer presets set the exact constants."""
from sqlalchemy import create_engine
from marketmirror.database.repository import Repository
from marketmirror.forecasting.training_settings import TrainingSettings, save_from_form, load_saved, admin_defaults, form_value, SAVED, OPTIMIZER_PRESETS, preset_of


def test_train_to_target_is_gone():
    from marketmirror.database import design
    for name in ('train_to_target', 'target_loss', 'target_error', 'min_improvement', 'stale_epochs', 'time_cap_minutes', 'max_restarts'):
        assert name not in TrainingSettings.__dataclass_fields__ and name not in SAVED and name not in design.training_settings.c


def test_size_presets_follow_their_formulas_and_default_comes_first():
    from marketmirror.forecasting.training_settings import size_presets
    found = size_presets(400, 10)
    assert list(found)[0] == 'default' and found['default'][2]['hidden'] == admin_defaults().hidden == 32
    assert found['data'][2]['hidden'] == max(8, round(400 / (5 * (10 + 5))))  # Ns / (5 (Ni + No)) = 5.3, so the floor of 8
    assert size_presets(3000, 10)['data'][2]['hidden'] == 40
    assert found['two_thirds'][2]['hidden'] == round(2 / 3 * 10 + 5)          # 2/3 Ni + No = 11.7
    assert found['two_layers'][2]['layers'] == 2 and all(v[2]['epochs'] >= 1000 for v in found.values())


def test_presets_set_the_exact_constants_and_custom_keeps_typed_values():
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    form = {'epochs': '1000'} | {k: str(form_value(admin_defaults(), k)) for k in SAVED}
    save_from_form(repo, form | {'optimizer_preset': 'regularized'})
    settings, _ = load_saved(repo)
    assert preset_of(settings) == 'regularized' and settings.weight_decay == OPTIMIZER_PRESETS['regularized'][2]['weight_decay']
    save_from_form(repo, form | {'optimizer_preset': 'custom', 'adam_beta1': '0.85'})
    settings, _ = load_saved(repo)
    assert preset_of(settings) == 'custom' and settings.adam_beta1 == .85
    assert preset_of(admin_defaults()) == 'recommended'


def test_preset_explanations_show_the_real_arithmetic():
    from marketmirror.forecasting.training_settings import size_presets
    small = size_presets(261, 26)
    assert '= 1.68, raised to the smallest allowed size, 8 units.' in small['data'][1] and small['data'][2]['hidden'] == 8
    assert '= 22.33, so 22 units.' in small['two_thirds'][1] and small['two_layers'][2] == dict(small['two_layers'][2], hidden=8, layers=2)
    assert 'lowered to the largest allowed size, 1024 units.' in size_presets(10_000_000, 10)['data'][1]
