# /tests/html_fixture.py
"""Static contracts complement, rather than replace, real browser/WCAG tests."""
from html.parser import HTMLParser
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]

class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags=[]
    def handle_starttag(self, tag, attrs):
        self.tags.append((tag,dict(attrs)))
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)


