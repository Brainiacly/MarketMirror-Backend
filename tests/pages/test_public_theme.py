# /tests/pages/test_public_theme.py
# The public stylesheets: every variable used is defined, phone-first breakpoints, focus and print rules,
# one button style, and the fixed frame.
import re
from page_fixture import exported

FILES = ('base', 'layout', 'components', 'pages', 'responsive')


def test_theme_variables_resolve(exported):
    css = {name: (exported / 'css' / f'{name}.css').read_text(encoding='utf8') for name in FILES}
    every = '\n'.join(css.values())
    assert every.count('{') == every.count('}') and '@import' not in every
    definitions = set(re.findall(r'(--[\w-]+)\s*:', css['base']))
    assert set(re.findall(r'var\((--[\w-]+)', every)) <= definitions
    assert ':focus-visible' in every and '@media print' in css['responsive']
    # Mobile first: only min-width breakpoints, phone styles are the defaults.
    assert re.findall(r'@media \((min|max)-width', every) == ['min', 'min', 'min']
    assert 'grid-template-rows: auto 1fr auto' in css['base'] and '.frame { overflow-y: auto;' in css['layout']
    assert len(re.findall(r'^\.btn \{', css['components'], re.M)) == 1
