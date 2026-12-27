"""/marketmirror/web/site_layout.py — beta site layout (Settings > Site layout): a title-only header, a left sidebar for the links and a live preview beside the Compare form."""

from copy import deepcopy

KEY = 'site_layout'

# Every item an administrator can place. 'title' always stays in the header.
LINKS = ('home', 'compare', 'results', 'runs', 'help', 'status', 'problem')
FIXED = ('brand', 'title', 'theme')
ITEMS = FIXED + LINKS
NAMES = {'brand': 'Logo', 'title': 'Page title', 'theme': 'Day/night switch', 'home': 'Home', 'compare': 'Compare',
         'results': 'Results', 'runs': 'Side by side', 'help': 'Help', 'status': 'Status', 'problem': 'Report a problem'}
SEPARATORS = ('divider', 'space')
FAMILIES = ('site', 'system', 'serif', 'rounded', 'mono')
FAMILY_NAMES = {'site': 'Site font', 'system': 'System sans', 'serif': 'Serif', 'rounded': 'Rounded', 'mono': 'Monospace'}
WEIGHTS = (400, 500, 600, 700, 800)
FONT_GROUPS = {'title': ('Page title', 14, 40), 'header': ('Header items', 12, 24), 'sidebar': ('Sidebar links', 12, 24)}

DEFAULT = {
    'beta': False,
    'header': ['brand', 'title', 'theme'],
    'sidebar': ['home', 'compare', 'results', 'runs', 'divider', 'help', 'status', 'divider', 'problem'],
    'title_align': 'center',
    'fonts': {'title': {'family': 'site', 'size': 22, 'weight': 700},
              'header': {'family': 'site', 'size': 16, 'weight': 600},
              'sidebar': {'family': 'site', 'size': 15, 'weight': 600}},
}


def default():
    return deepcopy(DEFAULT)


def validate(raw):
    """Return a clean layout or raise ValueError with a message an administrator can act on."""
    if not isinstance(raw, dict):
        raise ValueError('The layout could not be read. Reload the page and try again.')
    out = default()
    out['beta'] = bool(raw.get('beta'))
    seen = set()
    for place in ('header', 'sidebar'):
        items = raw.get(place, [])
        if not isinstance(items, list) or len(items) > 40:
            raise ValueError(f'The {place} list could not be read.')
        clean = []
        for item in items:
            if item in SEPARATORS:
                if item == 'space' and place == 'sidebar':
                    raise ValueError('Spaces can only go in the header; use a divider in the sidebar.')
                clean.append(item)
                continue
            if item not in ITEMS:
                raise ValueError(f'Unknown item "{item}".')
            if item in seen:
                raise ValueError(f'{NAMES[item]} is placed twice.')
            if item == 'title' and place != 'header':
                raise ValueError('The page title must stay in the header.')
            seen.add(item)
            clean.append(item)
        out[place] = clean
    if 'title' not in out['header']:
        raise ValueError('The page title must stay in the header.')
    if 'compare' not in seen:
        raise ValueError('Compare must be in the header or the sidebar so visitors can start a comparison.')
    out['title_align'] = 'left' if raw.get('title_align') == 'left' else 'center'
    fonts = raw.get('fonts') or {}
    for group, (label, low, high) in FONT_GROUPS.items():
        f = fonts.get(group) or {}
        family = f.get('family', DEFAULT['fonts'][group]['family'])
        if family not in FAMILIES:
            raise ValueError(f'Choose a listed font for {label.lower()}.')
        try:
            size, weight = int(f.get('size', DEFAULT['fonts'][group]['size'])), int(f.get('weight', DEFAULT['fonts'][group]['weight']))
        except (TypeError, ValueError):
            raise ValueError(f'Enter a whole number size for {label.lower()}.') from None
        if not low <= size <= high:
            raise ValueError(f'{label} size must be from {low} to {high} pixels.')
        if weight not in WEIGHTS:
            raise ValueError(f'Choose a listed weight for {label.lower()}.')
        out['fonts'][group] = {'family': family, 'size': size, 'weight': weight}
    return out


def load(repo):
    from marketmirror.operations import automation
    saved = automation.load(repo, KEY)
    if not saved:
        return default()
    try:
        return validate(saved)
    except ValueError:
        return default()


def save(repo, layout):
    from marketmirror.operations import automation
    clean = validate(layout)
    automation.save(repo, KEY, clean)
    return clean


# The four public site views, in the order they are offered (Settings > Public site). Sidebar is Newer with the links in a left sidebar.
VIEWS = (('week1', 'Week 1 proposal'), ('classic', 'Classic'), ('modern', 'Newer'), ('sidebar', 'Sidebar'))


def view_of(saved_view, layout):
    """The view to show: a saved Newer view with the old beta sidebar turned on is the Sidebar view."""
    view = saved_view if saved_view in dict(VIEWS) else 'modern'
    return 'sidebar' if view == 'modern' and (layout or {}).get('beta') else view
