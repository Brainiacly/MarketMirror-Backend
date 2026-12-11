# /tests/test_admin_layout_ranges.py
import pytest, torch
from marketmirror.training_settings import TrainingSettings
from marketmirror.five_series import FiveOutputNet
from pathlib import Path

def test_custom_initialization_ranges():
    settings=TrainingSettings.from_form(dict(weight_min='0.1',weight_max='0.2',bias_min='-0.3',bias_max='-0.2'),100)
    net=FiveOutputNet(5,8,seed=42,weight_min=settings.weight_min,weight_max=settings.weight_max,bias_min=settings.bias_min,bias_max=settings.bias_max)
    for name,p in net.named_parameters():
        low,high=(-.3,-.2) if 'bias' in name else (.1,.2)
        assert torch.all(p>=low) and torch.all(p<=high)
    with pytest.raises(ValueError):TrainingSettings(weight_min=2,weight_max=1)
    with pytest.raises(ValueError):TrainingSettings(bias_min=float('nan'))

def test_shared_shell_contract():
    root=Path(__file__).resolve().parents[1]
    shell=(root/'admin_ui/templates/admin-shell.html').read_text()
    assert 'mm-admin-header' in shell and 'mm-admin-footer' in shell and '$navigation</header>' in shell
    admin=(root/'marketmirror/admin.py').read_text()
    assert admin.count('Shared Training, Testing and Deployment Status')==1
