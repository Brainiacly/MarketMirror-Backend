# /tests/database/test_initialization.py
import numpy as np
import torch
from concurrent.futures import ThreadPoolExecutor
from marketmirror.core.initialization import seed_plan, new_seed, parameter_checksum
from marketmirror.forecasting.five_series import FiveOutputNet, fit_model, restore_net
from marketmirror.forecasting.training_settings import TrainingSettings


def test_new_instances_independent_and_explicit_reproduction():
    for factory in (lambda **kw:FiveOutputNet(5,8,**kw),):
        first,second=factory(),factory()
        assert first.initialization_seed!=second.initialization_seed
        assert parameter_checksum(first)!=parameter_checksum(second)
        clone=factory(seed=first.initialization_seed)
        assert parameter_checksum(first)==parameter_checksum(clone)
        for p in first.parameters():
            assert p.dtype==torch.float64 and p.abs().max()<=1
            assert torch.allclose(p*100000,(p*100000).round(),atol=1e-8,rtol=0)
            if p.numel()>1:assert torch.unique(p).numel()>1


def test_seed_plan_and_concurrent_generation():
    a=seed_plan(300);b=seed_plan(300)
    with ThreadPoolExecutor(max_workers=8) as pool:c=list(pool.map(lambda _:new_seed(),range(300)))
    assert len(set(a+b+c))==900


def test_five_fit_and_restore(monkeypatch):
    a=np.random.default_rng(9).normal(0,.01,(80,5));s=TrainingSettings(hidden=8,lookback=6,min_epochs=1)
    monkeypatch.setattr(torch.optim.Adam,'step',lambda *args,**kwargs:None)
    d1={};d2={};d3={}
    net,*_=fit_model(a,s,1,50,65,diagnostics=d1)
    fit_model(a,s,1,50,65,diagnostics=d2)
    fit_model(a,s,1,50,65,initial=net.state_dict(),diagnostics=d3)
    assert d1['initialization_seed']!=d2['initialization_seed']
    assert d1['initial_parameter_sha256']!=d2['initial_parameter_sha256']
    assert d1['initial_parameter_sha256']==d3['initial_parameter_sha256']==parameter_checksum(restore_net(5,s,net.state_dict()))
