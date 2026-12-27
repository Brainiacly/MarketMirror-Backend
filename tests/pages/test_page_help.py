# /tests/pages/test_page_help.py
# Help and User Support: how to use, frequently asked questions, and the problem report form (SUBMIT, CANCEL).
from page_fixture import exported, check_page, page_repo, page_client, browser_sites, browser_page, responsive, frame_holds, axe
from sqlalchemy import select
from marketmirror.database.design import alerts as notifications, problem_reports
import pytest


def test_problem_api(page_client, page_repo):
    assert page_client.post('/api/problem', json={'category': 'general', 'message': 'Fixture report'}).status_code == 201
    assert page_client.post('/api/problem', json={'category': 'general', 'message': ''}).status_code == 422
    assert len(page_repo.rows(select(notifications))) == 1 and page_repo.rows(select(problem_reports))[0]['message'] == 'Fixture report'
