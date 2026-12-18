# /tests/forecasting/test_forecast_recovery.py
# Regression: qualified references must use fitting data only; no optional indicator changes required comparison coverage.
import numpy as np
import pandas as pd
import pytest
import torch
from marketmirror.forecasting import five_series as five
from marketmirror.data import prepared_market as pm
from marketmirror.forecasting.forecast_policy import publication_policy


def test_carry_forward_baseline_and_legacy_reference():
    a=np.tile([.003,.004,.005,.003,.003],(240,1));a[180:]=.1
    assert five.baseline(a,180)==pytest.approx([0,0,.005,0,0])
    assert five.baseline(a,180,'legacy-zero-growth')[1]==0
    b=five.baseline(a,180,'training-geometric-drift-v1')
    assert b==pytest.approx([.003,.004,.005,.003,.003])
    old=np.tile([.003,0,.005,.003,.003],(180,1))
    bad,_=pm.path_check(old,a[:180]);assert 'rent' in bad
    new=np.tile(b,(180,1));bad,_=pm.path_check(new,a[:180]);assert not bad
