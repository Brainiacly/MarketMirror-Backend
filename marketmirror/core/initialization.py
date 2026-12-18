# /marketmirror/core/initialization.py
"""Central LSTM initialization; recorded seeds are opt-in reproduction only."""
import hashlib
import secrets
import torch


def new_seed():
    return secrets.randbits(63)


def resolve_seed(seed=None):
    return new_seed() if seed is None else int(seed)


def seed_plan(count):
    """Allocate distinct seeds before dispatch, independent of worker scheduling."""
    values=[]; used=set()
    while len(values)<count:
        seed=new_seed()
        if seed not in used:used.add(seed);values.append(seed)
    return values


def parameter_checksum(net):
    digest=hashlib.sha256()
    for name,parameter in net.named_parameters():
        digest.update(name.encode());digest.update(str(parameter.dtype).encode());digest.update(str(tuple(parameter.shape)).encode());digest.update(parameter.detach().cpu().contiguous().numpy().tobytes())
    return digest.hexdigest()


def random_initial_parameters(net,seed=None,weight_min=-1.,weight_max=1.,bias_min=-1.,bias_max=1.):
    """One independent draw per weight/bias on the inclusive five-decimal grid."""
    seed=resolve_seed(seed)
    generator=torch.Generator(device='cpu').manual_seed(seed)
    with torch.no_grad():
        for name,parameter in net.named_parameters():
            low,high=(bias_min,bias_max) if "bias" in name else (weight_min,weight_max)
            values=torch.randint(round(low*100000),round(high*100000)+1,parameter.shape,generator=generator,device='cpu')
            parameter.copy_(values.to(dtype=parameter.dtype,device=parameter.device)/100000)
    return seed


