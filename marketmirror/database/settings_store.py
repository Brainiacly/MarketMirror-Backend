# /marketmirror/database/settings_store.py
"""Every administrator setting, read and written in the shape the rest of the program uses, but stored in real columns:
system_settings, job_settings, site_settings, site_fonts, layout_items, training_settings, training_inputs, loan_terms,
calculation_values, acceptance_policies with their limits and horizons, and dashboard_dismissals. Nothing is kept as a blob."""
from datetime import datetime, timezone
from sqlalchemy import select, insert, update, delete, func
from marketmirror.database import design as d

ONE = 1


def _when(value):
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def _iso(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if isinstance(value, datetime) else value


def _hour(text):
    return int(str(text or '0:0').split(':')[0])


def _row(c, table):
    row = c.execute(select(table).where(table.c.settings_id == ONE)).mappings().first()
    if row is None:
        from marketmirror.database import seed
        seed.seed(c)
        row = c.execute(select(table).where(table.c.settings_id == ONE)).mappings().first()
    return dict(row)


def _set(c, table, **values):
    _row(c, table)
    c.execute(update(table).where(table.c.settings_id == ONE).values(**values))


def _series(c):
    return {code: sid for code, sid in c.execute(select(d.market_series.c.code, d.market_series.c.series_id))}


# ---------- each setting: how it reads, how it saves ----------
def _policy(c):
    r = _row(c, d.system_settings)
    return {'download': r['auto_download'], 'train': r['train_after_new_data'], 'month_day': r['refresh_day'], 'refresh_hour': _hour(r['refresh_time']),
            'test_weekday': r['weekly_test_day'], 'test_hour': _hour(r['weekly_test_time']), 'time_zone': r['time_zone']}


def _save_policy(c, v):
    _set(c, d.system_settings, auto_download=bool(v.get('download', True)), train_after_new_data=bool(v.get('train', True)),
         refresh_day=int(v.get('month_day', 20)), refresh_time=f"{int(v.get('refresh_hour', 0)):02d}:00", weekly_test_day=int(v.get('test_weekday', 6)),
         weekly_test_time=f"{int(v.get('test_hour', 0)):02d}:00", time_zone=str(v.get('time_zone') or 'America/Los_Angeles')[:64])


def _state(c):
    r = _row(c, d.system_settings)
    return {k: _iso(r[col]) for k, col in (('checked_at', 'last_checked_at'), ('trained_at', 'last_trained_at')) if r[col] is not None}


def _save_state(c, v):
    _set(c, d.system_settings, last_checked_at=_when(v.get('checked_at')), last_trained_at=_when(v.get('trained_at')))


def _weekly(c):
    r = _row(c, d.system_settings)
    out = {'slot': _iso(r['weekly_slot']), 'completed_at': _iso(r['weekly_completed_at']), 'exit_code': r['weekly_exit_code'],
           'observations': r['weekly_observations']}
    return {k: v for k, v in out.items() if v is not None}


def _save_weekly(c, v):
    _set(c, d.system_settings, weekly_slot=_when(v.get('slot')), weekly_completed_at=_when(v.get('completed_at')),
         weekly_exit_code=v.get('exit_code'), weekly_observations=v.get('observations'))


def _email(c):
    on = _row(c, d.system_settings)['email_enabled']
    return {'enabled': on, 'alerts': on}


def _save_email(c, v):
    _set(c, d.system_settings, email_enabled=bool(v.get('enabled')))


def _jobs(c):
    return {'max_parallel': _row(c, d.job_settings)['parallel_limit']}


def _save_jobs(c, v):
    _set(c, d.job_settings, parallel_limit=int(v.get('max_parallel', 2)))


def _forecast(c):
    return {'years': _row(c, d.forecast_settings)['years_past_data']}


def _save_forecast(c, v):
    _set(c, d.forecast_settings, years_past_data=int(v.get('years', 10)))


def _flow(c):
    return {'auto_test': _row(c, d.job_settings)['auto_test']}


def _save_flow(c, v):
    _set(c, d.job_settings, auto_test=bool(v.get('auto_test', True)))


def _next_seed(c):
    # Copy with the same starting weights: the seed the next training uses once, and the model it came from.
    r = _row(c, d.job_settings)
    return {'seed': int(r['next_training_seed']), 'from': r['next_seed_from']} if r['next_training_seed'] is not None else {}


def _save_next_seed(c, v):
    _set(c, d.job_settings, next_training_seed=int(v['seed']) if v.get('seed') is not None else None, next_seed_from=str(v.get('from') or '')[:32] or None)


def _cleanup(c):
    r = _row(c, d.job_settings)
    return {'enabled': r['cleanup_enabled'], 'keep': r['cleanup_keep'], 'older_than_days': r['cleanup_older_than_days'],
            'every_days': r['cleanup_every_days'], 'last_run': _iso(r['cleanup_last_run'])}


def _save_cleanup(c, v):
    r = _row(c, d.job_settings)
    _set(c, d.job_settings, cleanup_enabled=bool(v.get('enabled', r['cleanup_enabled'])), cleanup_keep=int(v.get('keep', r['cleanup_keep'])),
         cleanup_older_than_days=int(v.get('older_than_days', r['cleanup_older_than_days'])),
         cleanup_every_days=int(v.get('every_days', r['cleanup_every_days'])), cleanup_last_run=_when(v.get('last_run')))


def _revisions(c):
    r = _row(c, d.system_settings)
    return {'share': r['revision_share'], 'stock_points': r['revision_stock_points']}


def _save_revisions(c, v):
    r = _row(c, d.system_settings)
    _set(c, d.system_settings, revision_share=float(v.get('share', r['revision_share'])),
         revision_stock_points=float(v.get('stock_points', r['revision_stock_points'])))


def _gaps(c):
    r = _row(c, d.system_settings)
    return {'consecutive': r['gap_limit_months'], 'method': r['gap_method']}


def _save_gaps(c, v):
    _set(c, d.system_settings, gap_limit_months=int(v.get('consecutive', 2)), gap_method=v.get('method', 'linear'))


def _view(c):
    return {'view': _row(c, d.site_settings)['public_view']}


def _save_view(c, v):
    _set(c, d.site_settings, public_view=v.get('view', 'modern'))


def _sidebar(c):
    return {'show': _row(c, d.site_settings).get('admin_sidebar') or 'both'}


def _save_sidebar(c, v):
    show = v.get('show', 'both')
    if show not in ('both', 'words', 'icons'):
        raise ValueError('Choose icons and words, words only or icons only.')
    _set(c, d.site_settings, admin_sidebar=show)


def _layout(c):
    r = _row(c, d.site_settings)
    items = c.execute(select(d.layout_items).where(d.layout_items.c.page.in_(('header', 'sidebar'))).order_by(d.layout_items.c.position)).mappings().all()
    def page(name):
        return ['divider' if i['item'].startswith('divider') else i['item'] for i in items if i['page'] == name and i['shown']]
    fonts = {f['font_group']: {'family': f['family'], 'size': f['size'], 'weight': f['weight']} for f in c.execute(select(d.site_fonts)).mappings()}
    return {'beta': r['beta_layout'], 'header': page('header'), 'sidebar': page('sidebar'), 'title_align': r['title_align'], 'fonts': fonts}


def _save_layout(c, v):
    if not v:
        from marketmirror.database import seed
        v = {'beta': False, 'header': list(seed.HEADER), 'sidebar': ['divider' if s.startswith('divider') else s for s in seed.SIDEBAR],
             'title_align': 'center', 'fonts': {g: {'family': f, 'size': z, 'weight': w} for g, f, z, w in seed.FONTS}}
    _set(c, d.site_settings, beta_layout=bool(v.get('beta')), title_align=v.get('title_align', 'center'))
    c.execute(delete(d.layout_items).where(d.layout_items.c.page.in_(('header', 'sidebar'))))
    rows = []
    for name in ('header', 'sidebar'):
        dividers = 0
        for i, item in enumerate(v.get(name) or []):
            if item == 'divider':
                dividers += 1
                item = f'divider-{dividers}'
            rows.append(dict(page=name, item=item, shown=True, position=i))
    if rows:
        c.execute(insert(d.layout_items), rows)
    for group, f in (v.get('fonts') or {}).items():
        values = dict(family=f['family'], size=int(f['size']), weight=int(f['weight']))
        if c.execute(update(d.site_fonts).where(d.site_fonts.c.font_group == group).values(**values)).rowcount == 0:
            c.execute(insert(d.site_fonts).values(font_group=group, **values))


def _calculations(c):
    return {r.name: r.value for r in c.execute(select(d.calculation_values.c.name, d.calculation_values.c.value))}


def _save_calculations(c, v):
    if not v:
        c.execute(update(d.calculation_values).values(value=d.calculation_values.c.default_value))
        return
    for name, value in v.items():
        c.execute(update(d.calculation_values).where(d.calculation_values.c.name == name).values(value=float(value)))


def _national(c):
    out = {}
    for r in c.execute(select(d.national_values.c.name, d.national_values.c.year, d.national_values.c.value, d.national_values.c.fetched_at)):
        out.setdefault(r.name, {})[str(r.year)] = r.value
        out['fetched_at'] = max(out.get('fetched_at') or '', r.fetched_at.isoformat(timespec='seconds'))
    return out


def _save_national(c, v):
    from datetime import datetime
    when = datetime.fromisoformat(v['fetched_at']).replace(tzinfo=None) if v.get('fetched_at') else datetime.utcnow()
    known = {r.name for r in c.execute(select(d.calculation_values.c.name))}
    for name, years in v.items():
        if name not in known or not isinstance(years, dict):
            continue
        c.execute(delete(d.national_values).where(d.national_values.c.name == name))
        for year, value in years.items():
            c.execute(insert(d.national_values).values(name=name, year=int(year), value=float(value), fetched_at=when))


def _sources(c):
    return {r.name: r.source for r in c.execute(select(d.calculation_sources.c.name, d.calculation_sources.c.source))}


def _save_sources(c, v):
    c.execute(delete(d.calculation_sources))
    for name, source in v.items():
        if source != 'typed':
            c.execute(insert(d.calculation_sources).values(name=name, source=str(source)))


TRAINING_COLUMNS = [col.name for col in d.training_settings.columns if col.name != 'settings_id']


def _training(c):
    r = _row(c, d.training_settings)
    return {k: ('' if r[k] is None and k.endswith(('_nodes', '_each')) else r[k]) for k in TRAINING_COLUMNS}


def _save_training(c, v):
    if not v:
        from dataclasses import asdict
        from marketmirror.forecasting.training_settings import TrainingSettings, EPOCHS
        v = dict(asdict(TrainingSettings()), epochs=EPOCHS)
    values = {}
    for col in d.training_settings.columns:
        if col.name in v:
            raw = v[col.name]
            kind = col.type.python_type
            values[col.name] = (str(raw).lower() in ('1', 'true', 'on', 'yes')) if kind is bool and not isinstance(raw, bool) else kind(raw)
    _set(c, d.training_settings, **values)


def _test(c):
    """The newest acceptance policy, in the test settings' shape."""
    from marketmirror.forecasting.test_settings import GROUPS
    p = c.execute(select(d.acceptance_policies).order_by(d.acceptance_policies.c.policy_id.desc()).limit(1)).mappings().first()
    if p is None:
        return {}
    out = {'margin': p['baseline_margin_pct']}
    for r in c.execute(select(d.policy_limits).where(d.policy_limits.c.policy_id == p['policy_id'])).mappings():
        if r['measure'] in GROUPS:
            out[f"limit_{r['measure']}_{r['horizon_months']}"] = r['max_error']
    return out


def _save_test(c, v):
    """Each saved rule is a new policy, so every test keeps the exact rule it was judged by."""
    from dataclasses import asdict
    from marketmirror.forecasting.test_settings import TestSettings, GROUPS, HORIZONS
    full = dict(asdict(TestSettings()), **(v or {}))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pid = c.execute(insert(d.acceptance_policies).values(effective_from=now, note='Restored defaults' if not v else 'Saved on Models > Testing',
                                                         must_beat_baseline=True, baseline_margin_pct=float(full['margin']),
                                                         tolerance_pct=0.0, downturn_allowance_pct=0.0)).inserted_primary_key[0]
    c.execute(insert(d.policy_horizons), [dict(policy_id=pid, horizon_months=h) for h in HORIZONS])
    c.execute(insert(d.policy_limits), [dict(policy_id=pid, measure=g, horizon_months=h, max_error=float(full[f'limit_{g}_{h}']))
                                        for g in GROUPS for h in HORIZONS])


def _inputs(c):
    rows = c.execute(select(d.market_series.c.code).join(d.training_inputs, d.training_inputs.c.series_id == d.market_series.c.series_id)
                     .order_by(d.training_inputs.c.position)).all()
    return {'extra': [r[0] for r in rows]}


def _save_inputs(c, v):
    ids = _series(c)
    c.execute(delete(d.training_inputs))
    rows = [dict(series_id=ids[k], position=i) for i, k in enumerate(v.get('extra') or []) if k in ids]
    if rows:
        c.execute(insert(d.training_inputs), rows)


def _terms(c):
    return {'offered': [r[0] for r in c.execute(select(d.loan_terms.c.term_years).order_by(d.loan_terms.c.term_years))]}


def _save_terms(c, v):
    c.execute(delete(d.loan_terms))
    terms = sorted({int(t) for t in (v.get('offered') or [])})
    if terms:
        c.execute(insert(d.loan_terms), [dict(term_years=t) for t in terms])


def _market(c):
    version = _row(c, d.system_settings)['active_market']
    return {'version': version} if version else {}


def _save_market(c, v):
    _set(c, d.system_settings, active_market=v.get('version'))


def _dismissed(c):
    """The newest problem report hidden from the dashboard ('reports_through')."""
    rows = c.execute(select(d.dashboard_dismissals.c.item)).all()
    through = [int(r[0].split(':', 1)[1]) for r in rows if r[0].startswith('reports_through:')]
    return {'reports_through': max(through)} if through else {}


def _save_dismissed(c, v):
    through = v.get('reports_through')
    if through is None:
        return
    first = c.execute(select(d.admins.c.admin_id).where(d.admins.c.removed_at.is_(None)).order_by(d.admins.c.admin_id).limit(1)).scalar_one_or_none()
    if first is None:
        return
    c.execute(delete(d.dashboard_dismissals).where(d.dashboard_dismissals.c.item.like('reports_through:%')))
    c.execute(insert(d.dashboard_dismissals).values(admin_id=first, item=f'reports_through:{int(through)}',
                                                    dismissed_at=datetime.now(timezone.utc).replace(tzinfo=None)))


KEYS = {
    'policy': (_policy, _save_policy), 'state': (_state, _save_state), 'weekly_tests': (_weekly, _save_weekly),
    'email_alerts': (_email, _save_email), 'job_limits': (_jobs, _save_jobs), 'training_flow': (_flow, _save_flow), 'next_training_seed': (_next_seed, _save_next_seed),
    'model_cleanup': (_cleanup, _save_cleanup), 'revision_limits': (_revisions, _save_revisions), 'historical_gap_limits': (_gaps, _save_gaps),
    'forecast_limit': (_forecast, _save_forecast), 'national_values': (_national, _save_national), 'calculation_sources': (_sources, _save_sources),
    'site_view': (_view, _save_view), 'admin_sidebar': (_sidebar, _save_sidebar), 'site_layout': (_layout, _save_layout), 'calculation_settings': (_calculations, _save_calculations),
    'training_settings': (_training, _save_training), 'test_settings': (_test, _save_test), 'training_inputs': (_inputs, _save_inputs),
    'loan_terms': (_terms, _save_terms), 'prepared_market_active': (_market, _save_market), 'dashboard_dismissed': (_dismissed, _save_dismissed),
}


def load(c, key):
    if key not in KEYS:
        raise KeyError(f'Unknown setting {key}')
    return KEYS[key][0](c)


def save(c, key, payload):
    if key not in KEYS:
        raise KeyError(f'Unknown setting {key}')
    KEYS[key][1](c, payload or {})


_DEFAULTS = {}


def defaults(key):
    """A setting's value on a new install: read once from a freshly seeded in-memory database."""
    if not _DEFAULTS:
        from sqlalchemy import create_engine
        from marketmirror.database import design, seed
        engine = create_engine('sqlite://')
        design.metadata.create_all(engine)
        with engine.begin() as c:
            seed.seed(c)
            for name in KEYS:
                _DEFAULTS[name] = KEYS[name][0](c)
        engine.dispose()
    if key not in _DEFAULTS:
        raise KeyError(f'Unknown setting {key}')
    import copy
    return copy.deepcopy(_DEFAULTS[key])


def reset(c, key):
    """Put one setting back to its new-install value."""
    save(c, key, defaults(key))
