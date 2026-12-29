# /tests/admin/test_audit_page.py
"""Score check pages: every tested model listed with its check, one model's forecasts on screen, and the same rows as a file."""
import sys
from pathlib import Path
from test_admin_pages import repo, client, processes, sign_in, model  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'forecasting'))
import test_evidence  # noqa: E402


def test_score_check_lists_tested_models_and_shows_every_forecast(client, repo, tmp_path, monkeypatch):
    sign_in(client)
    from marketmirror.admin.pages import audit
    from marketmirror.forecasting import evidence
    (tmp_path / 'root').mkdir()
    root, record = test_evidence.build(tmp_path / 'root')
    repo.candidate(dict(id=record['id'], state='candidate', artifact=record['artifact'], metadata_json=record['metadata_json'] | {'trained_at': '2026-12-01T00:00:00', 'tested_at': '2026-12-02T00:00:00'}))
    model(repo, 'b' * 32, 'candidate')  # not tested: not listed
    monkeypatch.setattr(audit, 'checked', lambda r, m: evidence.audit(root, m))
    page = client.get('/admin/audit').text
    assert 'Score check' in page and 'Tested models (1)' in page and 'All match' in page and f'/admin/models/{"a" * 32}/evidence' in page
    one = client.get(f'/admin/models/{"a" * 32}/evidence').text
    assert 'Every score was worked out again and matches the saved score.' in one and 'Worked example' in one and 'Home values (upper)' in one and 'Made after' in one
    assert 'LSTM vs baseline' in one and 'smaller miss' in one and 'Earlier periods won' in one
    assert client.get(f'/admin/models/{"b" * 32}/evidence').status_code == 404 and client.get('/admin/models/zz/evidence').status_code == 404
    file = client.get(f'/admin/models/{"a" * 32}/evidence.csv')
    assert file.status_code == 200 and file.text.startswith('forecast,unit,forecast_made_after') and file.text.count('\n') > 40
    detail = client.get(f'/admin/models/{"a" * 32}').text
    assert 'Check the scores' in detail and 'LSTM against the baseline' in detail and 'See every forecast behind these numbers' in detail
