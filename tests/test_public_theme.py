# /tests/test_public_theme.py
# Check the shared palette and imported page styles without a browser.
import re
from page_fixture import exported


def test_theme_variables_resolve(exported):
    main_style = (exported / 'style.css').read_text(encoding='utf8')
    assert ':root {' in main_style
    definitions = set(re.findall(r'(--[\w-]+)\s*:', main_style))
    assert {'--bg', '--panel', '--text', '--control-height', '--color-header-start'} <= definitions
    imports = re.findall(r'@import url\("([^"\n]+)"\);', main_style)
    assert imports and len(imports) == len(set(imports))
    assert all((exported / name).is_file() for name in imports)
    assert len(imports) == len(list((exported / 'css').glob('*.css')))
    for name in imports:
        stylesheet = (exported / name).read_text(encoding='utf8')
        references = set(re.findall(r'var\((--[\w-]+)', stylesheet))
        assert references <= definitions, (name, references - definitions)
        assert not re.search(r'#[\da-fA-F]{3,8}\b', stylesheet), name
