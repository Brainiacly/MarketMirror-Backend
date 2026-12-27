# /marketmirror/finance/comparison.py
"""Read prepared shared market values; never run a neural network in public requests."""
import pandas as pd
from marketmirror.database import read
from sqlalchemy import select
from marketmirror.finance.simulation import simulate
from marketmirror.data.providers import CITIES

TARGETS=('home','rent','stock')
SOURCE_KEYS=('home','home_lower','home_upper','rent','rate30','rate15','cpi','stock','fhfa','treasury_long')

def keymap(city,term,price_tier):
    return {'home':('home' if price_tier=='middle' else 'home_'+price_tier,city),'rent':('rent',city),'stock':('stock','US'),'rate':('rate'+str(term),'US'),'cpi':('cpi','US')}

def market(repo,city,term,price_tier='middle'):
    return {k:{r['month']:r['value'] for r in repo.rows(read.series(),dict(key=s,region=region))} for k,(s,region) in keymap(city,term,price_tier).items()}

_CACHE={}

def _published_context(repo,city,term,price_tier):
    from marketmirror.data.prepared_market import published
    p=published(repo)
    keys=keymap(city,term,price_tier)
    if not p:
        data=market(repo,city,term,price_tier);gaps={k:{} for k in keys}
        return data,gaps,{},None,p
    data={k:p['verified'].get(s,{}) for k,(s,_) in keys.items()}
    gaps={k:p['estimates'].get(s,{}).copy() for k,(s,_) in keys.items()}
    forecasts={}
    for k,(s,_) in keys.items():
        last=max(data[k],default='')
        # Every published forecast month is used; there is no limit on how far a comparison may run.
        for m,e in p['forecasts'].get(s,{}).items():
            if m>last and m not in gaps[k]:forecasts.setdefault(m,{})[k]=e['value'];forecasts[m][k+'_info']=e
    model={'id':p['model_id']} if p.get('model_id') else None
    return data,gaps,forecasts,model,p

def treasury_rates(repo):
    """The long-term Treasury rate from Shiller's data, when it has been downloaded (Data updates > Economic indicators)."""
    try:return {r['month']:r['value'] for r in repo.rows(read.series(),dict(key='treasury_long',region='US'))}
    except Exception:return {}

def early_rates(data,gaps,treasury):
    """Replace the flat early-rate estimate with one that follows the actual interest rates of the time, where they are known."""
    from marketmirror.finance import extend
    published={m:v for m,v in data.get('rate',{}).items() if isinstance(v,(int,float))}
    better=extend.rate_from_treasury(published,treasury)
    for m,entry in better.items():
        if m not in published and str(gaps.get('rate',{}).get(m,{}).get('method','')).startswith('Estimated backward'):
            gaps['rate'][m]=entry

def data_stamp(repo):
    """(publication version, number of stored values, newest update, sum of values): changes whenever what a comparison reads changes."""
    if not hasattr(repo,'engine'):return None
    from marketmirror.data.prepared_market import active
    from sqlalchemy import func
    from marketmirror.database.design import observations
    try:
        with repo.engine.connect() as c:
            n,newest,total=c.execute(select(func.count(),func.max(observations.c.update_id),func.sum(observations.c.value))).one()
    except Exception:
        return None
    return ((active(repo) or {}).get('version'),int(n or 0),newest,round(float(total or 0),6))

def context(repo,city,term,price_tier='middle'):
    """Market values for every month from 1950 to 2100: verified data, Table 15 estimates, approved forecasts, estimates before the data and forecasts extended past the published forecast (extend.py)."""
    from marketmirror.finance import extend
    from marketmirror.data.prepared_market import published
    term=int(term)
    # NFR-PA-01 and NFR-PA-06: the cache key is a quick look at the publication and the stored data, so a repeat comparison skips reading
    # every observation again; a new publication, load or accepted revision changes the key.
    stamp=data_stamp(repo)
    key=(stamp,city,term,price_tier)
    if stamp and stamp[0] and key in _CACHE:return _CACHE[key]
    p=published(repo);treasury=treasury_rates(repo)
    base=15 if term==15 else 30
    data,gaps,forecasts,model,p=_published_context(repo,city,base,price_tier)
    extend.extend(data,gaps,forecasts)
    early_rates(data,gaps,treasury)
    if term not in (15,30):
        other=_published_context(repo,city,15,price_tier)
        extend.extend(*other[:3])
        early_rates(other[0],other[1],treasury)
        rate15={m:v for m,v in extend._known(*other[:3],'rate').items()}
        rate30=extend._known(data,gaps,forecasts,'rate')
        data['rate']={};gaps['rate']=extend.term_rate(rate15,rate30,term)
        for row in forecasts.values():row.pop('rate',None);row.pop('rate_info',None)
    result=(data,gaps,forecasts,model,p)
    if p and stamp:
        if len(_CACHE)>64:_CACHE.clear()
        _CACHE[key]=result
    return result

def warm(repo):
    """Build the comparison data for every city, price level and published loan rate once, ahead of the first visitor."""
    for city in CITIES:
        for tier in ('lower','middle','upper'):
            for term in (15,30):
                try:context(repo,city,term,tier)
                except Exception:return

def verified_range(repo,city=None):
    """First and last month where home values, rent and stock returns all have verified data."""
    data=_published_context(repo,city or CITIES[0],30,'middle')[0]
    sets=[set(data[k]) for k in TARGETS]
    if not all(sets):return {'verified_start':None,'verified_end':None}
    return {'verified_start':max(min(x) for x in sets),'verified_end':min(max(x) for x in sets)}

def coverage(repo):
    out={}
    for city in CITIES:
        data,gaps,forecasts,_,_=context(repo,city,30);out[city]=sorted(set.intersection(*(set(data[k])|set(gaps[k])|{m for m,row in forecasts.items() if k in row} for k in data)))
    return out

def comparison_month_limits(data,gaps,forecasts):
    """Every start with at least one month plus the ending observation."""
    def available(key):
        last=max(data[key],default=None)
        return set(data[key]) | set(gaps[key]) | {m for m,row in forecasts.items() if row.get(key) is not None and last and m>last}
    months=set.intersection(*(available(k) for k in (*TARGETS,'cpi')))
    rates=available('rate')
    limits={}; run=0; following=None
    for month in sorted(months,reverse=True):
        period=pd.Period(month,'M')
        run=run+1 if following is not None and period.ordinal+1==following else 1
        following=period.ordinal
        if 1900<=period.year<=2100 and month in rates and run>=2:
            limits[month]=min(600,run-1)
    return dict(sorted(limits.items()))

def annual_limits(month_limits):
    return {month[:4]:n//12 for month,n in month_limits.items() if month.endswith('-01') and n>=12}

def comparison_year_limits(data,gaps,forecasts):
    return annual_limits(comparison_month_limits(data,gaps,forecasts))

def comparison_month_options(repo):
    return {city:{tier:{str(term):comparison_month_limits(*context(repo,city,term,tier)[:3]) for term in (15,30)} for tier in ('middle','lower','upper')} for city in CITIES}  # every term shares these months

def comparison_options(repo,monthly=None):
    monthly=comparison_month_options(repo) if monthly is None else monthly
    return {city:{tier:{term:annual_limits(limits) for term,limits in terms.items()} for tier,terms in tiers.items()} for city,tiers in monthly.items()}

def availability(monthly,city=None,price_tier='middle',term='30'):
    """First and last month a comparison can use, and the starting years with their longest period in years."""
    city=city or CITIES[0]
    limits=monthly.get(city,{}).get(price_tier,{}).get(str(term),{})
    if not limits:return {'data_start':None,'data_end':None,'years':{}}
    end=max(pd.Period(m,'M')+n for m,n in limits.items())
    return {'data_start':min(limits),'data_end':str(end),'years':annual_limits(limits)}

def coverage_limit(repo,scenario):
    """None when the requested period fits the data; otherwise the Coverage Limitation details."""
    data,gaps,forecasts,_,_=context(repo,scenario.city,scenario.term,scenario.price_tier)
    limits=comparison_month_limits(data,gaps,forecasts)
    requested=scenario.duration_months if scenario.duration_months is not None else scenario.years*12
    duration=min(requested,scenario.years_in_home*12 if scenario.years_in_home is not None else requested)
    start=pd.Period(f'{scenario.year:04d}-{scenario.start_month:02d}','M')
    if duration<=limits.get(str(start),0):return None
    span=availability({scenario.city:{scenario.price_tier:{str(scenario.term):limits}}},scenario.city,scenario.price_tier,scenario.term)
    return {'coverage_limited':True,'data_start':span['data_start'],'data_end':span['data_end'],'needed_from':str(start),'needed_through':str(start+duration),
            'longest_months':limits.get(str(start),0)}

def approved_forecasts(repo,city,price_tier='middle'):
    _,_,f,model,_=context(repo,city,30,price_tier);return model,f

def comparison_estimates(repo,city,data,forecasts=None,policy=None,term=30,price_tier='middle'):
    # Retained public API for callers; no legacy interpolation or rent-ratio calculation.
    return context(repo,city,term,price_tier)[1]

def has_downturn(observed):
    """True when the verified history has a 12-month stretch that ended lower than it started (a decline, as in the downturn test)."""
    months=sorted(observed)
    return any(observed[b]<observed[a] for a,b in zip(months,months[12:]))


RENT_DOWNTURN_NOTICE='Rent data has no period when rents fell, so the rent forecast has never been tested in a downturn. Rents could also fall if home values decline at the same time.'


def target_value(data,forecasts,key,month,estimates=None):
    observed=data[key]
    if month in observed:return observed[month],'Historical'
    estimate=(estimates or {}).get(key,{}).get(month)
    if estimate:return estimate['value'],'Estimated'
    if observed and month>max(observed) and forecasts.get(month,{}).get(key) is not None:return forecasts[month][key],'Forecast'
    raise ValueError(f'There is not enough data for {key} in {month} to run this comparison. Choose a different start or a shorter period.')

def scenario_defaults(data,forecasts,year,estimates=None,start_month=1):
    month=f'{year:04d}-{start_month:02d}';values={k:target_value(data,forecasts,k,month,estimates)[0] for k in TARGETS}
    rate,kind=target_value(data,forecasts,'rate',month,estimates);target_value(data,forecasts,'cpi',month,estimates)
    return dict(**values,rate=rate,closing=.03,selling=.06,tax=.012,maintenance=.01,insurance=1800,renter_insurance=240,rate_month=month,rate_estimated=kind!='Historical')

def defaults(repo,city,year,term,price_tier='middle',start_month=1):
    data,gaps,forecasts,_,_=context(repo,city,term,price_tier)
    from marketmirror.finance.expenses import defaults as expense_defaults
    result=scenario_defaults(data,forecasts,year,gaps,start_month);values,provenance=expense_defaults(repo,city,year);result.update(values);result['expense_provenance']=provenance;return result

def compare(repo,scenario):
    data,gaps,forecasts,approved,publication=context(repo,scenario.city,scenario.term,scenario.price_tier)
    requested=scenario.duration_months if scenario.duration_months is not None else scenario.years*12
    duration=min(requested,scenario.years_in_home*12 if scenario.years_in_home is not None else requested)
    start=pd.Period(f'{scenario.year:04d}-{scenario.start_month:02d}','M')
    limit=comparison_month_limits(data,gaps,forecasts).get(str(start),0)
    if duration>limit:raise ValueError(f'{start} supports at most {limit} months with this loan term. Choose a shorter period or a different start.')
    d=scenario_defaults(data,forecasts,scenario.year,gaps,scenario.start_month)
    from marketmirror.finance.expenses import defaults as expense_defaults
    expense_values,expense_provenance=expense_defaults(repo,scenario.city,scenario.year);d.update(expense_values);d['expense_provenance']=expense_provenance
    periods=pd.period_range(start,periods=duration+1,freq='M').astype(str);rows=[];used_estimates=[];used_forecasts=[]
    start_month=str(start)
    for m in periods:
        row={'month':m,'rate':d['rate'],'label':'Historical','provenance':{}}
        for key in (*TARGETS,'cpi'):
            v,classification=target_value(data,forecasts,key,m,gaps);row[key]=v
            info={'classification':classification,'value':v}
            if classification=='Estimated':
                info.update(gaps[key][m]);used_estimates.append(dict(month=m,**gaps[key][m]))
                if row['label']!='Forecast':row['label']='Estimated'
            elif classification=='Forecast':
                info.update(forecasts[m][key+'_info']);used_forecasts.append(dict(month=m,series=key,**forecasts[m][key+'_info']));row['label']='Forecast'
            row['provenance'][key]=info
        # A mortgage is fixed at the rate applicable on the starting date, not re-priced monthly.
        rate_kind='User-entered' if scenario.rate_override is not None else target_value(data,forecasts,'rate',start_month,gaps)[1]
        # A 5-, 10-, 20-, 25-year (etc.) rate worked out from that month's real 15- and 30-year rates is a calculation from real data, not a filled gap, so it does not mark the month Estimated.
        if rate_kind=='Estimated' and 'from the 15- and 30-year rates' in str(gaps['rate'].get(start_month,{}).get('method','')):rate_kind='Calculated'
        row['provenance']['rate']={'classification':rate_kind,'value':scenario.rate_override if scenario.rate_override is not None else d['rate'],'as_of':start_month}
        if rate_kind in ('Estimated','Calculated') and start_month in gaps['rate']:row['provenance']['rate'].update(gaps['rate'][start_month]);row['provenance']['rate']['classification']=rate_kind
        if rate_kind=='Estimated' and m==start_month:
            used_estimates.append(dict(month=m,**gaps['rate'][m]));row['label']='Estimated' if row['label']!='Forecast' else 'Forecast'
        if rate_kind=='Forecast' and m==start_month:
            used_forecasts.append(dict(month=m,series='rate',**forecasts[m]['rate_info']));row['label']='Forecast'
        rows.append(row)
    options={k:v for k,v in scenario.model_dump().items() if k in ['closing','selling','tax','maintenance','insurance','renter_insurance','price_override','rent_override','rate_override','monthly_budget','budget_growth'] and v is not None}
    for key,value in expense_values.items():
        if key in options:expense_provenance[key]={'label':'User-entered','source':None,'year':scenario.year,'unit':expense_provenance[key]['unit']}
        else:options[key]=value
    check=cash_check_values(repo,scenario,d,data,gaps,forecasts,options)
    if check['blocked']:raise ValueError(check['blocked'])
    result=simulate(rows,scenario.cash,scenario.loan,scenario.term,**options);sources=[source for source in repo.rows(read.source_rows()) if source['key'] in SOURCE_KEYS];delta=result['final']['buy']-result['final']['rent'];notice=[]
    if scenario.monthly_budget is not None:
        p=result['monthly_picture']
        grows='rising with inflation each year' if scenario.budget_growth is None else ('the same every year' if scenario.budget_growth==0 else f'changing {scenario.budget_growth:g}% each year')
        notice.append(f'Monthly budget: both paths have ${scenario.monthly_budget:,.0f} a month for housing and investing ({grows}); what housing leaves is invested.'
                      +(f' Housing cost more than the budget in {p["short_months_buyer"]} months when buying and {p["short_months_renter"]} months when renting; those shortfalls came out of investments, so values can be negative.' if p['short_months_buyer'] or p['short_months_renter'] else ''))
    if duration<requested:notice.append(f'Requested {requested} months; comparison shortened to {duration} months ({periods[-1]}) due to selected stay.')
    # Table 10, Forecast limit: the supported period ends with the published forecast; months after it only continue its trend (FR-MISS-02).
    # Only the model's own series count: inflation and the mortgage rate are stated assumptions, not forecasts with a tested horizon.
    trend_months=sorted({f['month'] for f in used_forecasts if f.get('series') in TARGETS and 'trend' in str(f.get('method',''))})
    supported=[f['month'] for f in used_forecasts if f.get('series') in TARGETS and 'trend' not in str(f.get('method',''))]
    supported_through=max(supported) if supported else (str(pd.Period(trend_months[0],'M')-1) if trend_months else periods[-1])
    supported_years=max(0,(pd.Period(supported_through,'M').ordinal-start.ordinal)//12)
    counts={label:sum(row['label']==label for row in rows) for label in ('Historical','Estimated','Forecast')}
    total=sum(counts.values())
    notice.append(f'Market data used for {total} months (the starting month plus {total-1} months of the comparison): {counts["Historical"]} published, {counts["Estimated"]} estimated and {counts["Forecast"]} forecast. '
                  'A month counts as forecast if any of its values is a forecast, and as estimated if any value is estimated and none is a forecast, so each month is counted once.')
    if used_estimates:
        backward=[e for e in used_estimates if str(e.get('method','')).startswith('Estimated backward')]
        notice.append(f'{len(used_estimates)} {"value is" if len(used_estimates) == 1 else "values are"} estimated, not published: {"it is" if len(used_estimates) == 1 else "they are"} labeled and never used to train the model.')
        if backward:notice.append(f'{len(backward)} come from before the market data begins and are estimated from the trend of its first ten years; the further back, the less reliable they are.')
    if used_forecasts:
        notice.append('Future values are forecasts from the approved LSTM model or its baseline, not guarantees. Uncertainty increases over longer forecast periods. Future inflation uses the ten-year CPI growth rate and the mortgage rate stays at the last published rate.')
        # NFR-MOD-03: with no downturn in the rent history, the results notice says that rents could also fall when home values do.
        if any(f.get('series')=='rent' for f in used_forecasts) and not has_downturn(data.get('rent') or {}):notice.append(RENT_DOWNTURN_NOTICE)
        if any('trend' in str(f.get('method','')) for f in used_forecasts):notice.append('Some months are past the end of the published forecast and continue its trend; treat them as rough estimates.')
    if scenario.term not in (15,30):notice.append(f'The {scenario.term}-year mortgage rate is calculated from Freddie Mac\'s published 15- and 30-year rates; only those two are published.')
    notice.append('Educational estimates, not guarantees or recommendations. Excludes income and investment taxes, investment account fees, HOA fees, moving costs and rental deposits.')
    out=dict(**result,estimates=used_estimates,forecast_values=used_forecasts,forecast_ranges=forecast_ranges(used_forecasts),warnings=[w for w in (check['warning'],) if w],scenario={**scenario.model_dump(),'years':(duration+11)//12,'duration_months':duration},requested_years=scenario.years,requested_months=requested,comparison_months=duration,comparison_start=periods[0],coverage_counts=counts,supported_through=supported_through,beyond_supported_months=len(trend_months),supported_years=supported_years,defaults=d,sources=sources,summary=f'{"Buying" if delta>0 else "Renting and investing" if delta<0 else "Neither path"} finished ahead by ${abs(delta):,.0f} under these assumptions.',notice=' '.join(notice),data_through=periods[-1],classification='Calculated using prepared projections and historical data' if used_forecasts else 'Calculated from historical observations and estimated or user-entered assumptions',model_version=approved['id'] if approved and used_forecasts else None,market_version=publication.get('version'))
    # "In plain words": the same comparison explained for anyone (Results page and PDF report).
    from marketmirror.finance.plain_story import story
    out['plain_story']=story(out)
    return out




def forecast_ranges(used_forecasts):
    """FR-RES-09: low and high values for each forecast month used in the comparison."""
    out=[]
    for f in used_forecasts:
        if f.get('low') is None or f.get('high') is None:continue
        out.append(dict(month=f['month'],series=f['series'],value=f['value'],low=f['low'],high=f['high'],method=f.get('method'),as_of=f.get('as_of')))
    return out


def lowest_price(data,gaps,forecasts,month,fallback):
    try:return target_value(data,forecasts,'home',month,gaps)[0]
    except ValueError:return fallback


LOAN_TYPES=('conventional','fha','va')
TIERS=('lower','middle','upper')


TIER_SERIES={'lower':'home_lower','middle':'home','upper':'home_upper'}
PRICE_KIND={'Historical':'published','Estimated':'estimated','Forecast':'forecast'}
KIND_WORD={v:k for k,v in PRICE_KIND.items()}


def refresh_minimum_cash(repo,progress=lambda _:None):
    """FR-CALC-05 minimum cash for every start year, price level and loan type of the published market data, saved in the database.
    The start price and closing costs are kept once per start year and price level, and the down payment once per loan type; the total
    cash is their sum and is worked out when read. Runs after each verified download is published and when the calculation settings
    change. Returns the number of minimum rows saved."""
    from marketmirror.data.prepared_market import published
    from marketmirror.database.design import start_prices,minimum_cash as minimum_table,market_series,data_updates
    from marketmirror.finance.simulation import minimum_cash
    from marketmirror.finance.expenses import defaults as expense_defaults
    from sqlalchemy import delete,insert,select,func
    p=published(repo)
    if not (p and p.get('version')):return 0
    city=CITIES[0]
    years=sorted(int(y) for y in availability(comparison_month_options(repo),city)['years'])
    closing=expense_defaults(repo)[0].get('closing',.03)
    with repo.engine.connect() as c:
        ids={code:sid for code,sid in c.execute(select(market_series.c.code,market_series.c.series_id).where(market_series.c.code.in_(TIER_SERIES.values())))}
        updates={sid:u for sid,u in c.execute(select(market_series.c.series_id,func.max(data_updates.c.update_id)).join(data_updates,data_updates.c.source_id==market_series.c.source_id)
                                              .where(data_updates.c.result=='loaded').group_by(market_series.c.series_id))}
    prices,minimums=[],[]
    for tier,code in TIER_SERIES.items():
        sid=ids.get(code)
        if sid is None or updates.get(sid) is None:continue
        data,gaps,forecasts,_,_=context(repo,city,30,tier)
        for year in years:
            try:price,kind=target_value(data,forecasts,'home',f'{year:04d}-01',gaps)
            except ValueError:continue
            if not price or price<=0 or str(kind) not in PRICE_KIND:continue
            cost=minimum_cash(price,closing,'conventional')
            prices.append(dict(series_id=sid,start_year=year,update_id=updates[sid],home_price=round(float(price),2),price_kind=PRICE_KIND[str(kind)],closing_costs=cost['closing']))
            for loan in LOAN_TYPES:
                minimums.append(dict(series_id=sid,start_year=year,loan_type=loan,down_payment=minimum_cash(price,closing,loan)['down']))
    with repo.engine.begin() as c:
        c.execute(delete(minimum_table))
        c.execute(delete(start_prices))
        if prices:c.execute(insert(start_prices),prices)
        if minimums:c.execute(insert(minimum_table),minimums)
    progress(f'Minimum cash worked out for {len(prices):,} start years and price levels')
    return len(minimums)


def minimum_cash_lookup(repo):
    """{year: {tier: {'home_price','price_type','closing_costs', loan: {'down_payment','total_cash'}}}} for the published market data."""
    from marketmirror.data.prepared_market import published
    from marketmirror.database.design import start_prices,minimum_cash as minimum_table,market_series
    from sqlalchemy import select
    p=published(repo)
    if not (p and p.get('version')):return {}
    tier_of={code:tier for tier,code in TIER_SERIES.items()}
    def read():
        prices=repo.rows(select(start_prices,market_series.c.code).join(market_series,market_series.c.series_id==start_prices.c.series_id))
        loans=repo.rows(select(minimum_table,market_series.c.code).join(market_series,market_series.c.series_id==minimum_table.c.series_id))
        return prices,loans
    prices,loans=read()
    if not prices:
        refresh_minimum_cash(repo)
        prices,loans=read()
    out={}
    for r in prices:
        if r['code'] in tier_of:
            out.setdefault(str(r['start_year']),{})[tier_of[r['code']]]={'home_price':r['home_price'],'price_type':KIND_WORD[r['price_kind']],'closing_costs':r['closing_costs']}
    for r in loans:
        row=out.get(str(r['start_year']),{}).get(tier_of.get(r['code']))
        if row is not None:row[r['loan_type']]={'down_payment':r['down_payment'],'total_cash':round(r['down_payment']+row['closing_costs'],2)}
    return out


def cash_check_values(repo,scenario,defaults,data=None,gaps=None,forecasts=None,options=None):
    """FR-CALC-05 low-cash warning (on the lowest home price level) and minimum check."""
    from marketmirror.finance.simulation import cash_check
    month=f'{scenario.year:04d}-{scenario.start_month:02d}'
    price=scenario.price_override if scenario.price_override is not None else defaults['home']
    closing=scenario.closing if scenario.closing is not None else defaults.get('closing',.03)
    low_data,low_gaps,low_forecasts,_,_=context(repo,scenario.city,scenario.term,'lower')
    lowest=lowest_price(low_data,low_gaps,low_forecasts,month,price)
    return cash_check(scenario.cash,min(lowest,price) if lowest else price,price,closing,scenario.loan,scenario.term)


def cash_check_scenario(repo,scenario):
    d=defaults(repo,scenario.city,scenario.year,scenario.term,scenario.price_tier,scenario.start_month)
    return cash_check_values(repo,scenario,d)
