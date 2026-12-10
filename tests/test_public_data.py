# /tests/test_public_data.py
from sqlalchemy import create_engine
from marketmirror.repository import Repository, now
from marketmirror.public_api import overview
from marketmirror.public_data import SERIES


def make_repo():
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    for key, _, region, *_ in SERIES:
        if key == 'rate15':
            continue
        months = ['2020-01', '2020-03', '2022-01'] if key == 'cpi' else [f'2020-{month:02}' for month in range(1, 13)]
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=month,value=1.0) for month in months])
    return repo


def test_inventory_empty_model_and_years():
    repo=make_repo()
    try:
        result=overview(repo); sources={row['key']:row for row in result['sources']}
        assert set(sources)=={key for key,*_ in SERIES}
        assert result['model'] is None
        assert sources['rate15']['counts']=={} and sources['rate15']['first_actual'] is None
        assert sources['home']['years'][0]['verified']==12
        assert sources['cpi']['years'][1]['verified']==0
        assert '2020-02' in sources['cpi']['years'][0]['missing']
        assert '2021-12' in sources['cpi']['years'][1]['missing']
        assert sources['home']['forecast_through'] is None
    finally:repo.engine.dispose()


def test_inventory_model_coverage_and_escaping():
    repo=make_repo()
    try:
        repo.candidate(dict(id='approved',state='approved',metadata_json=dict(features=['home','rent'],first_month='2020-01',last_month='2023-12',train_through='2022-01',validation_through='2023-01',trained_at='2023'),artifact='private-model-path'))
        repo.candidate(dict(id='private-candidate',state='candidate',metadata_json=dict(features=['rate15'],trained_at='2024'),artifact='private-candidate-path'))
        result=overview(repo);model=result['model'];sources={row['key']:row for row in result['sources']}
        assert model['id']=='approved' and model['train_through']=='2022-01'
        assert sources['home']['used_by_approved'] is True and sources['rate15']['used_by_approved'] is False
        assert 'private-model-path' not in str(result) and 'private-candidate' not in str(result)
    finally:repo.engine.dispose()


def test_legacy_models_do_not_claim_dates():
    repo=make_repo()
    try:
        repo.candidate(dict(id='old',state='candidate',metadata_json={},artifact='private'))
        result=overview(repo)
        assert result['model'] is None and not any(row['used_by_approved'] for row in result['sources'])
    finally:repo.engine.dispose()


def test_readable_display_dates():
    from marketmirror.display_dates import display_dates
    assert display_dates('1975-10 to 2026-09') == 'October 1975 to September 2026'
    assert display_dates('2026-12-04T05:52:37Z') == 'December 4, 2026 at 5:52:37 AM UTC'
    assert display_dates('2026-12-04 20:48:21') == 'December 4, 2026 at 8:48:21 PM'
    assert display_dates('2026-12-04T12:00+00:00') == 'December 4, 2026 at 12:00 PM +00:00'
    assert display_dates('2026-12-04') == 'December 4, 2026'
    assert display_dates(None) == 'Not recorded'
    assert display_dates('No data / abc-2020-01 / 2020-13') == 'No data / abc-2020-01 / 2020-13'
