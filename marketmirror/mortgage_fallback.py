# /marketmirror/mortgage_fallback.py
"""Comparison-only estimate for missing 30-year mortgage rates from verified 15-year rates."""
import math
from statistics import mean

def qualified_rate_estimates(rate30,rate15):
    valid=lambda x:isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and 0<x<=30
    overlap=sorted(m for m in set(rate30)&set(rate15) if valid(rate30[m]) and valid(rate15[m]))
    if len(overlap)<36:return {}
    fit,holdout=overlap[:-12],overlap[-12:]
    spread=mean(rate30[m]-rate15[m] for m in fit)
    errors=[abs(rate15[m]+spread-rate30[m]) for m in holdout]
    raw_errors=[abs(rate15[m]-rate30[m]) for m in holdout]
    # Provisional engineering acceptance limit (percentage points), not a claim of forecast accuracy.
    if mean(errors)>.25 or max(errors)>.75 or mean(errors)>mean(raw_errors):return {}
    return {m:{'value':rate15[m]+spread,'method':'qualified 15-year spread estimate','series':'rate30','source':'Freddie Mac 15-year rate plus fitted spread','fit_through':fit[-1],'test_through':holdout[-1],'holdout_mae_pp':mean(errors),'spread_pp':spread} for m in rate15 if m not in rate30 and valid(rate15[m]) and valid(rate15[m]+spread)}
