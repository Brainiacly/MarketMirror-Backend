# /marketmirror/forecasting/hybrid_designs.py
"""Hybrid designs: the forest and blend designs that passed in the offline simulations, tested on the live verified data.

Every design forecasts San Diego home values 12 months ahead and is scored on the program's own six sections: the newest 24 months, the four
earlier 24-month periods before it, and the housing downturn window the Test page uses. A design sees only months before each section starts,
and each forecast uses only months up to its own origin. The score is the average 12-month miss against the real numbers, and a section passes
when that miss is within the Table 10 limit (5% for home values). Settings that a design chooses for itself (its blend weights) are chosen on the
48 checking months before each section, never on the test.

Training history: Zillow, and before March 2000 the FHFA San Diego index rescaled to meet it. Made-up years of real trends: real sections of the
history before each section, drawn in new orders and slightly resized, used for training only and never scored.

The strain rule (hot housing and hot rates at once) hands the forecast to a forest trained only on downturns. It fired in only one place in the
history (spring 2022), so it has been tested on one event. The boom trigger (hot housing and cheap money at once) hands the forecast to a forest
trained only on booms; it fired in six places in the history, five of them followed by rises of 9% to 18%."""
import math
from collections import defaultdict

import numpy as np
import pandas as pd

H = 12
LIMIT = {'home': 5.0, 'home_lower': 5.0, 'home_upper': 5.0}
TIERS = ('home', 'home_lower', 'home_upper')
TITLES = {'home': 'Middle homes', 'home_lower': 'Lower-priced homes', 'home_upper': 'Upper-priced homes'}
CITY = 'San Diego, CA'
FHFA_JOIN = '2000-03'
CHECK_MONTHS = 48
ERA_MONTHS = 240
BOOM_RISE = 0.10

DESIGNS = (
    ('forest_addons', 'Forest with era, range and calendar inputs', False),
    ('forest_addons_5', 'Same forest, average of 5 starts', False),
    ('blend_downturn', 'Linear blend + fuzzy + downturn member', False),
    ('bayes_trigger', 'Bayesian blend + fuzzy + trigger (half weight)', False),
    ('blend_strain_boom', 'Linear blend + fuzzy + strain rule + boom trigger (weight 1)', True),
    ('blend_strain_boom15', 'Linear blend + fuzzy + strain rule + boom trigger (weight 1.5)', True),
    ('blend_strain', 'Linear blend + fuzzy + strain rule to the downturn specialist', True),
    ('forest_plain', 'Forest without the add-ons (reference)', False),
    ('anchor', '20-year anchor alone (reference)', False),
    ('flat', 'Flat guess (reference)', False),
)


def sklearn():
    from sklearn.ensemble import RandomForestRegressor
    return RandomForestRegressor


def frame_from_rows(rows, last_month=None):
    """One monthly table from the verified snapshot rows: the three Zillow home tiers and rent for San Diego, the 30- and 15-year rates and CPI,
    with the FHFA San Diego index standing in for every home tier before March 2000."""
    raw = defaultdict(dict)
    fhfa = {}
    for r in rows:
        source, month, value = r['source'], str(r['month'])[:7], r['value']
        if value is None:
            continue
        if source in ('home', 'home_lower', 'home_upper', 'rent'):
            if r.get('region') in (CITY, None):
                raw[source][month] = float(value)
        elif source in ('rate30', 'rate15', 'cpi', 'stock'):
            raw[source][month] = float(value)
        elif source == 'fhfa' and r.get('region') in (CITY, None):
            quarter = (int(month[:4]), (int(month[5:7]) - 1) // 3)
            fhfa.setdefault(quarter, []).append(float(value))
    fhfa = {f'{y}-{3 * q + 2:02d}': float(np.mean(v)) for (y, q), v in fhfa.items()}
    have = [m for m in raw['home']]
    if not have:
        raise ValueError('No verified home values in the snapshot')
    first = min(list(fhfa) + have) if fhfa else min(have)
    last = last_month or max(have)
    months = [str(p) for p in pd.period_range(first, last, freq='M')]
    f = pd.DataFrame({k: [raw[k].get(m, np.nan) for m in months] for k in ('home', 'home_lower', 'home_upper', 'rent', 'rate30', 'rate15', 'cpi', 'stock')}, index=months)
    if fhfa and FHFA_JOIN in f.index:
        s = pd.Series({m: math.log(v) for m, v in fhfa.items() if v > 0}).reindex(f.index).interpolate(limit_area='inside')
        for t in TIERS:
            z = f[t]
            if np.isfinite(z.get(FHFA_JOIN, np.nan)) and np.isfinite(s.get(FHFA_JOIN, np.nan)):
                spliced = np.exp(s + math.log(z[FHFA_JOIN]) - s[FHFA_JOIN])
                f[t] = np.where(z.notna(), z, np.where(f.index < FHFA_JOIN, spliced, np.nan))
    start = f['home'].first_valid_index()
    return f.loc[start:]


def burden(home, rate, cpi):
    i = rate / 1200
    with np.errstate(all='ignore'):
        return home * i / (1 - (1 + i) ** -360) / cpi


def change(x, k):
    out = np.full(len(x), np.nan)
    out[k:] = x[k:] - x[:-k]
    return out


def trailing(x, how='mean'):
    s = pd.Series(x).rolling(ERA_MONTHS, min_periods=ERA_MONTHS // 2)
    return (s.mean() if how == 'mean' else s.median()).to_numpy()


def features(f, key='home', addons=False):
    """What is known at the end of each month, and the real 12-month log change that followed it. With addons: each data type against its
    20-year normal (the 20 years before each month), each month as a range, and month and year as two values."""
    lv = np.log(f[key].to_numpy())
    home = np.log(f['home'].to_numpy())
    rate = f['rate30'].to_numpy()
    r15 = f['rate15'].to_numpy()
    cpi = f['cpi'].to_numpy()
    b30 = burden(f['home'].to_numpy(), rate, cpi)
    b15 = burden(f['home'].to_numpy(), r15, cpi)
    med30 = pd.Series(b30).rolling(120, min_periods=60).median().shift(1).to_numpy()
    med15 = pd.Series(b15).rolling(120, min_periods=60).median().shift(1).to_numpy()
    with np.errstate(all='ignore'):
        ptr = np.log(f['home'].to_numpy() / f['rent'].to_numpy())
    gap = ptr - pd.Series(ptr).rolling(60, min_periods=24).mean().to_numpy()
    g1 = change(lv, 1)
    down3 = pd.Series((g1 < 0).astype(float)).rolling(3).sum().to_numpy()
    cols = [g1, change(lv, 3), change(lv, 6), change(lv, 12), change(lv, 3) - change(lv, 12) / 4, change(home, 12), rate, change(rate, 3),
            change(rate, 12), change(np.log(cpi), 12), b30 / med30, gap, down3, r15, change(r15, 12), rate - r15, b15 / med15]
    if addons:
        g12 = change(lv, 12)
        infl = change(np.log(cpi), 12)
        cols += [g12 - trailing(g12), rate - trailing(rate), r15 - trailing(r15), infl - trailing(infl), b30 / trailing(b30, 'median')]
        swing = lambda x, k: (pd.Series(x).rolling(k).max() - pd.Series(x).rolling(k).min()).to_numpy()
        upper = change(np.log(f['home_upper'].to_numpy()), 12)
        lower = change(np.log(f['home_lower'].to_numpy()), 12)
        cols += [swing(g1, 3), swing(g1, 12), upper - lower, swing(rate, 12)]
        if 'month' in f:
            month = f['month'].to_numpy().astype(float)
            year = np.full(len(f), np.nan)
        else:
            month = np.array([int(m[5:7]) for m in f.index], dtype=float)
            year = np.array([int(m[:4]) for m in f.index], dtype=float)
        angle = 2 * np.pi * (month - 1) / 12
        cols += [np.sin(angle), np.cos(angle), year]
    X = np.column_stack(cols)
    y = np.full(len(lv), np.nan)
    y[:-H] = lv[H:] - lv[:-H]
    return X, y


def usable(X, y, last):
    idx = np.arange(len(y))
    return idx[np.isfinite(y) & (idx + H <= last) & np.isfinite(X[:, 0]) & np.isfinite(X[:, 3])]


def made_up_years(f, cut, years, rng):
    """Made-up years of real trends from months before cut: real sections of 12-36 months in new orders, each resized 0.85-1.2 with light
    noise, the monthly changes chained so there are no jumps at the seams; rates and the calendar month travel with their section."""
    real = f.iloc[:cut]
    logs = {k: np.log(real[k].to_numpy()) for k in ('home', 'home_lower', 'home_upper', 'cpi')}
    d = {k: np.diff(v) for k, v in logs.items()}
    dr = np.diff(real['rate30'].to_numpy())
    calendar = np.array([int(m[5:7]) for m in real.index], dtype=float)
    n = len(dr)
    frames = []
    for _ in range(max(1, round(years / 20))):
        parts, got = [], 0
        while got < 240:
            size = int(rng.integers(12, 37))
            s = int(rng.integers(0, n - size))
            scale = rng.uniform(0.85, 1.2)
            block = {k: d[k][s:s + size] * (scale if k != 'cpi' else 1.0) + (rng.normal(0, 0.0008, size) if k != 'cpi' else 0) for k in d}
            block['rate'] = dr[s:s + size]
            block['month'] = calendar[s + 1:s + 1 + size]
            parts.append(block)
            got += size
        cat = {k: np.concatenate([p[k] for p in parts])[:240] for k in parts[0]}
        syn = pd.DataFrame({k: np.exp(logs[k][0] + np.nan_to_num(np.cumsum(cat[k]))) for k in d})
        syn['rate30'] = np.clip(real['rate30'].to_numpy()[0] + np.nan_to_num(np.cumsum(cat['rate'])), 2, 18)
        syn['rate15'] = np.nan
        syn['rent'] = np.nan
        syn['month'] = cat['month']
        frames.append(syn)
    return frames


def rank(reference, values):
    ref = np.sort(reference[np.isfinite(reference)])
    return np.clip(np.searchsorted(ref, values) / max(1, len(ref)) * 999 + 1, 1, 1000)


CONDITION_PARTS = ((8, -1), (10, -1), (3, 1), (4, 1), (12, -1))
TYPES = {'housing': (1, 3, 5), 'turning': (4,), 'rates': (6, 8, 13, 14, 15), 'affordability': (10, 16), 'valuation': (11,), 'inflation': (9,)}
CENTERS = (0, 250, 500, 750, 1000)


def conditions(reference, X):
    cols = []
    for j, sign in CONDITION_PARTS:
        r = np.where(np.isfinite(X[:, j]), rank(reference[:, j], X[:, j]), 500.0)
        cols.append(r if sign > 0 else 1001 - r)
    return np.mean(cols, axis=0)


def type_scores(reference, X):
    out = {}
    for name, cols in TYPES.items():
        rated = [np.where(np.isfinite(X[:, j]), rank(reference[:, j], X[:, j]), np.nan) for j in cols]
        stack = np.column_stack(rated)
        seen = np.isfinite(stack).sum(axis=1)
        out[name] = np.where(seen > 0, np.nansum(stack, axis=1) / np.maximum(seen, 1), np.nan)
    return out


def fuzzy(score):
    s = np.where(np.isfinite(score), score, 500.0)
    return np.column_stack([np.clip(1 - np.abs(s - c) / 250, 0, 1) for c in CENTERS])


def six_kinds(reference, X):
    """How much each month belongs to each kind of market: calm, steady growth, slowing, boom, rate shock and slide."""
    s = type_scores(reference, X)
    L = {k: fuzzy(v) for k, v in s.items()}
    house, rates, turn, pay = L['housing'], L['rates'], L['turning'], L['affordability']
    hot = lambda m: m[:, 3] + m[:, 4]
    cold = lambda m: m[:, 0] + m[:, 1]
    calm = house[:, 2] * rates[:, 2]
    steady = (house[:, 2] + house[:, 3]) / 2 * (pay[:, 1] + pay[:, 2])
    slowing = (house[:, 2] + hot(house)) * cold(turn)
    shock = hot(rates)
    boom = house[:, 4] * (1 - shock)
    slide = cold(house)
    M = np.column_stack([calm, steady, slowing, boom, shock, slide]) + 1e-6
    return M / M.sum(axis=1, keepdims=True)


class Prepared:
    """One cut: the real training rows, the made-up years, the rated target and the reference months for ratings."""

    def __init__(self, f, X, y, cut, years, seed, key, addons):
        self.train = usable(X, y, cut)
        self.real_y = y[self.train]
        self.reference = X[self.train]
        sx, sy = [], []
        for syn in made_up_years(f, cut + 1, years, np.random.default_rng(seed)):
            Xs, ys = features(syn, key, addons)
            ok = np.isfinite(ys) & np.isfinite(Xs[:, 3])
            sx.append(Xs[ok])
            sy.append(ys[ok])
        self.XX = np.vstack([X[self.train]] + sx)
        self.yy = np.concatenate([y[self.train]] + sy)
        self.u = (rank(self.real_y, self.yy) - 1) / 999
        self.A = np.hstack([self.XX, conditions(self.reference, self.XX)[:, None]])

    def rows(self, X, rows):
        return np.hstack([X[rows], conditions(self.reference, X[rows])[:, None]])

    def back(self, p):
        return np.quantile(self.real_y, np.clip(p, 0, 1))


def forest(leaf, depth, share, seed, trees, jobs):
    return sklearn()(n_estimators=trees, min_samples_leaf=leaf, max_depth=depth, max_features=share, random_state=seed, n_jobs=jobs)


def forest_rated(P, X, rows, seed, trees, jobs, starts=1):
    out = []
    for k in range(starts):
        m = forest(5, 10, 0.66, seed + 101 * k, trees, jobs).fit(P.A, P.u)
        out.append(P.back(m.predict(P.rows(X, rows))))
    return np.mean(out, axis=0)


def forest_middle(P, X, rows, seed, trees, jobs):
    m = forest(1, 10, 0.66, seed, trees, jobs).fit(P.A, P.u)
    each = np.column_stack([t.predict(P.rows(X, rows)) for t in m.estimators_])
    return P.back(np.median(each, axis=1))


def downturn_specialist(P, X, rows, seed, trees, jobs):
    """Trained only on downturns: every real or made-up month whose next 12 months fell."""
    keep = P.yy < 0
    m = forest(5, 10, 0.66, seed, trees, jobs).fit(P.A[keep], P.yy[keep])
    return m.predict(P.rows(X, rows))


def boom_specialist(P, X, rows, seed, trees, jobs):
    """Trained only on booms: every real or made-up month whose next 12 months rose 10% or more."""
    keep = P.yy >= BOOM_RISE
    m = forest(5, 10, 0.66, seed, trees, jobs).fit(P.A[keep], P.yy[keep])
    return m.predict(P.rows(X, rows))


def boom(reference, X, rows):
    """The boom trigger: how much housing is running hot while money is cheap (housing rated hot or very hot, rates rated low or very low)."""
    s = type_scores(reference, X[rows])
    house, rates = fuzzy(s['housing']), fuzzy(s['rates'])
    return (house[:, 3] + house[:, 4]) * (rates[:, 0] + rates[:, 1])


def long_run(X, rows):
    """The 20-year anchor: next year's change equals the average 12-month change of the 20 years before each origin."""
    g12 = X[:, 3]
    return np.array([np.nanmean(g12[max(0, o - ERA_MONTHS):o + 1]) for o in rows])


def learn(Pc, yc, rng, steps=1500, rate=0.05):
    """A linear blend: weights start random between 0 and 1 and are tuned by feedback on the checking months (absolute miss)."""
    w = rng.uniform(0, 1, Pc.shape[1])
    for _ in range(steps):
        s = w.sum() + 1e-9
        pred = Pc @ (w / s)
        grad = (Pc - pred[:, None]).T @ np.sign(pred - yc) / len(yc) / s
        w = np.clip(w - rate * grad, 0, None)
    return w / (w.sum() + 1e-9)


def prior(reference, X, rows, four):
    M = six_kinds(reference, X[rows])
    grow = M[:, 1] + M[:, 3] + M[:, 2]
    fall = M[:, 4] + M[:, 5]
    cols = [M[:, 0], grow, fall / 2 if four else fall] + ([fall / 2] if four else [])
    return np.column_stack(cols) + 0.05


def trigger(base, X, rows):
    """The decline trigger with its false-trigger: prices down 0.5% over 3 months or 2 of the last 3 months down, cancelled when last month rose or
    the year is still up more than 3%. When it holds, the forecast is half the carried decline and half the blend."""
    g3, down, g1, g12 = X[rows, 1], X[rows, 12], X[rows, 0], X[rows, 3]
    fire = ((g3 <= -0.005) | (down >= 2)) & ~((g1 > 0) | (g12 > 0.03))
    return np.where(fire, 0.5 * np.clip(2.0 * g3, -0.15, 0.0) + 0.5 * base, base)


def strain(reference, X, rows):
    s = type_scores(reference, X[rows])
    return fuzzy(s['housing'])[:, 4] * (fuzzy(s['rates'])[:, 3] + fuzzy(s['rates'])[:, 4])


def miss(pred, y, rows):
    return float(np.mean([abs(math.exp(p - y[o]) - 1) * 100 for p, o in zip(pred, rows)]))


def sections(f):
    """The program's six sections, found the way the Test page finds them: the newest 24 months, the four 24-month periods before it, and the worst
    verified 12-month housing decline before the newest months (the Test page's own rule, which prefers a decline that every data type covers)."""
    from marketmirror.forecasting.five_series import downturn_window
    home = f['home'].to_numpy()
    a = np.full((len(f), 5), np.nan)
    a[1:, 0] = home[1:] / home[:-1] - 1
    for j, k in enumerate(('home_lower', 'home_upper', 'rent'), start=1):
        v = f[k].to_numpy()
        a[1:, j] = v[1:] / v[:-1] - 1
    a[:, 4] = f['stock'].to_numpy() if 'stock' in f else np.nan
    n = len(f)
    va = n - 24
    out = [(va, 24, 'Newest')]
    for k in range(1, 5):
        out.append((va - 24 * k, 24, 'Earlier'))
    i = downturn_window(a, 24, va)
    if i is not None:
        out.append((i, 12, 'Downturn'))
    months = list(f.index)
    named = []
    for c, length, kind in out:
        named.append((c, length, f'{kind} {months[c]} to {months[min(c + length - 1, n - 1)]}'))
    return named


def section_misses(f, X, Xa, y, key, seed, index, c, length, years, trees, jobs):
    """Every design's average 12-month miss on one section for one seed, or None when the section has too few months to score."""
    test = [o for o in range(c - 1, c - 1 + length - H + 1) if np.isfinite(y[o])]
    check = [o for o in range(c - 1 - CHECK_MONTHS - 12, c - 12) if np.isfinite(y[o])]
    if not test or len(check) < 12:
        return None
    rng = np.random.default_rng(91 + 100 * seed + index)
    P = Prepared(f, X, y, c - 1, years, 1000 + seed, key, False)
    C = Prepared(f, X, y, c - 1 - CHECK_MONTHS - 12, years, 2000 + seed, key, False)
    Pa = Prepared(f, Xa, y, c - 1, years, 1000 + seed, key, True)
    out = {}
    add = lambda name, pred: out.__setitem__(name, miss(pred, y, test))
    add('forest_addons', forest_rated(Pa, Xa, test, seed, trees, jobs))
    add('forest_addons_5', forest_rated(Pa, Xa, test, seed, trees, jobs, starts=5))
    add('forest_plain', forest_rated(P, X, test, seed, trees, jobs))
    zero_t, zero_c = np.zeros(len(test)), np.zeros(len(check))
    ft, fc = forest_middle(P, X, test, seed, trees, jobs), forest_middle(C, X, check, seed, trees, jobs)
    at, ac = long_run(X, test), long_run(X, check)
    dt, dc = downturn_specialist(P, X, test, seed, trees, jobs), downturn_specialist(C, X, check, seed, trees, jobs)
    add('flat', zero_t)
    add('anchor', at)
    Pt = np.column_stack([zero_t, ft, at, dt])
    Pc = np.column_stack([zero_c, fc, ac, dc])
    w = np.mean([learn(Pc, y[check], rng) for _ in range(10)], axis=0)
    post = prior(P.reference, X, test, True) * w
    post /= post.sum(axis=1, keepdims=True)
    blend = (Pt * post).sum(axis=1)
    add('blend_downturn', blend)
    s = strain(P.reference, X, test)
    calm = (1 - s) * blend + s * dt
    add('blend_strain', calm)
    bt = boom_specialist(P, X, test, seed, trees, jobs)
    b = boom(P.reference, X, test)
    for name, weight in (('blend_strain_boom', 1.0), ('blend_strain_boom15', 1.5)):
        share = np.clip(weight * b, 0, 1)
        add(name, (1 - share) * calm + share * bt)
    P3t, P3c = Pt[:, :3], Pc[:, :3]
    err = ((P3c - y[check][:, None]) ** 2).mean(axis=0)
    like = np.exp(-0.5 * (err / err.min() - 1))
    bp = prior(P.reference, X, test, False) * like
    bp /= bp.sum(axis=1, keepdims=True)
    add('bayes_trigger', trigger((P3t * bp).sum(axis=1), X, test))
    return out


def run(rows, seeds=5, years=250, tiers=('home',), trees=200, jobs=2, progress=print, stop=None, saved=None, save=None, first=0):
    """Score every design on every section for each seed and tier. saved holds sections already scored (after a restart) and save(saved) is
    called after each new one, so a job carries on where it stopped. first is the first seed, so a second run on fresh seeds can check that a
    result repeats. Returns the results and the leaderboard."""
    f = frame_from_rows(rows)
    parts = sections(f)
    labels = [label for _, _, label in parts]
    saved = dict(saved or {})
    total = len(tiers) * seeds * len(parts)
    done = 0
    results = {}
    for key in tiers:
        X, y = features(f, key)
        Xa, _ = features(f, key, addons=True)
        per = defaultdict(lambda: defaultdict(list))
        for n, seed in enumerate(range(first, first + seeds)):
            for index, (c, length, label) in enumerate(parts):
                name = f'{key}|{seed}|{label}'
                if name not in saved:
                    if stop:
                        stop()
                    saved[name] = section_misses(f, X, Xa, y, key, seed, index, c, length, years, trees, jobs)
                    if save:
                        save(saved)
                for design, value in (saved[name] or {}).items():
                    per[design][label].append(value)
                done += 1
                progress(f'Hybrid designs: {TITLES.get(key, key)}, seed {seed + 1} ({n + 1} of {seeds}), {label} ({done} of {total})')
        results[key] = {name: dict(v) for name, v in per.items()}
    first, last = f.index[0], f.index[-1]
    return {'sections': labels, 'results': results, 'seeds': seeds, 'first': first, 'years': years, 'tiers': list(tiers), 'trees': trees,
            'history': f'{first} to {last}', 'limit': LIMIT, 'board': board(results, labels)}


def board(results, labels):
    """For each tier and design: the average miss per section, how many sections pass on average and how many pass on every seed."""
    out = {}
    for key, designs in results.items():
        rows = []
        limit = LIMIT.get(key, 5.0)
        for name, title, flagged in DESIGNS:
            per = designs.get(name)
            if not per:
                continue
            means = [float(np.mean(per[l])) if per.get(l) else None for l in labels]
            passed = sum(1 for m in means if m is not None and m <= limit)
            every = sum(1 for l in labels if per.get(l) and all(v <= limit for v in per[l]))
            rows.append({'design': name, 'title': title, 'one_event': flagged, 'means': means, 'passed': passed, 'every_seed': every,
                         'sections': len([m for m in means if m is not None])})
        rows.sort(key=lambda r: (-r['passed'], -r['every_seed'], r['one_event']))
        out[key] = rows
    return out
