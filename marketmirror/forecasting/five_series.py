# /marketmirror/forecasting/five_series.py
"""Five-output experimental candidate."""
import collections
import copy, hashlib, json, math, re, uuid, time, csv
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import torch
from torch import nn
from sqlalchemy import insert, select, update
from marketmirror.core.config import ROOT
from marketmirror.forecasting.artifact_paths import model_path
from marketmirror.database.design import forecast_runs as stored_runs
from marketmirror.database import create, read, model_store
from marketmirror.forecasting.training_settings import TrainingSettings
from marketmirror.core.initialization import new_seed, resolve_seed, random_initial_parameters, parameter_checksum

TARGETS=('home','rent','stock','home_lower','home_upper')
_REFIT=None  # display only (not hashed)
def _twin_line(progress,label,m):f=re.match(r'Epoch (\d+)/(\d+): training loss ([^;]+); validation loss ([^;]+)',m);n=int(f.group(1)) if f else 0;(f and n%20==0 and progress(f'TwinRefit {label} '+json.dumps([n,int(f.group(2)),float(f.group(3)),float(f.group(4))])))  # display only (not hashed)
def _refit_line(progress,label,total,m):f=re.match(r'Epoch (\d+)/(\d+): training loss ([^;]+); validation loss ([^;]+)',m);n=int(f.group(1)) if f else 0;(f and n%20==0 and progress(f'Refit {label} '+json.dumps([n,int(f.group(2)),float(f.group(3)),float(f.group(4))])));(f and total and n%100==0 and progress(f'Testing 3/5: past period {label} of {total} refit epoch {n} of {f.group(2)}'))  # display only (not hashed)


class Canceled(RuntimeError):
    """An administrator stopped the job. Training leaves nothing behind; testing leaves the trained model as it was."""


class Suspended(RuntimeError):
    """The server is about to restart: the job saved where it was and stopped. After the restart it starts again and carries on from there."""


def resume_folder():
    """Where this job keeps what it needs to carry on after a restart (set by the website for every Train and Test job), or None."""
    import os
    value=os.getenv('MM_RESUME_DIR','')
    return Path(value) if value else None


def suspending():
    """True once the website asked every job to save and stop for a restart."""
    import os
    value=os.getenv('MM_SUSPEND_FILE','')
    return bool(value) and Path(value).exists()


def fit_key(a,settings,epochs,train_end,validation_end,seed,formula):
    """One retraining's name inside a job: the same data, settings, epochs, split, seed and kind always get the same name, so after a restart
    each retraining finds its own saved state and a finished one is not trained again."""
    from dataclasses import asdict as _asdict
    finite=np.where(np.isfinite(a),a,0.0)
    text=json.dumps([_asdict(settings),int(epochs),int(train_end),int(validation_end),int(seed),bool(formula),list(a.shape),round(float(finite.sum()),6)],default=str,sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def _save_atomic(obj,path):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');torch.save(obj,tmp);tmp.replace(path)


def _discard(folder):
    import shutil
    root=(ROOT/'runtime'/'models').resolve()
    if folder.resolve().is_relative_to(root) and folder.resolve()!=root:shutil.rmtree(folder,ignore_errors=True)
from marketmirror.data.indicators import KEYS as INDICATOR_KEYS, BY_KEY as INDICATORS
OPTIONAL=('rate15','rate30','cpi','rate30_change12','payment_burden')+INDICATOR_KEYS
BASELINE_POLICY='carry-forward-v1'
TOLERANCE=0.0
STALL_RANGES=5  # ranges past the minimum without a better one before training stops
def within(error,limit,tolerance=TOLERANCE):return error is not None and limit is not None and error<=limit*(1+tolerance)
from marketmirror.forecasting.test_settings import TestSettings
ACCEPTANCE={'home':(12,5.0),'home_lower':(12,5.0),'home_upper':(12,5.0),'rent':(12,6.0),'stock':(12,4.0)}
CITY='San Diego, CA'
# Table 10 Minimum history: rent forecasting needs at least 60 verified months; home value LSTM forecasts need 10 years (checked in score).
MINIMUM_MONTHS={'rent':60}

def formula_settings(a,train_end):
    """The hybrid twin's formula for each forecast, fitted on the training months only: damped-trend smoothing of monthly change for home
    values and rent, the training average for stock returns. Returns (alpha, beta, phi) rows and a constant per forecast (NaN where none)."""
    from marketmirror.forecasting.hybrid import fit_formula
    params=np.zeros((5,3));const=np.full(5,np.nan)
    for j,k in enumerate(TARGETS):
        f=fit_formula(np.asarray(a[:train_end,j],dtype=np.float64),train_end,constant=(k=='stock'))
        if f['kind']=='mean':const[j]=f['mean']
        else:params[j]=(f['alpha'],f['beta'],f['phi'])
    return params,const


class FiveOutputNet(nn.Module):
    def __init__(self,features,hidden=16,layers=1,bias=True,bias_init=0.,output_head='linear',dtype=torch.float64,seed=None,initialize=True,weight_min=-1.,weight_max=1.,bias_min=-1.,bias_max=1.,anchor=None,formula=None):
        super().__init__()
        # The hybrid twin: the forecast is the formula's guess from the same input months plus what the network learns, so the network learns the formula's misses.
        # Buffers are not weights: the twin starts from exactly the same weights and biases as the model with the same seed.
        if formula is not None:
            params,const,fmean,fsd=(np.asarray(v,dtype=np.float64) for v in formula)
            self.register_buffer('formula_params',torch.as_tensor(params,dtype=dtype));self.register_buffer('formula_const',torch.as_tensor(const,dtype=dtype))
            self.register_buffer('formula_mean',torch.as_tensor(fmean,dtype=dtype));self.register_buffer('formula_sd',torch.as_tensor(fsd,dtype=dtype))
            # The trust dial: for each forecast, how much of the network's correction is added to the formula (1 = all of it, 0 = the formula alone).
            # It is 1 while training and is set on the checking months afterwards (choose_trust).
            self.register_buffer('trust',torch.ones(5,dtype=dtype))
        else:self.formula_params=None
        self.features=features
        # Start from the baseline: the forecast is the simple baseline plus what the network learns, so a network that learned nothing equals the baseline.
        if anchor is not None:self.register_buffer('anchor',torch.as_tensor(np.asarray(anchor,dtype=np.float64),dtype=dtype))
        else:self.anchor=None
        self.lstm=nn.LSTM(2*features,hidden,num_layers=layers,bias=bias,batch_first=True,dtype=dtype)
        activations={'relu':nn.ReLU,'leaky_relu':lambda:nn.LeakyReLU(.01),'tanh':nn.Tanh,'gelu':nn.GELU}
        if output_head=='linear':self.projection=nn.Identity()
        elif output_head in activations:self.projection=nn.Sequential(nn.Linear(hidden,hidden,bias=bias,dtype=dtype),activations[output_head]())
        else:raise ValueError('Unknown output head activation')
        self.head=nn.Linear(hidden,5,bias=bias,dtype=dtype)
        self.output_head=output_head
        self.initialization_seed=random_initial_parameters(self,seed,weight_min,weight_max,bias_min,bias_max) if initialize else None
    def load_state_dict(self,state,strict=True,**kw):
        # A hybrid saved before the trust dial existed (or mid-training after an upgrade) keeps its dial where it is now.
        if self.formula_params is not None:
            state={k:v for k,v in state.items() if k!='trust_base'}
            if 'trust' not in state:state=dict(state,trust=self.trust.detach().clone())
        return super().load_state_dict(state,strict=strict,**kw)
    def formula_guess(self,x):
        """The formula's one-month guess for each forecast from the input months alone, in the network's scaled units."""
        values=x[:,:,:5]*self.formula_sd+self.formula_mean;seen=x[:,:,self.features:self.features+5]>.5
        alpha,beta,phi=self.formula_params[:,0],self.formula_params[:,1],self.formula_params[:,2]
        level=torch.zeros_like(values[:,0]);trend=torch.zeros_like(level);started=torch.zeros_like(seen[:,0])
        for t in range(values.shape[1]):
            g,p=values[:,t],seen[:,t];guess=level+phi*trend
            new_level=torch.where(started,alpha*g+(1-alpha)*guess,g);new_trend=torch.where(started,beta*(new_level-level)+(1-beta)*phi*trend,torch.zeros_like(trend))
            level,trend=torch.where(p,new_level,torch.where(started,guess,level)),torch.where(p,new_trend,torch.where(started,phi*trend,trend));started=started|p
        guess=torch.where(started,level+phi*trend,self.formula_mean.expand_as(level))
        guess=torch.where(torch.isfinite(self.formula_const),torch.nan_to_num(self.formula_const).expand_as(guess),guess)
        return (guess-self.formula_mean)/self.formula_sd
    def forward(self,x):
        out=self.head(self.projection(self.lstm(x)[0][:,-1,:]))
        if self.formula_params is not None:out=self.formula_guess(x)+self.trust*out
        return out if self.anchor is None else out+self.anchor


def node_rows(name,shape,hidden):
    """Which node each row of a parameter feeds: LSTM gate rows repeat the hidden units (4 gates), the projection feeds hidden units,
    and the head feeds the five outputs (numbered after the hidden units)."""
    if name.startswith('head.'):return [hidden+r for r in range(shape[0])]
    return [r%hidden for r in range(shape[0])]


def apply_initial(net,settings):
    """Starting weights and biases an administrator set (Train, Advanced, Starting weights and biases): all one value, one value per node,
    or each value by hand. Random ones keep their seeded draw."""
    hidden=net.lstm.hidden_size
    if getattr(settings,'weight_mode','random')=='xavier':xavier_weights(net)
    with torch.no_grad():
        for kind in ('weight','bias'):
            if getattr(settings,kind+'_mode','random')!='set':continue
            scope=getattr(settings,kind+'_scope');params=[(n,p) for n,p in net.named_parameters() if (('bias' in n)==(kind=='bias'))]
            if scope=='all':
                for _,p in params:p.fill_(float(getattr(settings,kind+'_value')))
            elif scope=='node':
                nodes=json.loads(getattr(settings,kind+'_nodes') or '[]')
                if len(nodes)!=hidden+5:
                    raise ValueError(f'Starting {kind}s by node need {hidden+5} values ({hidden} hidden units and 5 outputs); {len(nodes)} were given. Open Starting {kind}s again after changing the size.')
                for n,p in params:
                    for r,node in enumerate(node_rows(n,p.shape,hidden)):p[r]=float(nodes[node])
            else:
                each=json.loads(getattr(settings,kind+'_each') or '{}')
                for n,p in params:
                    if n not in each:
                        raise ValueError(f'Starting {kind}s: no values for {n}. Open Starting {kind}s again after changing the size or inputs.')
                    t=torch.as_tensor(each[n],dtype=p.dtype)
                    if tuple(t.shape)!=tuple(p.shape):
                        raise ValueError(f'Starting {kind}s: {n} needs {tuple(p.shape)} values, {tuple(t.shape)} were given.')
                    p.copy_(t)
    return net


def xavier_weights(net):
    """Starting weights sized to each layer (Xavier/Glorot uniform): each weight matrix draws from plus or minus sqrt(6/(fan_in+fan_out)),
    so wider layers start with smaller weights. Each gate of an LSTM is its own layer here (a quarter of the stacked rows). The draw uses the
    model's own seed, so the same seed gives the same start, and values stay on the 0.00001 grid like every other start. Biases are left as drawn."""
    seed=net.initialization_seed if net.initialization_seed is not None else 0
    generator=torch.Generator(device='cpu').manual_seed((int(seed)*2654435761+97)%(2**63))
    with torch.no_grad():
        for name,p in net.named_parameters():
            if 'bias' in name or p.dim()<2:continue
            rows=p.shape[0]//4 if name.startswith('lstm.') else p.shape[0]
            bound=math.sqrt(6.0/(rows+p.shape[1]))
            draw=(torch.rand(p.shape,generator=generator,dtype=torch.float64)*2-1)*bound
            p.copy_((torch.round(draw*100000)/100000).to(dtype=p.dtype))
    return net


def initial_values(features,settings,seed):
    """The exact starting weights and biases a training with this seed and these settings begins from: {'weight'|'bias': {name: nested list}}."""
    net=FiveOutputNet(features,settings.hidden,settings.layers,settings.bias,settings.bias_init,settings.output_head,seed=seed,weight_min=settings.weight_min,
                      weight_max=settings.weight_max,bias_min=settings.bias_min,bias_max=settings.bias_max)
    apply_initial(net,settings)
    out={'weight':{},'bias':{}}
    for n,p in net.named_parameters():out['bias' if 'bias' in n else 'weight'][n]=[round(float(x),5) for x in p.detach().reshape(-1)] if p.dim()==1 else [[round(float(x),5) for x in row] for row in p.detach().reshape(p.shape[0],-1)]
    return out


def restore_net(features,settings,state):
    # An average of starts keeps each member under members.<k>.; each is restored on its own and averaged again.
    if any(k.startswith('members.') for k in state):
        count=1+max(int(k.split('.')[1]) for k in state if k.startswith('members.'))
        parts=[restore_net(features,settings,{k[len(f'members.{i}.'):]:v for k,v in state.items() if k.startswith(f'members.{i}.')}) for i in range(count)]
        averaged=AveragedNet(parts);averaged.eval();return averaged
    # Old direct-linear float32 weights retain their original architecture and precision.
    dtype=state['lstm.weight_ih_l0'].dtype
    formula=tuple(state[k].numpy() for k in ('formula_params','formula_const','formula_mean','formula_sd')) if 'formula_params' in state else None
    net=FiveOutputNet(features,settings.hidden,settings.layers,settings.bias,settings.bias_init,settings.output_head,dtype=dtype,initialize=False,anchor=state['anchor'].numpy() if 'anchor' in state else None,formula=formula)
    net.load_state_dict(state);net.eval();return net


def tensor_for(net,values):
    return torch.as_tensor(values,dtype=next(net.parameters()).dtype)

# Inputs worked out from two or three published series, so the model sees the relationship directly instead of having to find it in 270 months:
# the change in the 30-year mortgage rate over 12 months (a rate shock, in points), and the payment burden (the monthly payment on the middle home
# value at that month's 30-year rate, divided by the CPI as a stand-in for incomes).
DERIVED={'rate30_change12':('rate30',),'payment_burden':('home','rate30','cpi')}


def derive(key,raw):
    """One derived input by month from the raw series it is built from."""
    rate=raw.get('rate30',{})
    if key=='rate30_change12':
        return {m:v-rate[str(pd.Period(m,'M')-12)] for m,v in rate.items() if str(pd.Period(m,'M')-12) in rate}
    home,cpi=raw.get('home',{}),raw.get('cpi',{})
    out={}
    for m,price in home.items():
        if m in rate and m in cpi and cpi[m]>0:
            i=rate[m]/1200;payment=price*i/(1-(1+i)**-360) if i>0 else price/360
            out[m]=payment/cpi[m]
    return out


def prepare(rows,optional=()):
    features=TARGETS+tuple(dict.fromkeys(optional))
    if any(k not in ('rate15','rate30','cpi') and k not in INDICATORS and k not in DERIVED for k in features[5:]):raise ValueError('Unknown optional feature')
    series={k:{} for k in features};raw={k:{} for k in ('home','rate30','cpi')}
    for row in rows:
        k=row['source'];m=row['month'];v=float(row['value'])
        if not math.isfinite(v):continue
        if k in raw and row['region']==(CITY if k=='home' else 'US') and v>0:raw[k][m]=v
        if k in series and k in DERIVED:series[k][m]=v;continue  # a frozen copy keeps the derived values themselves
        if k in series and row['region']==(CITY if k in ('home','home_lower','home_upper','rent') else 'US') and (v>-1 if k=='stock' else v>=0 if k in INDICATORS and INDICATORS[k].zero_ok else v>0):series[k][m]=v
    for k in features[5:]:
        if k in DERIVED and not series[k]:series[k]=derive(k,raw)
    dates=[m for k in ('home','home_lower','home_upper','rent') for m in series[k]]
    if not dates:raise ValueError('No published housing data available')
    end=max(m for k in TARGETS for m in series[k]);months=pd.period_range(min(dates),end,freq='M').astype(str).tolist()
    a=np.full((len(months),len(features)),np.nan,np.float64)
    for j,k in enumerate(features):
        for i,m in enumerate(months):
            if m not in series[k]:continue
            if k=='stock' or j>=5:a[i,j]=series[k][m]
            elif i and months[i-1] in series[k]:a[i,j]=series[k][m]/series[k][months[i-1]]-1
    return months,a,series,features

def split(a,lookback):
    # Fixed calendar cutoffs shared across all configurations.
    n=len(a);tr=n-48;va=n-24
    if tr-lookback<24 or va-tr<12 or n-va<12:raise ValueError('Insufficient calendar history for fitting, validation and independent testing')
    return tr,va

def split_report(a,months,features,lookback,tr,va):
    ix=np.arange(len(a));out={}
    for j,k in enumerate(features):
        present=np.isfinite(a[:,j]);out[k]={}
        for name,lo,hi in [('fit',lookback,tr),('validation',tr,va),('holdout',va,len(a))]:
            mask=(ix>=lo)&(ix<hi);ids=np.flatnonzero(mask&present)
            out[k][name]={'first':months[lo] if lo<hi else None,'last':months[hi-1] if lo<hi else None,'usable':len(ids),'missing':int((mask&~present).sum()),'missing_months':[months[i] for i in np.flatnonzero(mask&~present)]}
    return out

def write_report(folder,name,data):
    path=folder/name;tmp=path.with_suffix('.tmp')
    tmp.write_text(name.replace('.txt','')+'\n'+json.dumps(data,indent=2,allow_nan=False,default=str)+'\n',encoding='utf8');tmp.replace(path)

def fitting_data(a,lookback,train_end,validation_end):
    a=np.asarray(a,dtype=np.float64);fit=a[:train_end];mask=np.isfinite(fit);count=mask.sum(0);mean=np.divide(np.nansum(fit,0),count,out=np.zeros(a.shape[1],np.float64),where=count>0)
    sq=np.where(mask,(fit-mean)**2,0).sum(0);sd=np.maximum(np.sqrt(np.divide(sq,count,out=np.zeros_like(mean),where=count>0)),1e-6)
    present=np.isfinite(a);normal=np.where(present,(a-mean)/sd,0).astype(np.float64)
    inputs=np.concatenate((normal,present.astype(np.float64)),axis=1)
    ix=np.arange(lookback,len(a));x=torch.tensor(np.stack([inputs[i-lookback:i] for i in ix]));y=torch.tensor(normal[ix,:5]);mask=torch.tensor(present[ix,:5]);return x,y,mask,mean,sd,ix

def balanced_loss(pred,target,mask):
    squared=(pred-target).square();counts=mask.sum(dim=0);totals=torch.where(mask,squared,torch.zeros_like(squared)).sum(dim=0)
    return (totals[counts>0]/counts[counts>0]).mean()

ALPHA_MAX=.01  # smart alpha never goes above this

# Training for the 12-month forecast. Fixed before any run and never tuned on the test months:
# epochs 1-50 score only the next month; from 50 to 150 the 12-month score blends in up to TWELVE_WEIGHT, and only epochs after that can be saved.
# The first proof run blended in over the second third of the epochs (500-1,000 of 1,500), but its checking months were best near epoch 170,
# so every saved model was chosen before the 12-month score counted. Inside a Table 10 limit each forecast still costs a little (TWELVE_INSIDE), so learning does not stop just short of the limit; outside it costs steeply.
TWELVE_MONTHS=12
TWELVE_WARMUP=50
TWELVE_FULL=150
TWELVE_WEIGHT=1.
TWELVE_INSIDE=.1
TWELVE_STRIDE=3  # each epoch chains every third starting month, a different third each epoch
TWELVE_CLIP=.5   # a 12-month chain sums many steps' errors, so one step may move the weights half as far

def twelve_month_targets(a,ix):
    """For each window's first forecast month: the real 12-month change of each series (the month-12 return for stock), NaN where a month is missing."""
    a=np.asarray(a,dtype=np.float64);out=np.full((len(ix),5),np.nan)
    for k,i in enumerate(ix):
        if i+TWELVE_MONTHS>len(a):continue
        block=a[i:i+TWELVE_MONTHS,:5]
        with np.errstate(invalid='ignore'):out[k]=np.prod(1+block,axis=0)-1
        out[k,2]=block[-1,2]
    return out

def twelve_month_chain(net,x,features,mean,sd):
    """The model's own 12-month chain from each window, kept differentiable: each guess becomes the newest month, the extra inputs keep their last value,
    just as the tests run it. Returns the 12-month change of each series (the month-12 return for stock), in real units."""
    m=torch.as_tensor(mean[:5],dtype=x.dtype);s=torch.as_tensor(sd[:5],dtype=x.dtype);last=x[:,-1,:];steps=[]
    hist=x
    for _ in range(TWELVE_MONTHS):
        out=net(hist);steps.append(out*s+m)
        row=torch.cat((out,last[:,5:features],torch.ones_like(out),last[:,features+5:]),dim=1)
        hist=torch.cat((hist[:,1:,:],row[:,None,:]),dim=1)
    raw=torch.stack(steps,dim=1);change=torch.prod(1+raw,dim=1)-1
    return torch.cat((change[:,:2],raw[:,-1,2:3],change[:,3:]),dim=1)

def twelve_month_loss(predicted,actual):
    """The 12-month score under the Table 10 limits: each error as a share of its limit r; cost TWELVE_INSIDE*r^2, plus (r-1)^2 past the limit."""
    real=torch.as_tensor(actual,dtype=predicted.dtype);seen=torch.isfinite(real);real=torch.nan_to_num(real)
    gap=(predicted-real).abs()*100;gap=torch.cat((gap[:,:2]/torch.clamp(1+real[:,:2],min=1e-6),gap[:,2:3],gap[:,3:]/torch.clamp(1+real[:,3:],min=1e-6)),dim=1)
    limit=torch.as_tensor([ACCEPTANCE[k][1] for k in TARGETS],dtype=predicted.dtype);r=gap/limit
    cost=TWELVE_INSIDE*r.square()+torch.relu(r-1).square()
    counts=seen.sum(dim=0);totals=torch.where(seen,cost,torch.zeros_like(cost)).sum(dim=0)
    return (totals[counts>0]/counts[counts>0]).mean() if (counts>0).any() else None

TRUST_GRID=tuple(i/10 for i in range(11))
TRUST_PROOF=0.05


def series_misses(predicted,actual):
    """The mean 12-month miss of each forecast as a share of its Table 10 limit (NaN where nothing can be checked)."""
    real=np.asarray(actual,dtype=np.float64);guess=np.asarray(predicted,dtype=np.float64);seen=np.isfinite(real)
    gap=np.abs(guess-np.nan_to_num(real))*100
    for j in (0,1,3,4):gap[:,j]=gap[:,j]/np.clip(1+np.nan_to_num(real[:,j]),1e-6,None)
    limit=np.array([ACCEPTANCE[k][1] for k in TARGETS],dtype=np.float64)
    out=np.full(5,np.nan)
    for j in range(5):
        if seen[:,j].any():out[j]=float((gap[seen[:,j],j]/limit[j]).mean())
    return out


def choose_trust(net,a,settings,train_end,validation_end,mean,sd,progress=lambda _:None):
    """The trust dial of a hybrid, set on its checking months with the same 12-month chains the tests use. For each forecast it tries 0, 0.1 ... 1
    of the network's correction and keeps the smallest setting whose miss is within 5% of the best. The correction counts only if it beats the
    formula alone there by at least 5%; without that proof the hybrid is the damped-trend formula. Returns the dial, or None for a model that is not a hybrid."""
    parts=list(net.members) if isinstance(net,AveragedNet) else [net]
    if any(getattr(p,'formula_params',None) is None for p in parts):return None
    x,y,mask,_,_,ix=fitting_data(a,settings.lookback,train_end,validation_end)
    rows=np.flatnonzero((ix>=train_end)&(ix+TWELVE_MONTHS<=validation_end))
    if len(rows)<3:rows=np.flatnonzero((ix>=max(0,train_end-24))&(ix+TWELVE_MONTHS<=validation_end))
    if len(rows)<3:
        for p in parts:p.trust.fill_(0.0)
        progress('Trust dial: too few checking months for 12-month chains; the hybrid uses the formula alone')
        return [0.0]*5
    ahead=twelve_month_targets(a,ix)[rows];xs=x[rows];features=a.shape[1]
    def misses(dial):
        for p in parts:p.trust.copy_(torch.as_tensor(dial,dtype=p.trust.dtype))
        with torch.no_grad():return series_misses(twelve_month_chain(net,xs,features,mean,sd).numpy(),ahead)
    dial=np.zeros(5)
    for _ in range(2):
        for j in range(5):
            tried=[]
            for w in TRUST_GRID:
                d=dial.copy();d[j]=w;tried.append((w,misses(d)[j]))
            ok=[(w,m) for w,m in tried if np.isfinite(m)]
            if not ok:dial[j]=0.0;continue
            best=min(m for _,m in ok)
            if best>ok[0][1]*(1-TRUST_PROOF):dial[j]=0.0;continue
            dial[j]=min(w for w,m in ok if m<=best*(1+TRUST_PROOF))
    misses(dial)
    progress('Trust dial: '+', '.join(f'{k} {w:.1f}' for k,w in zip(TARGETS,dial)))
    return [float(w) for w in dial]


def twelve_schedule(epochs):
    """When the 12-month score starts and when it counts in full: epochs 50 and 150, earlier for rounds shorter than 225 epochs (a third and two thirds)."""
    return min(TWELVE_WARMUP,epochs/3),min(TWELVE_FULL,2*epochs/3)

def twelve_weight(epoch,epochs):
    """How much the 12-month score counts in training at this epoch: none during the warm-up, rising to TWELVE_WEIGHT when it counts in full."""
    start,full=twelve_schedule(epochs)
    return TWELVE_WEIGHT*min(1.,max(0.,(epoch-start)/max(1.,full-start)))

def make_optimizer(net,settings):
    """Backpropagation through time computes each weight's gradient; the optimizer decides how the weights move."""
    p=net.parameters();lr=settings.learning_rate;b=(settings.adam_beta1,settings.adam_beta2);eps=settings.adam_epsilon;wd=settings.weight_decay
    name=getattr(settings,'optimizer','adam')
    if name=='adamw':return torch.optim.AdamW(p,lr=lr,betas=b,eps=eps,weight_decay=wd)
    if name=='nadam':return torch.optim.NAdam(p,lr=lr,betas=b,eps=eps,weight_decay=wd)
    if name=='rmsprop':return torch.optim.RMSprop(p,lr=lr,alpha=settings.adam_beta2,eps=eps,weight_decay=wd,momentum=settings.adam_beta1)
    if name=='sgd':return torch.optim.SGD(p,lr=lr,momentum=settings.adam_beta1,nesterov=settings.adam_beta1>0,weight_decay=wd)
    return torch.optim.Adam(p,lr=lr,betas=b,eps=eps,weight_decay=wd)

class AveragedNet(nn.Module):
    """Average of starts: the same settings trained from several seeds. Every forecast is the plain average of the members' forecasts, so
    everything that uses a model (testing, the earlier periods, the downturn, the published forecasts) uses the average without knowing it."""
    def __init__(self,members):
        super().__init__()
        self.members=nn.ModuleList(members)
        self.initialization_seed=getattr(members[0],'initialization_seed',None)
    def forward(self,x):
        return torch.stack([m(x) for m in self.members]).mean(dim=0)


def start_seed(seed,k):
    """The seed of start k in an average of starts: start 0 uses the model's own seed; the others follow from it, so one seed rebuilds them all."""
    return int(seed) if k==0 else (int(seed)*6364136223846793005+1442695040888963407*k)%(2**63)


def fit_model(a,settings,epochs,train_end,validation_end,seed=None,progress=lambda _:None,stop_requested=None,initial=None,checkpoint_folder=None,diagnostics=None,torch_threads=1,initial_optimizer=None,months=None,formula=False,quiet=False):
    """Trains one model, or with an average of starts (settings.starts above 1) that many from seeds that follow from the first, and returns
    their average. Restored weights always continue one model."""
    starts=int(getattr(settings,'starts',1) or 1)
    if starts<=1 or initial is not None:
        return fit_single(a,settings,epochs,train_end,validation_end,seed,progress,stop_requested,initial,checkpoint_folder,diagnostics,torch_threads,initial_optimizer,months,formula,quiet)
    seed=resolve_seed(seed);members=[];best=[];first=None
    for k in range(starts):
        if stop_requested and stop_requested():raise Canceled('Training canceled. The partial model and its checkpoints were deleted; no candidate was saved and no test will run.')
        tell=progress if not (_REFIT is not None and not quiet) else _REFIT
        tell(f'Start {k+1} of {starts}: seed {start_seed(seed,k)}')
        found={} if diagnostics is not None else None
        net,mean,sd,chosen=fit_single(a,settings,epochs,train_end,validation_end,start_seed(seed,k),progress,stop_requested,None,(checkpoint_folder/f'start-{k+1}') if checkpoint_folder else None,found,torch_threads,None,months,formula,quiet)
        members.append(net);best.append(chosen)
        if k==0:first=found
    if diagnostics is not None and first is not None:
        diagnostics.update(first);diagnostics.update(starts=starts,start_seeds=[start_seed(seed,k) for k in range(starts)],start_best_epochs=best,seed=seed)
    tell=progress if not (_REFIT is not None and not quiet) else _REFIT
    tell(f'Average of {starts} starts ready: chosen epochs {", ".join(str(b) for b in best)}')
    averaged=AveragedNet(members);averaged.eval()
    return averaged,mean,sd,best[0]


def fit_single(a,settings,epochs,train_end,validation_end,seed=None,progress=lambda _:None,stop_requested=None,initial=None,checkpoint_folder=None,diagnostics=None,torch_threads=1,initial_optimizer=None,months=None,formula=False,quiet=False):
    """formula=True trains the hybrid twin: the same network, same seed and same settings, whose forecast is the formula's guess plus the network."""
    if _REFIT is not None and not quiet:progress=_REFIT  # display only (not hashed)
    torch.set_num_threads(max(1,int(torch_threads)));seed=resolve_seed(seed) if initial is None else seed;x,y,mask,mean,sd,ix=fitting_data(a,settings.lookback,train_end,validation_end)
    dtype=initial['lstm.weight_ih_l0'].dtype if initial is not None else torch.float64
    x=x.to(dtype=dtype);y=y.to(dtype=dtype)
    anchor=(baseline(a,train_end)-mean[:5])/sd[:5] if getattr(settings,'start_from','zero')=='baseline' and not formula else None
    if anchor is not None and not np.isfinite(anchor).all():raise ValueError('The simple baseline could not be worked out from the training months')
    twin=(*formula_settings(a,train_end),mean[:5],sd[:5]) if formula else None
    net=FiveOutputNet(a.shape[1],settings.hidden,settings.layers,settings.bias,settings.bias_init,settings.output_head,dtype=dtype,seed=seed,initialize=initial is None,weight_min=settings.weight_min,weight_max=settings.weight_max,bias_min=settings.bias_min,bias_max=settings.bias_max,anchor=anchor,formula=twin)
    if initial is not None:net.load_state_dict(initial)
    else:apply_initial(net,settings)  # weights and biases an administrator set by hand replace the random ones
    initial_checksum=parameter_checksum(net)
    progress(f"Starting {'restored' if initial is not None else 'new'} model; seed={seed}; initial parameter SHA256={initial_checksum}")
    opt=make_optimizer(net,settings)
    if initial_optimizer is not None:
        try:opt.load_state_dict(initial_optimizer)
        except (ValueError,KeyError):progress('The earlier optimizer state does not match the chosen optimizer; starting it fresh')
        for group in opt.param_groups:group['lr']=settings.learning_rate  # the current alpha applies to the new round
    train=ix<train_end;valid=(ix>=train_end)&(ix<validation_end)
    if not mask[train].any() or not mask[valid].any():raise ValueError('No verified fitting or validation targets')
    keep_at=resume_folder() if initial is None and initial_optimizer is None else None
    key=fit_key(a,settings,epochs,train_end,validation_end,seed,formula) if keep_at else None
    if keep_at and (keep_at/f'{key}.done.pt').exists():
        done=torch.load(keep_at/f'{key}.done.pt',map_location='cpu',weights_only=False)
        net.load_state_dict(done['model']);net.eval()
        if diagnostics is not None:diagnostics.update(done.get('diagnostics') or {})
        progress(f"Already finished before the server restarted: chosen epoch {done['best_epoch']}")
        return net,mean,sd,done['best_epoch']
    twelve=getattr(settings,'train_for','month')=='twelve';features=a.shape[1]
    if twelve:
        ahead=twelve_month_targets(a,ix);chain_train=np.flatnonzero(ix+TWELVE_MONTHS<=train_end);chain_valid=np.flatnonzero((ix>=train_end)&(ix+TWELVE_MONTHS<=validation_end))
        if not len(chain_train):raise ValueError('Too few training months for a 12-month chain')
        start,full=twelve_schedule(epochs)
        progress(f'Training for the 12-month forecast: {len(chain_train)} training chains, {len(chain_valid)} checking chains; the 12-month score blends in from epoch {int(start)}, counts in full from epoch {int(full)}, and only epochs from then on can be saved')
    def checking_score():
        """Checking loss: the next month, plus the full-weight 12-month score when training for it, so every epoch is judged the same way."""
        with torch.no_grad():
            output=net(x[valid]);value=float(balanced_loss(output,y[valid],mask[valid]))
            if twelve and len(chain_valid):
                extra=twelve_month_loss(twelve_month_chain(net,x[chain_valid],features,mean,sd),ahead[chain_valid])
                if extra is not None:value+=TWELVE_WEIGHT*float(extra)
        return output,value
    # Training always runs every epoch (no early stopping).
    window=max(1,min(settings.patience,epochs));run=collections.deque(maxlen=window);best_average=float('inf')
    best=None;best_score=float('inf');best_epoch=0;recent=[];ranked=[];history=[];started=time.monotonic();reason='Completed all epochs'
    # Smart alpha (automatic): every `window` epochs the average validation loss is compared with the best average so far.
    last_check=float('inf');since_check=0
    # Fewest and most epochs: every round runs at least `epochs`.
    maximum=max(epochs,settings.max_epochs or epochs);improved_at=0;ranges=[];block=[]
    # Every few epochs the log gets the checking months' real values and the model's guesses (monthly change, %), so the Train page can chart them.
    chart_every=max(10,maximum//60);valid_rows=ix[valid.numpy()] if hasattr(valid,'numpy') else ix[valid]
    def chart_line(epoch,output):
        out={'epoch':epoch,'months':[months[i] if months is not None and i<len(months) else f'month {int(i)}' for i in valid_rows],'series':{}}
        guess=output.detach().numpy()*sd[:5]+mean[:5];real=y[valid].numpy()*sd[:5]+mean[:5];seen=mask[valid].numpy()
        for j,k in enumerate(TARGETS):
            out['series'][k]={'actual':[round(float(v)*100,4) if s else None for v,s in zip(real[:,j],seen[:,j])],'predicted':[round(float(v)*100,4) for v in guess[:,j]]}
        return 'TrainChart '+json.dumps(out,allow_nan=False)
    if initial_optimizer is not None:
        net.eval();best_score=checking_score()[1]
        best=copy.deepcopy(net.state_dict())
        if checkpoint_folder:
            checkpoint_folder.mkdir(parents=True,exist_ok=True);p=checkpoint_folder/'epoch-000000.pt';torch.save({'model':best,'optimizer':opt.state_dict(),'epoch':0,'validation':best_score},p);ranked=[(best_score,0,p)]
    first_epoch=1
    if keep_at and (keep_at/f'{key}.part.pt').exists():
        saved=torch.load(keep_at/f'{key}.part.pt',map_location='cpu',weights_only=False)
        net.load_state_dict(saved['model']);opt.load_state_dict(saved['optimizer'])
        run=collections.deque([(e,v,st) for e,v,st in saved['run']],maxlen=window)
        best=saved['best'];best_score=saved['best_score'];best_epoch=saved['best_epoch'];best_average=saved['best_average']
        history=saved['history'];ranges=saved['ranges'];block=saved['block'];last_check=saved['last_check'];since_check=saved['since_check'];improved_at=saved['improved_at']
        first_epoch=saved['epoch']+1
        progress(f'Carrying on after the server restart from epoch {first_epoch:,}')
    def save_for_restart(epoch):
        _save_atomic({'model':net.state_dict(),'optimizer':opt.state_dict(),'run':list(run),'best':best,'best_score':best_score,'best_epoch':best_epoch,'best_average':best_average,
                      'history':history,'ranges':ranges,'block':block,'last_check':last_check,'since_check':since_check,'improved_at':improved_at,'epoch':epoch},keep_at/f'{key}.part.pt')
    for epoch in range(first_epoch,maximum+1):
        if stop_requested and stop_requested():reason='Administrator requested stop';break
        if keep_at and suspending():
            save_for_restart(epoch-1)
            progress(f'Saved at epoch {epoch-1:,} for the server restart')
            raise Suspended('Saved for the server restart; it carries on after the restart')
        net.train();opt.zero_grad();pred=net(x[train]);loss=balanced_loss(pred,y[train],mask[train]);grad=float('nan')
        weight=twelve_weight(epoch,epochs) if twelve else 0.
        if weight>0:
            chosen=chain_train[chain_train%TWELVE_STRIDE==epoch%TWELVE_STRIDE]
            if not len(chosen):chosen=chain_train
            extra=twelve_month_loss(twelve_month_chain(net,x[chosen],features,mean,sd),ahead[chosen])
            if extra is not None:loss=loss+weight*extra
        if torch.isfinite(loss):
            loss.backward();grad=float(torch.nn.utils.clip_grad_norm_(net.parameters(),TWELVE_CLIP if twelve else 1.))
            if math.isfinite(grad):opt.step()
        net.eval();output,score=checking_score()
        if not (torch.isfinite(loss) and math.isfinite(grad) and math.isfinite(score)):
            if not settings.automatic or not run:raise ValueError('Nonfinite training loss, gradient or validation loss')
            net.load_state_dict(run[-1][2]);lr=float(opt.param_groups[0]['lr']);new=max(1e-6,lr*settings.recovery_factor)
            for group in opt.param_groups:group['lr']=new
            progress(f'Epoch {epoch}: step was not finite; back to the last good weights, alpha {lr:g} -> {new:g}');continue
        run.append((epoch,score,copy.deepcopy(net.state_dict())))
        if best is None:best_epoch,best_score,best=run[-1]
        if len(run)==window:
            average=sum(r[1] for r in run)/window
            if average<best_average and (not twelve or run[0][0]>=full):best_average=average;best_epoch,best_score,best=run[window//2];improved_at=epoch
        block.append(score)
        if len(block)==window:
            ranges.append({'first':epoch-window+1,'last':epoch,'average':sum(block)/window,'lowest':min(block),'highest':max(block),'alpha':float(opt.param_groups[0]['lr'])});block=[]
        lr=float(opt.param_groups[0]['lr']);history.append({'epoch':epoch,'training_loss':float(loss.detach()),'validation_loss':score,'gradient_norm_before_clip':grad,'alpha':lr})
        since_check+=1
        if settings.automatic and since_check>=window and len(run)==window:
            # Compare this range with the previous one.
            average=sum(r[1] for r in run)/window;since_check=0;new=lr;floor=max(1e-6,settings.learning_rate/10)
            if average>last_check*1.02:
                # Lower alpha and keep going from where training is. Jumping back to the best weights so far made the loss leap to an earlier,
                # higher point each time; the best range is still kept and saved at the end.
                new=max(floor,lr*settings.recovery_factor);why='validation got worse; smaller steps from here'
            elif average>last_check*.999 and lr<settings.learning_rate:
                # Back up toward the starting alpha after a cut, never above it: raising alpha past the start on every plateau made it climb
                # until training overshot and was cut again, a saw-tooth that never settles.
                new=min(settings.learning_rate,lr*1.5);why='validation stopped improving'
            last_check=average
            if new!=lr:
                for group in opt.param_groups:group['lr']=new
                progress(f'Epoch {epoch}: {why}; alpha {lr:g} -> {new:g}')
        if checkpoint_folder:
            checkpoint_folder.mkdir(parents=True,exist_ok=True);p=checkpoint_folder/f'epoch-{epoch:06}.pt';tmp=p.with_suffix('.tmp');torch.save({'model':net.state_dict(),'optimizer':opt.state_dict(),'epoch':epoch,'validation':score},tmp);tmp.replace(p);recent.append((epoch,p));ranked.append((score,epoch,p));recent=recent[-settings.checkpoint_recent:];ranked=sorted(ranked)[:settings.checkpoint_best];keep={v[1] for v in recent}|{v[2] for v in ranked}
            for old in checkpoint_folder.glob('epoch-*.pt'):
                if old not in keep:old.unlink()
        if epoch>=epochs and maximum>epochs and epoch-improved_at>=STALL_RANGES*window:
            reason=f'Stopped after {epoch:,} epochs: past the minimum of {epochs:,} and no better range in the last {STALL_RANGES*window:,} epochs';break
        progress(f'Epoch {epoch}/{maximum}: training loss {float(loss.detach()):.6f}; validation loss {score:.6f}; alpha {float(opt.param_groups[0]["lr"]):g}')
        if epoch==1 or epoch%chart_every==0:
            try:progress(chart_line(epoch,output))
            except (ValueError,TypeError):pass
    if best is None:raise ValueError('Training stopped before any candidate could be saved')
    net.load_state_dict(best);net.eval()
    finished_here=keep_at is not None and reason!='Administrator requested stop'
    if diagnostics is not None:
        diagnostics.update(train_for=getattr(settings,'train_for','month'),output_head=settings.output_head,precision=str(next(net.parameters()).dtype),initialization='restored weights' if initial is not None else (f'Xavier (Glorot) uniform weights sized to each layer on the five-decimal grid, biases [{settings.bias_min:g}, {settings.bias_max:g}]' if getattr(settings,'weight_mode','random')=='xavier' else f'independent uniform five-decimal grid: weights [{settings.weight_min:g}, {settings.weight_max:g}], biases [{settings.bias_min:g}, {settings.bias_max:g}]'),initialization_seed=seed,initial_parameter_sha256=initial_checksum,epochs_completed=len(history),maximum_epochs=maximum,minimum_epochs=epochs,best_epoch=best_epoch,best_validation_loss=best_score,stable_window=window,stable_window_average=best_average,ranges=ranges,stop_reason=reason,duration_seconds=time.monotonic()-started,weights=sum(p.numel() for n,p in net.named_parameters() if 'bias' not in n),biases=sum(p.numel() for n,p in net.named_parameters() if 'bias' in n),history=history)
    progress(f'{reason}; chosen epoch {best_epoch} (middle of the best {window} consecutive epochs, average validation loss {best_average:.6f}); its validation loss {best_score:.6f}')
    if formula:
        dial=choose_trust(net,a,settings,train_end,validation_end,mean,sd,progress)
        if diagnostics is not None:diagnostics['trust']=dial
    if finished_here:
        _save_atomic({'model':net.state_dict(),'best_epoch':best_epoch,'diagnostics':dict(diagnostics) if diagnostics is not None else {}},keep_at/f'{key}.done.pt')
        (keep_at/f'{key}.part.pt').unlink(missing_ok=True)
    return net,mean,sd,best_epoch

def predict_rows(net,a,lookback,mean,sd):
    dtype=np.float32 if next(net.parameters()).dtype==torch.float32 else np.float64
    present=np.isfinite(a);normal=np.where(present,(a-mean)/sd,0).astype(dtype);inputs=np.concatenate((normal,present.astype(dtype)),axis=1)
    output=np.full((len(a),5),np.nan)
    with torch.no_grad():output[lookback:]=net(tensor_for(net,np.stack([inputs[i-lookback:i] for i in range(lookback,len(a))]))).numpy()*sd[:5]+mean[:5]
    return output

def baseline(a,train_end,policy=BASELINE_POLICY):
    """Frozen training-only reference (Table 15): carry the last known home and rent value forward (zero monthly change) and use the historical average stock return."""
    stock=a[:train_end,2];stock=stock[np.isfinite(stock)];out=np.array([0.,0.,float(stock.mean()) if len(stock) else np.nan,0.,0.])
    if policy in (BASELINE_POLICY,'legacy-zero-growth'):return out
    if policy!='training-geometric-drift-v1':raise ValueError('Unknown baseline policy')
    # Retained only to read candidates trained before the report-aligned baseline.
    for j in (0,1,3,4):
        v=a[:train_end,j];v=v[np.isfinite(v)&(v>-1)]
        out[j]=float(np.expm1(np.log1p(v).mean())) if len(v) else np.nan
    return out

def errors(pred,actual,j):
    result=np.abs(pred-actual)*100
    return result if j==2 else result/np.maximum(1+actual,1e-6)

def validation_metrics(net,a,settings,mean,sd,tr,va):
    pred=predict_rows(net,a[:va],settings.lookback,mean,sd);base=baseline(a,tr);out={}
    for j,k in enumerate(TARGETS):
        v=a[tr:va,j];p=pred[tr:va,j];mask=np.isfinite(v)&np.isfinite(p)
        out[k]={'months':int(mask.sum()),'lstm':float(errors(p[mask],v[mask],j).mean()) if mask.any() else None,'statistical':float(errors(base[j],v[mask],j).mean()) if mask.any() and np.isfinite(base[j]) else None}
    return out

def recursive_errors(net,a,settings,mean,sd,base,start,end,h):
    """Rolling-origin recursive h-month-ahead errors with every origin and target inside [start,end).
    Home values and rent are scored on the change over the h months; stock returns on the return of month h itself (Table 10)."""
    origins=[i for i in range(max(start,settings.lookback),end-h+1)]
    out={k:(np.array([]),np.array([])) for k in TARGETS}
    if not origins:return out
    with torch.no_grad():
        hist=np.stack([a[i-settings.lookback:i] for i in origins]).astype(np.float64);pred=[]
        for _ in range(h):
            present=np.isfinite(hist);inp=np.concatenate((np.where(present,(hist-mean)/sd,0),present.astype(hist.dtype)),axis=2)
            step=net(tensor_for(net,inp)).numpy().astype(np.float64)*sd[:5]+mean[:5]
            step=np.where(np.isfinite(step)&(step>-1),step,np.nan);pred.append(step)
            nextrow=np.concatenate((step,hist[:,-1,5:]),axis=1)  # extra inputs keep their last known value; marked missing they would look unlike training
            hist=np.concatenate((hist[:,1:,:],nextrow[:,None,:]),axis=1)
    predicted=np.prod(1+np.stack(pred,axis=1),axis=1)-1
    actual=np.prod(1+np.stack([a[i:i+h,:5] for i in origins]),axis=1)-1
    reference=(1+base)**h-1
    predicted[:,2]=pred[-1][:,2];actual[:,2]=np.array([a[i+h-1,2] for i in origins]);reference=reference.copy();reference[2]=base[2]
    for j,k in enumerate(TARGETS):
        mask=np.isfinite(actual[:,j])&np.isfinite(predicted[:,j])&np.isfinite(reference[j])
        out[k]=(errors(predicted[mask,j],actual[mask,j],j),errors(np.full(int(mask.sum()),reference[j]),actual[mask,j],j))
    return out

def holdout_errors(net,a,settings,mean,sd,va):
    """One-step holdout error per target (level MAPE for housing, return points for stock)."""
    pred=predict_rows(net,a,settings.lookback,mean,sd);out={}
    for j,k in enumerate(TARGETS):
        v=a[va:,j];p=pred[va:,j];mask=np.isfinite(v)&np.isfinite(p)
        out[k]=float(errors(p[mask],v[mask],j).mean()) if mask.any() else None
    return out

def input_tests(net,a,months,features,settings,mean,sd,tr,va,published):
    """Tests for the extra inputs chosen for training: each must have data in the holdout months and in today's data (publication feeds it to the model), and its effect is measured by hiding it in the holdout."""
    extra=list(features[5:])
    if not extra:return {'inputs':[],'passed':True,'note':'Trained on the five market series only.'}
    now={}
    for r in published:now.setdefault(r['source'],set()).add(r['month'])
    for k,bases in DERIVED.items():
        if all(now.get(b) for b in bases):now[k]=set.intersection(*(now[b] for b in bases)) if k=='payment_burden' else set(now[bases[0]])
    full=holdout_errors(net,a,settings,mean,sd,va);rows=[]
    for j,k in enumerate(extra,start=5):
        held=np.isfinite(a[va:,j]).sum();hidden=a.copy();hidden[va:,j]=np.nan
        without=holdout_errors(net,hidden,settings,mean,sd,va)
        effect={t:(None if full[t] is None or without[t] is None else without[t]-full[t]) for t in TARGETS}
        rows.append({'input':k,'holdout_months_with_data':int(held),'holdout_months':len(a)-va,'available_now':bool(now.get(k)),'latest_now':max(now[k]) if now.get(k) else None,
                     'error_without_it_minus_with_it':effect,'passed':bool(held) and bool(now.get(k))})
    passed=all(r['passed'] for r in rows)
    return {'inputs':rows,'passed':passed,'holdout_error_with_all_inputs':full,
            'note':'Positive numbers mean the holdout error gets worse when the input is hidden, so the input helps. An input fails when it has no data in the holdout months or is not in the current data.'}

def range_coverage(net,a,settings,mean,sd,base,start,key,record,horizon=12):
    """FR-RES-09 / Table 10, Forecast range: how often the real value landed inside the published likely range on the held-out months.
    The range is the chosen method's 90th-percentile one-month miss, widened with the square root of the months ahead (as published), so
    about 90% of real values should fall inside it. Every origin in the held-out months and every step up to the acceptance horizon is counted."""
    method=record.get('method');q=record.get('lstm_residual_quantile' if method=='lstm' else 'baseline_residual_quantile')
    if method not in ('lstm','statistical') or q is None or not math.isfinite(q):return None
    j=TARGETS.index(key);inside=total=0
    origins=[i for i in range(max(start,settings.lookback),len(a))]
    if not origins:return None
    with torch.no_grad():
        hist=np.stack([a[i-settings.lookback:i] for i in origins]).astype(np.float64);steps=[]
        for _ in range(horizon):
            present=np.isfinite(hist);inp=np.concatenate((np.where(present,(hist-mean)/sd,0),present.astype(hist.dtype)),axis=2)
            step=net(tensor_for(net,inp)).numpy().astype(np.float64)*sd[:5]+mean[:5]
            step=np.where(np.isfinite(step)&(step>-1),step,np.nan);steps.append(step)
            hist=np.concatenate((hist[:,1:,:],np.concatenate((step,hist[:,-1,5:]),axis=1)[:,None,:]),axis=1)
    for n,i in enumerate(origins):
        pred=1.;actual=1.
        for h in range(1,horizon+1):
            if i+h-1>=len(a):break
            change=steps[h-1][n,j] if method=='lstm' else base[j];real=a[i+h-1,j]
            if not (np.isfinite(change) and np.isfinite(real)):break
            width=q/100*(1 if key=='stock' else math.sqrt(h))
            if key=='stock':ok=abs(real-change)<=width
            else:
                pred*=1+change;actual*=1+real;ok=abs(actual/pred-1)<=width
            inside+=bool(ok);total+=1
    if not total:return None
    return {'inside':inside,'checked':total,'share':inside/total,'target':0.9,'horizon_months':horizon,
            'note':'Share of held-out months whose real value fell inside the published likely range (about 90% is expected).'}

def horizon_results(net,a,settings,mean,sd,base,val_end,key,rules,method):
    """Table 10 Forecast limit row: the qualifying method's held-out error at each tested horizon, and how far its support reaches."""
    from marketmirror.forecasting.test_settings import HORIZONS
    rows=[];supported=0;broken=False
    for h in HORIZONS:
        held=recursive_errors(net,a,settings,mean,sd,base,val_end,len(a),h)[key]
        lstm=float(np.mean(held[0])) if len(held[0]) else None;stat=float(np.mean(held[1])) if len(held[1]) else None
        limit=rules.effective_limit(key,h);chosen=lstm if method=='lstm' else stat
        tested=chosen is not None
        passed=bool(tested and chosen<=limit*rules.tolerance_factor and (method!='lstm' or rules.beats(lstm,stat)))
        if passed and not broken:supported=h
        else:broken=True
        rows.append({'horizon_months':h,'origins':int(len(held[0])),'lstm_error':lstm,'baseline_error':stat,'limit':limit,'setting_limit':rules.limit(key,h),'tested':tested,'passed':passed})
    return rows,supported

def score(net,a,settings,mean,sd,train_end,val_end,series,legacy=False,test=None):
    """Table 10: each series is judged on held-out months. Beating the baseline is the main test; the LSTM is used only when it beats the
    baseline (or is within the margin, if that option is on) and is within the 12-month limit. Otherwise the baseline is used if it is within
    the limit; otherwise the forecast is unavailable (FR-MISS-02). The supported period is the longest horizon that passes with every shorter one."""
    rules=test or TestSettings();tol=rules.tolerance/100
    pred=predict_rows(net,a,settings.lookback,mean,sd);base=baseline(a,train_end);results={}
    for j,key in enumerate(TARGETS):
        actual=a[:,j];val=(np.arange(len(a))>=train_end)&(np.arange(len(a))<val_end)&np.isfinite(actual)&np.isfinite(pred[:,j]);test=(np.arange(len(a))>=val_end)&np.isfinite(actual)&np.isfinite(pred[:,j]);fit=np.isfinite(actual[(0 if legacy else settings.lookback):train_end]).sum()
        def avg(values):return float(np.mean(values)) if len(values) else None
        ve=errors(pred[val,j],actual[val],j);vb=errors(base[j],actual[val],j);te=errors(pred[test,j],actual[test],j);tb=errors(base[j],actual[test],j)
        record={'lstm_validation':avg(ve),'baseline_validation':avg(vb),'lstm_error':avg(te),'baseline_error':avg(tb),'test_months':int(test.sum()),'validation_months':int(val.sum()),'training_targets':int(fit),'verified_months':len(series[key]),'method':'none','reason':'Insufficient verified data','error_limit':None,'residual_quantile':None,'lstm_eligible':False,'baseline_eligible':False,'supported_months':0,'horizons':[],'qualify_rule':rules.rule_text()}
        if fit>=24 and val.sum()>=12 and test.sum()>=12 and len(series[key])>=MINIMUM_MONTHS.get(key,48) and np.isfinite(base[j]):
            horizon,setting_limit=rules.acceptance(key);limit=rules.effective_limit(key,horizon);looser=rules.looser_than_report(key,horizon)
            record.update(error_limit=limit,setting_limit=setting_limit,report_limit=rules.report_limit(key,horizon),error_allowance=round(limit*(1+tol),6),horizon_months=horizon,tolerance=rules.tolerance,report_standard=not looser and rules.tolerance==0)
            held=recursive_errors(net,a,settings,mean,sd,base,val_end,len(a),horizon)[key];checked=recursive_errors(net,a,settings,mean,sd,base,train_end,val_end,horizon)[key]
            record.update(lstm_error=avg(held[0]),baseline_error=avg(held[1]),lstm_validation=avg(checked[0]),baseline_validation=avg(checked[1]),test_origins=int(len(held[0])))
            lstm_ok=len(series[key])>=120 if key.startswith('home') else True
            enough=len(held[0])>=1 and record['lstm_error'] is not None and record['baseline_error'] is not None
            record.update(lstm_residual_quantile=float(np.quantile(ve,.9)),baseline_residual_quantile=float(np.quantile(vb,.9)))
            lstm_in_limit=within(record['lstm_error'],limit,tol);beats=rules.beats(record['lstm_error'],record['baseline_error'])
            record.update(lstm_eligible=bool(enough and lstm_ok and lstm_in_limit and beats),baseline_eligible=bool(enough and within(record['baseline_error'],limit,tol)),
                          lstm_meets_setting=bool(enough and lstm_ok and within(record['lstm_error'],setting_limit,tol) and beats))
            unit='points' if key=='stock' else '%'
            if record['lstm_eligible']:record.update(method='lstm',reason=f'LSTM {horizon}-month error {record["lstm_error"]:.2f} is within the {limit:g} {unit} limit and {rules.rule_text()} ({record["baseline_error"]:.2f})',residual_quantile=record['lstm_residual_quantile'])
            elif record['baseline_eligible']:
                why='it meets your setting but not the standard limits' if record['lstm_meets_setting'] else (f'its error {record["lstm_error"]:.2f} is not {rules.rule_text()} ({record["baseline_error"]:.2f})' if not beats else f'its error {record["lstm_error"]:.2f} is over the {limit:g} {unit} limit')
                record.update(method='statistical',reason=f'Baseline in use, not the Prediction Engine: the LSTM did not qualify because {why}; the baseline {horizon}-month error {record["baseline_error"]:.2f} is within the {limit:g} {unit} limit',residual_quantile=record['baseline_residual_quantile'])
            else:record['reason']=f'Unavailable: neither method met the {limit:g} {unit} limit on {horizon}-month-ahead held-out forecasts (LSTM {record["lstm_error"]:.2f}, baseline {record["baseline_error"]:.2f})'
            if record['method']!='none':
                record['horizons'],record['supported_months']=horizon_results(net,a,settings,mean,sd,base,val_end,key,rules,record['method'])
        results[key]=record
    return results,base

def horizon_diagnostics(net,a,settings,mean,sd,tr,va,horizons=(1,3,6,12)):
    """Rolling-origin recursive errors on the holdout; all intermediate actuals hidden."""
    base=baseline(a,tr);out={}
    with torch.no_grad():
        for h in horizons:
            origins=list(range(max(va,settings.lookback),len(a)-h+1));results={}
            if not origins:
                out[str(h)]={'origins':0,'series':{}};continue
            hist=np.stack([a[i-settings.lookback:i] for i in origins]);pred=[]
            for _ in range(h):
                present=np.isfinite(hist);inp=np.concatenate((np.where(present,(hist-mean)/sd,0),present.astype(hist.dtype)),axis=2)
                step=net(tensor_for(net,inp)).numpy()*sd[:5]+mean[:5]
                step=np.where(np.isfinite(step)&(step>-1),step,np.nan);pred.append(step)
                nextrow=np.concatenate((step,hist[:,-1,5:]),axis=1)  # extra inputs keep their last known value; marked missing they would look unlike training
                hist=np.concatenate((hist[:,1:,:],nextrow[:,None,:]),axis=1)
            predicted=np.prod(1+np.stack(pred,axis=1),axis=1)-1
            actual=np.prod(1+np.stack([a[i:i+h,:5] for i in origins]),axis=1)-1
            reference=(1+base)**h-1
            for j,k in enumerate(TARGETS):
                verified=np.isfinite(actual[:,j]);mask=verified&np.isfinite(predicted[:,j])&np.isfinite(reference[j]);n=int(mask.sum())
                results[k]={'verified_origins':int(verified.sum()),'compared_origins':n,'invalid_model_origins':int((verified&~np.isfinite(predicted[:,j])).sum()),'lstm':float(errors(predicted[mask,j],actual[mask,j],j).mean()) if n else None,'statistical':float(errors(reference[j],actual[mask,j],j).mean()) if n else None,'unit':'cumulative return error in percentage points' if j==2 else 'cumulative level MAPE (%)'}
            out[str(h)]={'origins':len(origins),'series':results}
    return out

def generate(net,months,a,series,settings,mean,sd,methods,base,version,horizon=120):
    rows=[];generated=datetime.now(timezone.utc).replace(tzinfo=None);idx={m:i for i,m in enumerate(months)}
    for j,key in enumerate(TARGETS):
        method=methods[key]['method']
        if method=='none' or not series[key]:continue
        anchor=max(series[key]);i=idx[anchor];level=series[key][anchor];history=[r.copy() for r in a[max(0,i-settings.lookback+1):i+1]]
        if len(history)<settings.lookback:continue
        for h in range(1,horizon+1):
            raw=np.asarray(history[-settings.lookback:]);present=np.isfinite(raw);x=np.concatenate((np.where(present,(raw-mean)/sd,0),present.astype(raw.dtype)),axis=1)
            with torch.no_grad():p=net(tensor_for(net,x[None])).numpy()[0]*sd[:5]+mean[:5]
            chosen=np.array([p[k] if methods[t]['method']=='lstm' else base[k] if methods[t]['method']=='statistical' else np.nan for k,t in enumerate(TARGETS)])
            chosen=np.where(np.isfinite(chosen)&(chosen>-1),chosen,np.nan);change=float(chosen[j]);history.append(np.concatenate((chosen,np.asarray(history[-1])[5:])).astype(a.dtype))
            if not math.isfinite(change):break
            level=change if key=='stock' else level*(1+change)
            if not math.isfinite(level) or (key!='stock' and level<=0):break
            # One-step residual-based uncertainty illustration; not a calibrated 120-month interval.
            width=methods[key]['residual_quantile']/100*math.sqrt(h)
            low=max(-.999,level-width) if key=='stock' else max(0.,level*(1-width));high=level+width if key=='stock' else level*(1+width)
            rows.append(dict(model_id=version,series=key,region='US' if key=='stock' else CITY,month=str(pd.Period(anchor,'M')+h),generated_at=generated,as_of=anchor,method=method,value=float(level),low=float(low),high=float(high)))
    return rows

def all_forecasts(net,months,a,series,settings,mean,sd,methods,base,version):
    out=[]
    for method,tag in [('lstm','lstm'),('statistical','baseline')]:
        selection={k:{**v,'method':method if v[tag+'_eligible'] else 'none','residual_quantile':v[tag+'_residual_quantile']} for k,v in methods.items()}
        out.extend(generate(net,months,a,series,settings,mean,sd,selection,base,version))
    return out

def downturn_window(a,lookback,validation_end):
    # Stress window is selected by actual housing decline and verified coverage only, never by the model's test errors.
    eligible=[]
    for i in range(max(lookback+36,60),validation_end-11):
        window=a[i:i+12,0]
        if not np.isfinite(window).all() or np.prod(1+window)>=1:continue
        fit_end=i-12
        counts=[(int(np.isfinite(a[lookback:fit_end,j]).sum()),int(np.isfinite(a[fit_end:i,j]).sum()),int(np.isfinite(a[i:i+12,j]).sum())) for j in range(5)]
        covered=sum(f>=24 and v>=6 and t>=6 for f,v,t in counts)
        if counts[0][0]>=24 and counts[0][1]>=6:eligible.append((-covered,float(np.prod(1+window)),i))
    return min(eligible)[2] if eligible else None

PAST_PERIODS=4  # earlier test periods refit during testing (Table 10 Held-out period: independent testing covers multiple historical periods)
PERIOD_MONTHS=24


def past_periods(a,months,settings,epochs,progress,validation_end,seed=None,test=None,count=PAST_PERIODS,formula=False):
    """The same settings refit on earlier stretches, each using only the data before its test period, then scored like the holdout
    (each forecast's acceptance horizon, LSTM against its baseline). One test window can be luck; several show whether the setup really works.
    Evidence only: which method a forecast uses is still decided on the holdout by the Table 10 rules."""
    test=test or TestSettings();seed=resolve_seed(seed);out=[]
    starts=[validation_end-PERIOD_MONTHS*k for k in range(1,count*2+1)]
    usable=[c for c in starts if c-PERIOD_MONTHS-settings.lookback>=24]
    for n,c in enumerate(sorted(usable[:count]),1):
        progress(f'Testing 3/5: past period {n} of {min(count,len(usable))} ({months[c]} to {months[c+PERIOD_MONTHS-1]})')
        global _REFIT
        if not formula:_REFIT=lambda m,n=n:_refit_line(progress,n,min(count,len(usable)),m)  # display only (not hashed)
        net,mean,sd,_=fit_model(a[:c],settings,epochs,c-PERIOD_MONTHS,c,seed=seed,progress=(lambda m,n=n:_twin_line(progress,n,m)) if formula else (lambda _:None),formula=formula,quiet=formula)
        if not formula:_REFIT=None  # display only (not hashed)
        base=baseline(a,c-PERIOD_MONTHS);series={}
        for j,key in enumerate(TARGETS):
            horizon,_=test.acceptance(key)
            lstm,stat=recursive_errors(net,a[:c+PERIOD_MONTHS],settings,mean,sd,base,c,c+PERIOD_MONTHS,horizon)[key]
            series[key]={'horizon_months':horizon,'origins':int(len(lstm)),'lstm':float(lstm.mean()) if len(lstm) else None,'baseline':float(stat.mean()) if len(stat) else None,
                         'lstm_better':bool(len(lstm) and len(stat) and test.beats(float(lstm.mean()),float(stat.mean()),ties=formula)),'limit':test.effective_limit(key,horizon)}
        out.append({'first':months[c],'last':months[c+PERIOD_MONTHS-1],'fit_through':months[c-PERIOD_MONTHS-1],'series':series})
        if not formula:progress('TestPeriod '+json.dumps(dict(out[-1],number=n,of=min(count,len(usable)))))  # display only (not hashed)
        else:progress('TwinPeriod '+json.dumps({'kind':'earlier','first':out[-1]['first'],'last':out[-1]['last'],'number':n,'of':min(count,len(usable)),'series':{k:{'hybrid':v['lstm'],'passed':_twin_passes(v['lstm'],v['baseline'],v['limit'],test)} for k,v in series.items()}}))  # display only (not hashed)
    return {'seed':seed,'periods':out,'beaten':{k:f"{sum(p['series'][k]['lstm_better'] for p in out)} of {sum(p['series'][k]['origins']>0 for p in out)}" for k in TARGETS}}


def downturn_test(a,series,months,settings,epochs,progress,validation_end=None,seed=None,test=None,formula=False):
    test=test or TestSettings()
    if validation_end is None:_,validation_end=split(a,settings.lookback)
    i=downturn_window(a,settings.lookback,validation_end)
    if i is None:return None
    fit_end=i-12
    # Separate refit uses ONLY pre-downturn data; same configured budget and policy.
    seed=resolve_seed(seed);progress(f"Downturn refit seed: {seed}")
    def refit_progress(message):
        # Report the refit every 100 epochs so the progress bar keeps moving during testing step 3.
        found=re.match(r'Epoch (\d+)/(\d+):',message)
        if found and int(found.group(1))%100==0:progress(f'Testing 3/5: downturn refit epoch {found.group(1)} of {found.group(2)}')
        _refit_line(progress,'downturn',None,message)  # display only (not hashed)
    net,mean,sd,_=fit_model(a[:i],settings,epochs,fit_end,i,seed=seed,progress=(lambda m:_twin_line(progress,'downturn',m)) if formula else refit_progress,formula=formula,quiet=formula)
    base=baseline(a,fit_end);result={}
    for j,key in enumerate(TARGETS):
        horizon,_=test.acceptance(key);window=a[:i+12]
        lstm,stat=recursive_errors(net,window,settings,mean,sd,base,i,i+12,horizon)[key]
        count=int(np.isfinite(a[i:i+12,j]).sum());fit=int(np.isfinite(a[settings.lookback:fit_end,j]).sum());val=int(np.isfinite(a[fit_end:i,j]).sum());ok=fit>=24 and val>=6 and count>=6 and len(lstm)>0
        result[key]={'months':count,'fit_months':fit,'validation_months':val,'horizon_months':horizon,'lstm':float(lstm.mean()) if ok else None,'statistical':float(stat.mean()) if ok and len(stat) else None,'coverage_passed':ok}
    progress('Independent downturn test: '+months[i]+' through '+months[i+11]);return {'seed':seed,'first':months[i],'last':months[i+11],'fit_through':months[fit_end-1],'validation_through':months[i-1],'series':result}

def period_passed(name,lstm,base,limit,test):
    """One test period under Table 10: the LSTM within the limit and better than the baseline (or within the margin when it is on);
    the baseline within the limit."""
    if limit is None:return False
    if name=='lstm':return lstm is not None and base is not None and lstm<=limit and test.beats(lstm,base)
    return base is not None and base<=limit

def qualify(methods,downturn,test=None,periods=None):
    """NFR-MOD-03: a forecast method must pass in every test period, not only on average. The method chosen on the newest held-out months
    must also pass each earlier test period with data for its series and, for home values, the independent housing downturn (missing downturn
    evidence is not a pass). An LSTM that fails falls back to the baseline only if the baseline passes every period too; otherwise the forecast
    is unavailable. Each record keeps every period's errors and result."""
    test=test or TestSettings()
    for key,record in methods.items():
        if record.get('method','none')=='none':continue
        limit=record.get('error_limit');checks=[];missing=None
        if key.startswith('home'):
            if not downturn:missing='no qualifying independent 12-month housing downturn in verified history'
            else:
                d=downturn['series'][key]
                if not d.get('coverage_passed'):missing=f'insufficient downturn coverage: fit {d.get("fit_months")}, validation {d.get("validation_months")}, test {d["months"]} months'
                else:checks.append({'period':f'housing downturn {downturn.get("first","(dates not saved)")} to {downturn.get("last","")}'.strip(),'downturn':True,'lstm':d.get('lstm'),'baseline':d.get('statistical')})
        for p in (periods or {}).get('periods',[]):
            s=(p.get('series') or {}).get(key) or {}
            if s.get('origins'):checks.append({'period':f'earlier period {p["first"]} to {p["last"]}','downturn':False,'lstm':s.get('lstm'),'baseline':s.get('baseline')})
        for c in checks:
            c.update(limit=limit,lstm_passed=period_passed('lstm',c['lstm'],c['baseline'],limit,test),baseline_passed=period_passed('statistical',c['lstm'],c['baseline'],limit,test))
        record['period_checks']=checks
        if missing:
            record.update(method='none',reason=missing+'; missing evidence is not a pass');continue
        unit='points' if key=='stock' else '%'
        def failed(name):return [c['period'] for c in checks if not c['lstm_passed' if name=='lstm' else 'baseline_passed']]
        lstm_failed=failed('lstm') if record['method']=='lstm' else None
        if record['method']=='lstm' and not lstm_failed:
            record['reason']+=f'; passed all {len(checks)} other test periods' if checks else '';continue
        base_failed=failed('statistical')
        if record.get('baseline_eligible') and not base_failed:
            why=f'the LSTM failed {", ".join(lstm_failed)}' if lstm_failed else 'the baseline was already in use'
            if record['method']=='lstm':
                record.update(method='statistical',residual_quantile=record.get('baseline_residual_quantile'),reason=f'Baseline in use: {why}; the baseline met the {limit:g} {unit} limit in every test period')
            else:record['reason']+=f'; the baseline met the limit in all {len(checks)} other test periods' if checks else ''
            continue
        parts=([f'the LSTM failed {", ".join(lstm_failed)}'] if lstm_failed else [])+([f'the baseline failed {", ".join(base_failed)}'] if base_failed else [] if record.get('baseline_eligible') else ['the baseline was not within the limit on the newest months'])
        record.update(method='none',reason='Unavailable: '+'; '.join(parts)+' (NFR-MOD-03: a method must pass in every test period)')
    return methods

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def train_candidate(repo,epochs=1000,optional=(),settings=None,progress=print,stop_requested=None,seed=None):
    """Train a new candidate on a copy of the verified data; the approved model stays in use (NFR-MOD-05)."""
    settings=replace(settings or TrainingSettings(),bias_init=0.)
    from marketmirror.data import indicators as _ind;_ind.install(repo)  # series an administrator added
    _,rows=repo.snapshot();months,a,series,features=prepare(rows,optional);tr,va=split(a,settings.lookback)
    if features[5:]:progress('Extra inputs: '+', '.join(features[5:])+' (a model trained with different inputs is a different model)')
    version=uuid.uuid4().hex;started=datetime.now(timezone.utc);folder=ROOT/'runtime'/'models'/ (started.strftime('%Y-%m-%d_%H-%M-%S_UTC')+'_'+version);folder.mkdir(parents=True,exist_ok=False)
    progress('Training five-output candidate '+version[:8]+'; no historical estimates are training targets.')
    seed=new_seed() if seed is None else int(seed);progress(f'Training seed: {seed}')
    diag={};twin=start_twin(a[:va],settings,epochs,tr,va,seed,progress,stop_requested,months)
    try:
        net,mean,sd,best=fit_model(a[:va],settings,epochs,tr,va,seed=seed,progress=progress,stop_requested=stop_requested,checkpoint_folder=folder/'checkpoints',diagnostics=diag,months=months)
    except Exception as exc:
        if not (stop_requested and stop_requested()):twin['thread'].join()
        if isinstance(exc,Suspended):
            _discard(folder);raise  # the restarted job makes its own folder; the retrainings carry on from their saved state
        write_report(folder,'TrainingSummary.txt',{'error':f'{type(exc).__name__}: {exc}','settings':str(settings),'data':split_report(a,months,features,settings.lookback,tr,va)});raise
    twin['thread'].join()
    if str(twin.get('error') or '').startswith('Suspended') and suspending():
        _discard(folder);raise Suspended('Saved for the server restart; the training carries on after the restart')  # the twin stopped to save: keep both together
    if stop_requested and stop_requested():
        _discard(folder);raise Canceled('Training canceled. The partial model and its checkpoints were deleted; no candidate was saved and no test will run.')
    if not diag['history']:
        write_report(folder,'TrainingSummary.txt',{'incomplete':True,**diag});raise ValueError('Training stopped before any new epoch completed')
    history=diag.pop('history');diag.update(started_at=started.isoformat(),finished_at=datetime.now(timezone.utc).isoformat(),settings=__import__('dataclasses').asdict(settings),seed=seed,validation=validation_metrics(net,a,settings,mean,sd,tr,va),data=split_report(a,months,features,settings.lookback,tr,va),notice='No holdout metrics used to fit or rank checkpoints.')
    write_report(folder,'TrainingSummary.txt',diag)
    with (folder/'TrainingEpochs.csv').open('w',newline='',encoding='utf8') as f:
        writer=csv.DictWriter(f,fieldnames=list(history[0]));writer.writeheader();writer.writerows(history)
    methods={k:{'lstm_error':None,'baseline_error':None,'method':'none','reason':'Awaiting independent testing','lstm_validation':v['lstm'],'baseline_validation':v['statistical']} for k,v in diag['validation'].items()};predictions=[]
    from dataclasses import asdict
    frozen=folder/'training-data.json';weights=folder/'weights.pt';frozen.write_text(json.dumps({'months':months,'series':series,'features':list(features),'settings':asdict(settings),'epochs':epochs,'seed':seed,'split':[tr,va]},allow_nan=False),encoding='utf8');torch.save(net.state_dict(),weights)
    save_twin(folder,twin,diag,progress)
    meta={'protocol':'five-v1','baseline_policy':BASELINE_POLICY,'diagnostic_version':4,'output_head':settings.output_head,'precision':'float64','training_summary':{k:v for k,v in diag.items() if k!='data'},'evaluation_policy':{'test_months':months[va:]},'features':list(features),'first_month':months[0],'last_month':months[-1],'train_through':months[tr-1],'validation_through':months[va-1],'started_at':started.isoformat(),'trained_at':datetime.now(timezone.utc).isoformat(),'data_coverage':{k:{'first':min(v) if v else None,'last':max(v) if v else None,'verified_months':len(v)} for k,v in series.items()},'training_data_path':str(frozen.relative_to(ROOT)),'best_epoch':best,'epochs':epochs,'total_epochs':diag.get('epochs_completed',epochs),'continued_from':None,'seed':seed,'learning_rate':settings.learning_rate,'hidden':settings.hidden,'layers':settings.layers,'lookback':settings.lookback,'mean':mean.tolist(),'sd':sd.tolist(),'methods':methods,'admin_tested':False,'eligible':False,'reason':'Five-output candidate saved; independent testing and approval required.','artifact_sha256':sha(weights),'training_data_sha256':sha(frozen),'range_note':'Illustrative one-step residual ranges, widened by square root of horizon; not calibrated ten-year prediction intervals.'}
    (folder/'metadata.json').write_text(json.dumps(meta,indent=2,allow_nan=False),encoding='utf8')
    if stop_requested and stop_requested():
        _discard(folder);raise Canceled('Training canceled. The partial model and its checkpoints were deleted; no candidate was saved and no test will run.')
    with repo.engine.begin() as c:
        # Every completed candidate is independently retained until explicitly archived.
        model_store.add(c,version,'candidate',str(weights.relative_to(ROOT)),meta)
        if predictions:create.add_series_forecasts(c,predictions)
    progress('Candidate '+version+' saved. Independent testing required.');return version

def start_twin(a,settings,epochs,train_end,validation_end,seed,progress,stop_requested,months):
    """The hybrid twin starts training at the same moment as the model, in its own thread: same data, settings, epochs, seed and starting
    weights and biases. Its epochs go to the log as TwinEpoch lines so the Train page draws both. Its own failure never stops the model."""
    import threading
    box={'net':None,'error':None,'diag':{},'log':[]}
    def report(message):
        found=re.match(r'Epoch (\d+)/(\d+): training loss ([^;]+); validation loss ([^;]+)(?:; alpha ([0-9.eE+-]+))?',message)
        if found:
            n=int(found.group(1));box['log'].append([n,'training',float(found.group(3)),float(found.group(4)),float(found.group(5)) if found.group(5) else None])
            progress('TwinEpoch '+json.dumps({'series':'twin','n':n,'stage':'training','epoch':n,'train':float(found.group(3)),'check':float(found.group(4)),'alpha':float(found.group(5)) if found.group(5) else None}))
        elif message.startswith(('Starting new model','Stopped after','Completed all epochs','Administrator requested stop','Start ')):progress('Hybrid twin: '+message)
    def work():
        try:box['net'],box['mean'],box['sd'],box['best']=fit_model(a,settings,epochs,train_end,validation_end,seed=seed,progress=report,stop_requested=stop_requested,diagnostics=box['diag'],months=months,formula=True,quiet=True)
        except Exception as exc:box['error']=f'{type(exc).__name__}: {exc}'
    progress('Hybrid twin: training at the same time, from the same seed and starting weights')
    box['thread']=threading.Thread(target=work,name='hybrid-twin',daemon=True);box['thread'].start()
    return box


def save_twin(folder,twin,diag,progress):
    """The twin's weights and how it trained, kept with the model. It is never published."""
    if twin['error'] or twin['net'] is None:
        progress('Hybrid twin not trained: '+str(twin['error'] or 'no result')+'. The model is not affected.');return
    torch.save(twin['net'].state_dict(),folder/'twin-weights.pt')
    d=twin['diag'];same=d.get('initial_parameter_sha256')==diag.get('initial_parameter_sha256')
    summary={'same_starting_weights':same,'initial_parameter_sha256':d.get('initial_parameter_sha256'),'best_epoch':d.get('best_epoch'),'best_validation_loss':d.get('best_validation_loss'),
             'epochs_completed':d.get('epochs_completed'),'stop_reason':d.get('stop_reason'),'training':{'twin':twin['log']}}
    (folder/'twin-training.json').write_text(json.dumps(summary,allow_nan=False,default=lambda v:None),encoding='utf8')
    progress('Hybrid twin trained: '+('same starting weights and biases as the model' if same else 'starting weights differ from the model')+f"; chosen epoch {d.get('best_epoch')}")


def compatibility_check(series,methods,stored,published):
    available={k for k,v in methods.items() if v['method']!='none' and sum(r['series']==k and r['method']==v['method'] for r in stored)>=12}
    compatible=False;compatibility_details={}
    if {'rent','stock'}<=available and available.intersection(('home','home_lower','home_upper')):
        from marketmirror.finance.simulation import simulate
        from marketmirror.data.estimates import inflation_rate,inflation_value
        cpi={r['month']:r['value'] for r in published if r['source']=='cpi' and r['region']=='US'};rates={r['month']:r['value'] for r in published if r['source']=='rate30' and r['region']=='US'}
        for home in ('home','home_lower','home_upper'):
            if home not in available:continue
            maps={k:dict(series[k])|{r['month']:r['value'] for r in stored if r['series']==k and r['method']==methods[k]['method'] and r['month'] not in series[k]} for k in (home,'rent','stock')}
            anchor=max(max(series[k]) for k in (home,'rent','stock'));dates=pd.period_range(anchor,periods=13,freq='M').astype(str)
            try:
                rate=rates[max(m for m in rates if m<=anchor)];inflation=inflation_rate(cpi);rows=[dict(month=m,home=maps[home][m],rent=maps['rent'][m],stock=maps['stock'][m],cpi=inflation_value(cpi,m,inflation),rate=rate) for m in dates]
                ok=all(r['cpi'] is not None for r in rows) and math.isfinite(simulate(rows,rows[0]['home']*.3)['final']['buy']);compatible|=ok;compatibility_details[home]='Pass' if ok else 'Missing CPI or nonfinite result'
            except (ValueError,KeyError,TypeError,OverflowError) as exc:compatibility_details[home]=f'{type(exc).__name__}: {exc}'
    return available,compatible,compatibility_details

def first_test_of(meta,stored):
    """On first independent test, replay a separately loaded copy of the exact frozen weights. On later tests, also compare against the immutable stored forecast rows."""
    return meta.get('diagnostic_version',0)>=3 and not meta.get('admin_tested') and not stored


def lstm_count(methods):
    return sum(1 for v in (methods or {}).values() if v.get('method')=='lstm')


def chart_lines(net,a,settings,mean,sd,va,months,progress):
    """For the Test page's live chart only: each output's held-out months, the actual values and the model's one-month predictions, one line per output.
    It reads the same frozen weights and changes nothing that is scored."""
    try:
        pred=predict_rows(net,a,settings.lookback,mean,sd)
        for j,key in enumerate(TARGETS):
            keep=[i for i in range(va,len(a)) if np.isfinite(a[i,j]) and np.isfinite(pred[i,j])]
            if not keep:continue
            progress('Chart '+json.dumps({'step':1,'series':key,'months':[str(months[i]) for i in keep],'actual':[round(float(a[i,j]),6) for i in keep],'predicted':[round(float(pred[i,j]),6) for i in keep]},allow_nan=False))
    except Exception as exc:
        progress(f'Chart unavailable: {type(exc).__name__}')


def official_checks(repo,version,net,months,a,series,features,settings,mean,sd,tr,va,epochs,weights,meta,stored,first_test,test,stage,progress):
    """The five official testing steps (Table 10, NFR-MOD-03) on one exact set of frozen weights."""
    stage('Testing 1/5: scoring verified holdout observations and baselines')
    methods,base=score(net,a,settings,mean,sd,tr,va,series,legacy=meta.get('diagnostic_version',0)<3,test=test)
    progress('TestScores '+json.dumps({k:{f:methods[k].get(f) for f in ('lstm_error','baseline_error','error_limit','error_allowance','method')} for k in methods},default=str))  # display only (not hashed)
    chart_lines(net,a,settings,mean,sd,va,months,progress)
    stage('Testing 2/5: generating and reproducing frozen forecasts')
    expected=all_forecasts(net,months,a,series,settings,mean,sd,methods,base,version)
    if first_test:
        replay=restore_net(len(features),settings,torch.load(weights,map_location='cpu',weights_only=True))
        stored=all_forecasts(replay,months,a,series,settings,mean,sd,methods,base,version)
    actual={(r['series'],r['month'],r['method']):r for r in stored}
    reproduced=bool(expected) and len(expected)==len(actual) and all((r['series'],r['month'],r['method']) in actual and all(math.isclose(r[k],actual[(r['series'],r['month'],r['method'])][k],rel_tol=1e-6,abs_tol=1e-7) for k in ('value','low','high')) for r in expected)
    stage('Testing 3/5: independent downturn and earlier test periods (each must pass)')
    downturn=downturn_test(a,series,months,settings,epochs,progress,validation_end=va,seed=(meta.get('downturn_evaluation') or {}).get('seed'),test=test)
    progress('TestDownturn '+json.dumps({'first':(downturn or {}).get('first'),'last':(downturn or {}).get('last'),'series':{k:{f:v.get(f) for f in ('lstm','statistical','coverage_passed')} for k,v in ((downturn or {}).get('series') or {}).items()}},default=str))  # display only (not hashed)
    periods=past_periods(a,months,settings,epochs,progress,va,seed=(meta.get('past_periods') or {}).get('seed'),test=test)
    before={k:v.get('method') for k,v in methods.items()}
    qualify(methods,downturn,test,periods)
    for k in TARGETS:
        if methods[k]['method']!=before[k] and methods[k]['method']!='none':
            methods[k]['horizons'],methods[k]['supported_months']=horizon_results(net,a,settings,mean,sd,base,va,k,test,methods[k]['method'])
        elif methods[k]['method']=='none':methods[k]['supported_months']=0
        methods[k]['range_check']=range_coverage(net,a,settings,mean,sd,base,va,k,methods[k])
    progress('TestScores '+json.dumps({k:{f:methods[k].get(f) for f in ('lstm_error','baseline_error','error_limit','error_allowance','method')} for k in methods},default=str))  # display only (not hashed)
    _,published=repo.snapshot()
    stage('Testing 4/5: current data and output compatibility')
    available,compatible,compatibility_details=compatibility_check(series,methods,stored,published)
    for k in TARGETS:
        if k not in available:methods[k]['method']='none'
    inputs=input_tests(net,a,months,features,settings,mean,sd,tr,va,published)
    for r in inputs['inputs']:progress(f"Input {r['input']}: {r['holdout_months_with_data']}/{r['holdout_months']} holdout months with data; {'in' if r['available_now'] else 'NOT in'} today's data")
    eligible=bool(reproduced and inputs['passed'] and any(v['method']!='none' for v in methods.values()))
    stage('Testing 5/5: cumulative diagnostics and saving evidence')
    rent_note=None if any(series['rent'][b]<series['rent'][a] for a,b in zip(sorted(series['rent']),sorted(series['rent'])[12:])) else 'The rent history has no downturn: the rent forecast was never tested in a falling market, and rents could also fall if home values decline at the same time (NFR-MOD-03).'
    write_report(weights.parent,'TestingSummary.txt',{'model':version,'past_periods':periods,'rent_downturn_note':rent_note,'data':split_report(a,months,features,settings.lookback,tr,va),'methods':methods,'downturn':downturn,'downturn_note':'No qualifying earlier downturn window; missing evidence is not a pass' if downturn is None else 'Retrospective chronological refit on pre-downturn data only; configuration may have been selected using later validation data.','reproduction':{'passed':reproduced,'expected_rows':len(expected),'stored_rows':len(stored)},'available_outputs':sorted(available),'compatibility':{'passed':compatible,'details':compatibility_details,'reason':'Each output qualifies separately; complete comparisons require compatible home, rent and stock coverage'},'eligible':eligible,'inputs':inputs,'horizon_diagnostics':horizon_diagnostics(net,a,settings,mean,sd,tr,va),'notice':'One-month errors; forecast ranges are illustrative, not calibrated long-range intervals.'})
    if rent_note:methods['rent']['reason']=(methods['rent'].get('reason') or '')+'. '+rent_note
    return {'methods':methods,'base':base,'stored':stored,'reproduced':reproduced,'downturn':downturn,'past_periods':periods,'compatible':compatible,'compatibility_details':compatibility_details,
            'available':sorted(available),'inputs':inputs,'eligible':eligible,'first_test':first_test}


def _test_candidate(repo,record,progress=print,stop_requested=None,check=False):
    from marketmirror.data import indicators as _ind;_ind.install(repo)  # a model may use a series an administrator added
    def stage(text):
        if stop_requested and stop_requested():raise Canceled('Testing canceled. No score was saved; the model is kept as it was and can be tested again.')
        progress(text)
    version=record['id'];meta=dict(record['metadata_json']);
    if meta.get('baseline_policy')!=BASELINE_POLICY and meta.get('admin_tested'):
        raise ValueError('Previously tested legacy baseline candidate: train a new candidate for the revised baseline; existing artifacts preserved')
    meta['baseline_policy']=BASELINE_POLICY
    folder=(ROOT/'runtime'/'models').resolve();weights=model_path(ROOT,record['artifact']);frozen=model_path(ROOT,meta['training_data_path']) if meta.get('training_data_path') else folder/(version+'-five.json')
    if not weights.is_relative_to(folder) or not frozen.is_relative_to(folder) or sha(weights)!=meta['artifact_sha256'] or sha(frozen)!=meta['training_data_sha256']:raise ValueError('Frozen candidate files do not match recorded checksums')
    data=json.loads(frozen.read_text());rows=[{'source':k,'region':CITY if k in ('home','home_lower','home_upper','rent') else 'US','month':m,'value':v} for k,s in data['series'].items() for m,v in s.items()];months,a,series,features=prepare(rows,data['features'][5:]);settings=TrainingSettings(**data['settings']);tr,va=data.get('split',[int(len(a)*.6),int(len(a)*.8)]);mean=np.asarray(meta['mean'],np.float64);sd=np.asarray(meta['sd'],np.float64)
    torch.set_num_threads(1);net=restore_net(len(features),settings,torch.load(weights,map_location='cpu',weights_only=True));
    if next(net.parameters()).dtype==torch.float32:a=a.astype(np.float32);mean=mean.astype(np.float32);sd=sd.astype(np.float32)
    from marketmirror.forecasting import test_settings as tests_config
    from dataclasses import asdict as _asdict
    test=tests_config.load(repo);progress('Test settings: '+', '.join(f'{k}={v}' for k,v in _asdict(test).items()))
    stored=repo.rows(read.series_forecast_rows(stored_runs.c.made_with==version))
    twin_folder=weights.parent
    if check and not (weights.parent/'twin-weights.pt').exists():
        # A model made before twins (the one in use, say) is tested both ways: a twin is trained now on its own saved data, from its seed, and kept
        # with the check, never with the model.
        twin_folder=ROOT/'runtime'/'checks'/(version+'-twin');twin_folder.mkdir(parents=True,exist_ok=True)
        if not (twin_folder/'twin-weights.pt').exists():
            progress('Hybrid twin: none was made with this model; training one now on its saved data, from its seed, so it is tested both ways')
            summary=meta.get('training_summary') or {}
            made=start_twin(a[:va],settings,data['epochs'],tr,va,summary.get('seed'),progress,stop_requested,months);made['thread'].join()
            save_twin(twin_folder,made,summary,progress)
    twin=start_twin_checks(twin_folder,version,months,a,series,features,settings,mean,sd,tr,va,data['epochs'],meta,test,progress,stop_requested)
    try:checks=official_checks(repo,version,net,months,a,series,features,settings,mean,sd,tr,va,data['epochs'],weights,meta,stored,first_test_of(meta,stored),test,stage,progress)
    finally:
        if twin and not (stop_requested and stop_requested()):twin['thread'].join()  # a stopped test ends its process, and the twin with it
    if twin and str(twin.get('error') or '').startswith('Suspended') and suspending():
        raise Suspended('Saved for the server restart; the test carries on after the restart')  # the twin stopped to save: the whole test waits for it
    methods,inputs,reproduced,downturn,compatible,eligible,stored,first_test,periods=(checks[k] for k in ('methods','inputs','reproduced','downturn','compatible','eligible','stored','first_test','past_periods'))
    meta.update(methods=methods,split_months={'first':months[va],'last':months[-1]},past_periods=periods,input_tests=inputs,test_settings=_asdict(test),admin_tested=True,artifact_reproduced=reproduced,downturn_evaluation=downturn,compatibility_passed=compatible,eligible=eligible,reason='Required prototype holdout, downturn, input and compatibility checks passed; administrator approval required.' if eligible else ('Candidate not eligible: a chosen input has no data in the holdout months or in today\'s data. Download it on Data updates > Economic indicators, or train a new model without it.' if not inputs['passed'] else 'Candidate not eligible: no qualifying outputs or missing independent evidence / frozen forecast reproduction.'),tested_at=datetime.now(timezone.utc).isoformat())
    if stop_requested and stop_requested():raise Canceled('Testing canceled. No score was saved; the model is kept as it was and can be tested again.')
    if check:
        # A check of a model (the one in use, say) against today's rules: the result is kept on its own and the model is not changed.
        meta['checked_at']=meta['tested_at'];folder=ROOT/'runtime'/'checks';folder.mkdir(parents=True,exist_ok=True)
        tmp=folder/(version+'.tmp');tmp.write_text(json.dumps(meta,indent=1,allow_nan=False,default=str),encoding='utf8');tmp.replace(folder/(version+'.json'))
        if twin:finish_twin_checks(twin,version,meta,test,progress)
        progress('Checked against today\'s rules; the model and its saved test are unchanged. '+meta['reason']);return meta
    with repo.engine.begin() as c:
        latest=model_store.load(c,lock=True,ident=version)
        meta.pop('display_name',None)
        if latest and latest[0]['metadata_json'].get('display_name'):meta['display_name']=latest[0]['metadata_json']['display_name']
        changed=model_store.set_meta(c,version,meta,state='candidate')
        if changed!=1:raise ValueError('Candidate state changed during testing')  # pragma: no branch (a raise inside "with" is reported as a missing exit)
        if first_test and reproduced and stored:create.add_series_forecasts(c,stored)
    if meta.get('training_data_path'):
        manifest=weights.parent/'metadata.json';tmp=manifest.with_suffix('.tmp');tmp.write_text(json.dumps(meta,indent=2,allow_nan=False),encoding='utf8');tmp.replace(manifest)
    if twin:finish_twin_checks(twin,version,meta,test,progress)
    progress(meta['reason']);return meta


def start_twin_checks(folder,version,months,a,series,features,settings,mean,sd,tr,va,epochs,meta,test,progress,stop_requested):
    """The hybrid twin is tested at the same time as the model, in its own thread: the same held-out months, the same earlier periods and
    downturn (each refit from the same seed, the twin way), the same 12-month errors, baseline and limits."""
    import threading
    path=folder/'twin-weights.pt'
    if not path.exists():
        progress('Hybrid twin: none saved with this model (it was trained before twins trained alongside); train a new model to get one.');return None
    box={'error':None}
    def work():
        try:
            twin=restore_net(len(features),settings,torch.load(path,map_location='cpu',weights_only=True))
            methods,base=score(twin,a,settings,mean,sd,tr,va,series,test=test)
            for k in TARGETS:methods[k]['range_check']=range_coverage(twin,a,settings,mean,sd,base,va,k,dict(methods[k],method='lstm'))
            box['methods']=methods
            progress('TwinPeriod '+json.dumps({'kind':'holdout','first':months[va],'last':months[-1],'series':{k:{'hybrid':m.get('lstm_error'),'passed':_twin_passes(m.get('lstm_error'),m.get('baseline_error'),m.get('error_limit'),test)} for k,m in methods.items()}},default=lambda v:None))  # display only (not hashed)
            relay=lambda line:progress(line) if line.startswith(('TwinPeriod ','TwinRefit ')) else None
            d=box['downturn']=downturn_test(a,series,months,settings,epochs,relay,validation_end=va,seed=(meta.get('downturn_evaluation') or {}).get('seed'),test=test,formula=True)
            if d:progress('TwinPeriod '+json.dumps({'kind':'downturn','first':d['first'],'last':d['last'],'series':{k:{'hybrid':v.get('lstm'),'passed':_twin_passes(v.get('lstm'),v.get('statistical'),(methods.get(k) or {}).get('error_limit'),test)} for k,v in d['series'].items()}},default=lambda v:None))  # display only (not hashed)
            box['periods']=past_periods(a,months,settings,epochs,relay,va,seed=(meta.get('past_periods') or {}).get('seed'),test=test,formula=True)
        except Exception as exc:box['error']=f'{type(exc).__name__}: {exc}'
    progress('Hybrid twin: testing at the same time, on the same periods')
    box['thread']=threading.Thread(target=work,name='hybrid-twin-test',daemon=True);box['thread'].start();box['folder']=folder;box['months']=months;box['va']=va
    return box


def _twin_passes(error,base,limit,test):
    from marketmirror.forecasting import hybrid
    return bool(hybrid.passes(error,base,limit,test))


def finish_twin_checks(twin,version,meta,test,progress):
    from marketmirror.forecasting import hybrid
    if twin['error']:
        progress('Hybrid twin not tested: '+twin['error']+'. The model and its test are not affected.');return None
    result=hybrid.side_by_side(version,meta,twin,test,twin['months'],twin['va'],twin['folder'])
    hybrid.save(ROOT,version,result)
    progress('TwinResult '+json.dumps({'version':version,'summary':result['summary'],'periods':[{'kind':p['kind'],'first':p['first'],'last':p['last'],
                                       'series':{k:{'hybrid':v['hybrid'],'passed':v['hybrid_passed']} for k,v in p['series'].items()}} for p in result['periods']]},default=lambda v:None))
    progress('Hybrid twin finished: '+'; '.join(f"{s['name']} hybrid twin passed {s['hybrid_passed']} of {s['periods']}, model {s['current_passed']} of {s['periods']}" for s in result['summary'].values()))
    return result


def test_candidate(repo,record,progress=print,stop_requested=None,check=False):
    try:return _test_candidate(repo,record,progress,stop_requested,check)
    except (Canceled,Suspended):raise
    except Exception as exc:
        if check:raise
        path=model_path(ROOT,record['artifact']).parent
        if path.is_relative_to((ROOT/'runtime'/'models').resolve()) and path.is_dir() and record['id'] in path.name:
            write_report(path,'TestingSummary.txt',{'model':record['id'],'eligible':False,'error':f'{type(exc).__name__}: {exc}','tested_at':datetime.now(timezone.utc).isoformat()})
        raise




def check_result(version):
    """The last check of a model against today's rules, or None."""
    try:return json.loads((ROOT/'runtime'/'checks'/(version+'.json')).read_text(encoding='utf8'))
    except (OSError,ValueError):return None


def delete_model(repo,version):
    """Delete a model that is not in use (Table 10 Version retention): its files are removed, while its record, its stored forecasts and their
    accuracy history are kept, marked deleted, so forecast evaluation history survives (NFR-MNT-07). The approved model cannot be deleted."""
    import shutil
    with repo.engine.begin() as c:
        found=model_store.load(c,lock=True,ident=version)
        if not found:raise ValueError('No such model')  # pragma: no branch (a raise inside "with" is reported as a missing exit)
        record=found[0]
        if record['state']=='approved':raise ValueError('The approved model is in use and cannot be deleted. Approve or restore another model first.')  # pragma: no branch (a raise inside "with" is reported as a missing exit)
        model_store.mark_deleted(c,version)
    try:folder=model_path(ROOT,record['artifact']).parent
    except ValueError:return record['state']
    root=(ROOT/'runtime'/'models').resolve()
    if folder.resolve().is_relative_to(root) and folder.resolve()!=root and version in folder.name:shutil.rmtree(folder,ignore_errors=True)
    return record['state']
