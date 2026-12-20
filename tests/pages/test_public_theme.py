# /tests/pages/test_public_theme.py
# The public stylesheets: balanced rules, every theme variable used is defined in css/base/variables.css for all three themes (Day, Night, Eye comfort), keyboard focus and print rules exist, and main.css loads every stylesheet.
import re
from page_fixture import exported


def test_theme_variables_resolve(exported):
    css_dir = exported / 'css'
    files = {p.relative_to(css_dir).as_posix(): p.read_text(encoding='utf8') for p in css_dir.rglob('*.css')}
    for name, text in files.items():
        assert text.count('{') == text.count('}'), name
    variables = files['base/variables.css']
    blocks = {name: re.search(pattern + r'\s*\{(.*?)\n\}', variables, re.S) for name, pattern in
              (('day', r':root'), ('dark', r'\[data-theme="dark"\]'), ('comfort', r'\[data-theme="comfort"\]'))}
    assert all(blocks.values()), 'each theme has its own block'
    defined = set(re.findall(r'(--[\w-]+)\s*:', '\n'.join(files.values())))
    used = set(re.findall(r'var\((--[\w-]+)\s*\)', '\n'.join(files.values())))   # uses without a fallback value
    assert used <= defined, sorted(used - defined)
    every = '\n'.join(files.values())
    assert ':focus-visible' in every and '@media print' in every
    imported = set(re.findall(r'@import url\("?([\w/.-]+\.css)"?\)', files['main.css']))
    assert imported >= {name for name in files if name != 'main.css'} - {n for n in files if n.startswith('vendor/')}, 'main.css loads every stylesheet'
