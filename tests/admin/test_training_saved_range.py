# /tests/admin/test_training_saved_range.py
from marketmirror.admin.pages import training


def _epochs(n):
    return [{'epoch': e, 'validation_loss': (0.1 if e <= 40 else 1.0 + e / 1000), 'training_loss': 1.0, 'alpha': None} for e in range(1, n + 1)]


def test_the_best_range_is_one_the_run_could_save():
    everything = training.ranges_from(_epochs(300), 20)
    assert min(everything, key=lambda r: r['average'])['first'] == 1
    savable = training.ranges_from(_epochs(300), 20, 150)
    assert all(r['first'] >= 150 for r in savable)
    assert min(savable, key=lambda r: r['average'])['first'] == 150


def test_the_first_savable_epoch_comes_from_the_log_or_the_settings():
    line = 'Training for the 12-month forecast: 90 training chains, 13 checking chains; the 12-month score blends in from epoch 50, counts in full from epoch 150, and only epochs from then on can be saved'
    assert training.savable_from(line) == 150
    assert training.savable_from('Epoch 3/10: training loss 1') == 1
    assert training.savable_from(settings={'train_for': 'twelve'}, fewest=1000) == 150
    assert training.savable_from(settings={'train_for': 'twelve'}, fewest=90) == 60
    assert training.savable_from(settings={'train_for': 'month'}, fewest=1000) == 1
