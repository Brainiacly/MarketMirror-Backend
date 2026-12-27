# /tests/admin/test_national_and_pictures_edges.py
# The less common paths of national numbers, pictures and chart colors: failed downloads, part years, refused choices.
import io
import pytest
import requests
from test_admin_pages import repo  # noqa: F401
from marketmirror.finance import national_values
from marketmirror.web import page_items, chart_colors


class Reply:
    def __init__(self, data=None, code=200, fail=None):
        self.data, self.status_code, self.fail = data, code, fail
    def json(self):
        if self.fail:
            raise ValueError('bad reply')
        return self.data
    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


def test_census_years_that_fail_are_skipped_and_odd_values_left_out():
    replies = {2019: Reply([['B25103_001E', 'B25077_001E', 'us'], ['2500', '250000', '1']]), 2021: Reply(fail=True),
               2022: Reply([['B25103_001E', 'B25077_001E', 'us'], ['0', '250000', '1']]), 2023: Reply(code=500)}
    def get(url, params=None, **_):
        year = int(url.split('/data/')[1][:4])
        if year == 2018:
            raise requests.ConnectionError('down')
        return replies.get(year, Reply(code=404))
    assert national_values.census_tax('k', get, first=2018, last=2023) == {'2019': 0.01}


def test_renters_insurance_needs_full_years_and_falls_back_to_the_newest_year(monkeypatch):
    monkeypatch.setattr('marketmirror.data.providers.pace_fred', lambda: None)
    part = {'observations': [{'date': '2026-01-01', 'value': '120'}, {'date': 'bad'}, {'date': '2026-02-01', 'value': '.'}]}
    assert national_values.renters_insurance('k', 240, lambda *a, **k: Reply(part)) == {}
    full = {'observations': [{'date': f'2023-{m:02d}-01', 'value': '100'} for m in range(1, 13)] + [{'date': f'2024-{m:02d}-01', 'value': '110'} for m in range(1, 13)]}
    assert national_values.renters_insurance('k', 240, lambda *a, **k: Reply(full)) == {'2023': round(240 * 100 / 110, 2), '2024': 240.0}


def test_refresh_without_keys_or_with_failures_keeps_old_numbers_and_says_why(repo, monkeypatch):  # noqa: F811
    monkeypatch.delenv(national_values.CENSUS_KEY, raising=False)
    monkeypatch.delenv('MM_FRED_API_KEY', raising=False)
    monkeypatch.setattr('marketmirror.core.secrets.get', lambda name, root=None: '')
    monkeypatch.setattr('marketmirror.core.secrets.fred_key', lambda root=None: '')
    table = national_values.refresh(repo, get=lambda *a, **k: Reply(code=500))
    assert 'no Census key' in table['note'] and 'no FRED key' in table['note']
    monkeypatch.setattr('marketmirror.core.secrets.get', lambda name, root=None: 'c' * 40)
    monkeypatch.setattr('marketmirror.core.secrets.fred_key', lambda root=None: 'f' * 32)
    monkeypatch.setattr('marketmirror.data.providers.pace_fred', lambda: None)
    table = national_values.refresh(repo, get=lambda *a, **k: Reply(code=500))
    assert 'did not answer' in table['note'] and 'renters insurance: HTTP 500' in table['note']


def test_choosing_a_year_without_a_value_or_an_unknown_page_is_refused(repo):  # noqa: F811
    with pytest.raises(ValueError):
        national_values.save_sources(repo, {'src_tax': '1999'})
    assert national_values.chosen_value({}, 'latest') is None and national_values.chosen_value({'2020': .01}, 'latest') == .01
    with pytest.raises(ValueError, match='listed page'):
        page_items.set_picture(repo, 'nowhere', None)
    with pytest.raises(ValueError, match='no picture'):
        page_items.set_picture(repo, 'results', None)
    with pytest.raises(ValueError, match='listed page'):
        page_items.save(repo, 'nowhere', [], set(), {})
    with pytest.raises(ValueError, match='could not be read'):
        page_items.save(repo, 'home', ['points'], set(), {})
    with pytest.raises(ValueError, match='Only a picture slot'):
        page_items.save(repo, 'home', ['points', 'about', 'image'], set(), {'about': None})
    with pytest.raises(ValueError, match='archived or no longer stored'):
        page_items.save(repo, 'home', ['points', 'about', 'image'], set(), {'image': 999})


def test_pictures_that_are_too_small_or_misnamed_are_refused(repo):  # noqa: F811
    from PIL import Image
    tiny = io.BytesIO()
    Image.new('RGB', (8, 8)).save(tiny, 'PNG')
    with pytest.raises(ValueError, match='16 and 6,000'):
        page_items.upload(repo, 'Tiny', tiny.getvalue(), 'admin', 'A tiny square')
    with pytest.raises(ValueError, match='250 characters'):
        page_items.upload(repo, 'Long', tiny.getvalue(), 'admin', 'x' * 251)
    bmp = io.BytesIO()
    Image.new('RGB', (20, 20)).save(bmp, 'BMP')
    with pytest.raises(ValueError, match='PNG, JPEG, WebP or GIF'):
        page_items.upload(repo, 'Bitmap', bmp.getvalue(), 'admin', 'A bitmap picture')
    assert page_items.picture(repo, 12345) is None


def test_chart_colors_read_safely_without_a_database():
    assert chart_colors.load(object()) == {}
