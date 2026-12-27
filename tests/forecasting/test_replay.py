# /tests/forecasting/test_replay.py
# A model trained again from the same frozen data, settings and seed comes out identical, weight for weight (NFR-MOD-04);
# a different seed gives a different model, so the seed really is what makes a run repeatable.
import numpy as np
import torch
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting.training_settings import TrainingSettings


def data():
    rng = np.random.default_rng(7)
    return np.stack([rng.normal(.004, .01, 120), rng.normal(.004, .01, 120), rng.normal(.004, .01, 120),
                     rng.normal(.003, .005, 120), rng.normal(.007, .04, 120)], axis=1)


def train(seed):
    settings = TrainingSettings(hidden=8, lookback=6, min_epochs=5, patience=3, max_epochs=30)
    net, mean, sd, best = fs.fit_model(data(), settings, 15, 90, 110, seed=seed)
    return {k: v.clone() for k, v in net.state_dict().items()}, mean, sd, best


def test_same_frozen_inputs_and_seed_give_the_same_weights():
    a, mean_a, sd_a, best_a = train(12345)
    b, mean_b, sd_b, best_b = train(12345)
    assert a.keys() == b.keys() and all(torch.equal(a[k], b[k]) for k in a), 'every weight and bias matches exactly'
    assert np.array_equal(mean_a, mean_b) and np.array_equal(sd_a, sd_b) and best_a == best_b


def test_a_different_seed_gives_a_different_model():
    a, *_ = train(12345)
    c, *_ = train(54321)
    assert any(not torch.equal(a[k], c[k]) for k in a)
