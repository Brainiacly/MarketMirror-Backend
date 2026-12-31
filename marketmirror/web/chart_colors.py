# /marketmirror/web/chart_colors.py
"""Settings > Pictures and charts: the two path colors on the public charts (FR-ADM-12), refused when they fail a contrast or color-blind check."""
import math
import re

from sqlalchemy import select, delete, insert

from marketmirror.database.design import chart_colors

# role: (plain name, the theme's own color in day mode)
ROLES = {'buy': ('Buying a home', '#2b7de9'), 'rent': ('Renting and investing', '#14a77b')}
# The colors are used in day mode, on its white chart background. Night and eye comfort modes keep their own palettes, tuned for their backgrounds.
BACKGROUNDS = {'day mode': '#ffffff'}
MIN_CONTRAST = 3.0   # WCAG 2.1 non-text contrast for chart lines and bars
MIN_DIFFERENCE = 15.0  # how far apart the two colors must stay (CIELAB distance), for normal vision and each color-blind simulation
HEX = re.compile(r'#[0-9a-fA-F]{6}')

# Machado, Oliveira and Fernandes (2009) full-severity simulation matrices, applied to linear RGB.
SIMULATIONS = {
    'protanopia': ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    'deuteranopia': ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    'tritanopia': ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(color):
    r, g, b = (_linear(c) for c in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _lab(linear_rgb):
    r, g, b = (min(1.0, max(0.0, c)) for c in linear_rgb)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def difference(a, b, simulation=None):
    """CIELAB distance between two colors, as seen with normal vision or through one color-blind simulation."""
    def seen(color):
        lin = [_linear(c) for c in _rgb(color)]
        if simulation:
            lin = [sum(m * v for m, v in zip(row, lin)) for row in SIMULATIONS[simulation]]
        return _lab(lin)
    return math.dist(seen(a), seen(b))


def problems(colors):
    """Plain reasons the colors cannot be used; empty when they pass every check."""
    out = []
    for role, color in colors.items():
        name = ROLES[role][0]
        for where, background in BACKGROUNDS.items():
            ratio = contrast(color, background)
            if ratio < MIN_CONTRAST:
                out.append(f'{name}: {color} is too light to read on the {where} background (contrast {ratio:.1f} to 1; at least {MIN_CONTRAST:.0f} to 1 is needed).')
    a, b = colors['buy'], colors['rent']
    for simulation in (None, *SIMULATIONS):
        gap = difference(a, b, simulation)
        if gap < MIN_DIFFERENCE:
            who = f'people with {simulation}' if simulation else 'most people'
            out.append(f'The two colors look too alike to {who} (difference {gap:.0f}; at least {MIN_DIFFERENCE:.0f} is needed). Pick colors that differ more in lightness.')
    return out


def load(repo):
    """{role: color} for the roles an administrator changed; an empty dictionary means the theme colors."""
    if not hasattr(repo, 'engine'):
        return {}
    return {r['role']: r['color'] for r in repo.rows(select(chart_colors.c.role, chart_colors.c.color))}


def current(repo):
    saved = load(repo)
    return {role: saved.get(role, default) for role, (_, default) in ROLES.items()}


def save(repo, data):
    """Check and store both colors. Raises ValueError with every reason when a check fails."""
    colors = {}
    for role, (name, default) in ROLES.items():
        value = str(data.get(role, default)).strip()
        if not HEX.fullmatch(value):
            raise ValueError(f'{name}: choose a color.')
        colors[role] = value.lower()
    found = problems(colors)
    if found:
        raise ValueError(' '.join(found))
    with repo.engine.begin() as c:
        c.execute(delete(chart_colors))
        rows = [dict(role=k, color=v) for k, v in colors.items() if v != ROLES[k][1]]
        if rows:  # an empty list would become INSERT ... DEFAULT VALUES and fail: saving the default colors stores nothing
            c.execute(insert(chart_colors), rows)
    return colors


def reset(repo):
    with repo.engine.begin() as c:
        c.execute(delete(chart_colors))


def public(repo):
    """What the public pages set in day mode: CSS variable to color."""
    return {f'--chart-{role}': color for role, color in load(repo).items()}
