# /tests/forecasting/test_save_and_resume.py
"""Save and restart: a training saved mid-way carries on to exactly the same result, finished retrainings are not trained again, the
website writes down and restores its jobs, and the restart command asks, waits, restarts and reports."""
import json
import threading
import time

import numpy as np
import pytest
import torch

from marketmirror.forecasting import five_series as f
from marketmirror.forecasting.training_settings import TrainingSettings


def market(n=120):
    rng = np.random.default_rng(3)
    return np.cumsum(rng.normal(0, 1, (n, 7)), axis=0) + 100


SETTINGS = TrainingSettings(hidden=8, lookback=12, min_epochs=30, max_epochs=0, patience=3)


def test_a_training_saved_mid_way_carries_on_to_the_same_result(tmp_path, monkeypatch):
    a = market()
    x = torch.randn(3, 12, 14, dtype=torch.float64)
    plain, *_, plain_best = f.fit_model(a, SETTINGS, 30, 72, 96, seed=21)
    flag = tmp_path / 'suspend.flag'
    monkeypatch.setenv('MM_RESUME_DIR', str(tmp_path / 'place'))
    monkeypatch.setenv('MM_SUSPEND_FILE', str(flag))
    said = []

    def watch(message):
        said.append(message)
        if message.startswith('Epoch 12/'):
            flag.write_text('x')
    with pytest.raises(f.Suspended):
        f.fit_model(a, SETTINGS, 30, 72, 96, seed=21, progress=watch)
    assert any(m.startswith('Saved at epoch 12') for m in said)
    flag.unlink()
    again = []
    net, *_, best = f.fit_model(a, SETTINGS, 30, 72, 96, seed=21, progress=again.append)
    assert 'Carrying on after the server restart from epoch 13' in again
    assert best == plain_best and torch.allclose(net(x), plain(x)), 'carrying on gives what one unbroken run gives'
    quick = []
    net2, *_, best2 = f.fit_model(a, SETTINGS, 30, 72, 96, seed=21, progress=quick.append)
    assert best2 == best and torch.allclose(net2(x), net(x)) and quick and quick[-1].startswith('Already finished before the server restart')
    assert not list((tmp_path / 'place').glob('*.part.pt')), 'the saved place is cleared once the retraining finishes'


def test_an_average_of_starts_keeps_its_finished_starts(tmp_path, monkeypatch):
    a = market()
    flag = tmp_path / 'suspend.flag'
    monkeypatch.setenv('MM_RESUME_DIR', str(tmp_path / 'place'))
    monkeypatch.setenv('MM_SUSPEND_FILE', str(flag))
    s = TrainingSettings(hidden=8, lookback=12, min_epochs=10, max_epochs=0, patience=2, starts=3)

    def watch(message):
        if message.startswith('Start 2 of 3'):
            flag.write_text('x')
    with pytest.raises(f.Suspended):
        f.fit_model(a, s, 10, 72, 96, seed=5, progress=watch)
    flag.unlink()
    said = []
    f.fit_model(a, s, 10, 72, 96, seed=5, progress=said.append)
    assert sum(1 for m in said if m.startswith('Already finished before the server restart')) == 1, 'the first start is not trained again'
    assert 'Carrying on after the server restart from epoch 1' in said, 'the second start picks up where it saved'


def test_without_a_place_to_save_nothing_changes(monkeypatch):
    monkeypatch.delenv('MM_RESUME_DIR', raising=False)
    assert f.resume_folder() is None and f.suspending() is False


def test_the_restart_command_asks_waits_restarts_and_reports(tmp_path):
    from marketmirror.operations import safe_restart
    folder = tmp_path / 'runtime' / 'restart'

    def website():
        for _ in range(50):
            if (folder / 'request.json').exists():
                (folder / 'request.json').unlink()
                (folder / 'ready.json').write_text(json.dumps({'ok': True, 'saved': 2, 'waiting': 1, 'finished': 0, 'late': 0}))
                return
            time.sleep(.05)
    threading.Thread(target=website, daemon=True).start()
    ran, said = [], []

    class Done:
        returncode = 0
        stdout = 'active\n'
    code = safe_restart.main([], run=lambda cmd, **k: ran.append(cmd) or Done(), sleep=lambda s: None, say=said.append, root=tmp_path)
    assert code == 0 and ran == [['sudo', 'systemctl', 'restart', 'marketmirror'], ['systemctl', 'is-active', 'marketmirror']]
    assert '2 job(s) saved and will carry on after the restart; 1 waiting job(s) kept in the queue.' in said and said[-1].startswith('Service is active')


def test_the_restart_command_stops_when_the_website_says_no(tmp_path):
    from marketmirror.operations import safe_restart
    folder = tmp_path / 'runtime' / 'restart'
    folder.mkdir(parents=True)

    def website():
        for _ in range(50):
            if (folder / 'request.json').exists():
                (folder / 'ready.json').write_text(json.dumps({'ok': False, 'reason': 'A data update is running.'}))
                return
            time.sleep(.05)
    threading.Thread(target=website, daemon=True).start()
    ran, said = [], []
    assert safe_restart.main([], run=lambda cmd, **k: ran.append(cmd), sleep=lambda s: None, say=said.append, root=tmp_path) == 2
    assert ran == [] and 'Not saved: A data update is running.' in said
    assert safe_restart.describe(None).startswith('The website did not answer')
