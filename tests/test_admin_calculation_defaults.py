# /tests/test_admin_calculation_defaults.py
import pytest
from sqlalchemy import create_engine
from marketmirror.repository import Repository
from marketmirror.expenses import DEFAULTS,defaults,save_administrator_defaults
from marketmirror.mortgage_fallback import qualified_rate_estimates
import pandas as pd

def test_calculation_defaults_are_validated_and_persisted():
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    values={k:v[0] for k,v in DEFAULTS.items()};values['tax']=.015
    save_administrator_defaults(repo,values)
    found,provenance=defaults(repo,'San Diego, CA',2020)
    assert found['tax']==.015 and provenance['tax']['source']=='Administrator configured default'
    with pytest.raises(ValueError):save_administrator_defaults(repo,dict(values,tax=float('nan')))
    assert defaults(repo,'San Diego, CA',2020)[0]['tax']==.015
    repo.engine.dispose()

def test_rate_fallback_requires_holdout_and_preserves_verified_rates():
    dates=list(pd.period_range('2000-01',periods=48,freq='M').astype(str));low={m:4+i*.01 for i,m in enumerate(dates)};high={m:v+.5 for m,v in low.items()};missing=dates[10];high.pop(missing)
    result=qualified_rate_estimates(high,low)
    assert set(result)=={missing} and result[missing]['value']==pytest.approx(low[missing]+.5)
    assert result[missing]['holdout_mae_pp']<1e-9 and missing not in high
    assert not qualified_rate_estimates(dict(list(high.items())[:10]),low)
    for m in dates[-12:]:high[m]+=1
    assert not qualified_rate_estimates(high,low)
