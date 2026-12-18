# /tests/pages/test_public_theme.py
import re
from page_fixture import exported


def test_theme_variables_resolve(exported):
    root = exported / 'css'
    entry = (root / 'main.css').read_text(encoding='utf8')
    imports = re.findall(r'@import url\("([^"\n]+)"\);', entry)
    imports = [path.split('?', 1)[0] for path in imports]  # URLs may include a cache-busting version
    assert imports and all((root / path).is_file() for path in imports)
    css = {name: (root / name).read_text(encoding='utf8') for name in imports}
    every = '\n'.join(css.values())
    assert every.count('{') == every.count('}') and '@import' not in every
    definitions = set(re.findall(r'(--[\w-]+)\s*:', css['base/variables.css']))
    assert set(re.findall(r'var\((--[\w-]+)', every)) <= definitions
    assert ':focus-visible' in every and '@media print' in css['responsive/print.css']
    assert 'grid-template-rows: auto 1fr auto' in css['layout/frame.css']
    assert re.search(r'\.frame\s*\{[^}]*overflow-y: auto', css['layout/frame.css'])
    assert len(re.findall(r'^\.btn \{', every, re.M)) == 1  # one base declaration
