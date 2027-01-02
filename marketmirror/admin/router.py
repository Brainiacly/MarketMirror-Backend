# /marketmirror/admin/router.py
"""Builds the administrator site: one shared Context and one route module per section."""
from fastapi import APIRouter
from marketmirror.core import config
from marketmirror.admin.context import Context
from marketmirror.admin.pages import signin, dashboard, data, models, tests, recovery, alerts, settings, learn, training, messages, series, audit, search_page, designs_page

SECTIONS = (signin, dashboard, data, models, tests, recovery, alerts, settings, learn, training, messages, series, audit, search_page, designs_page)


def admin_router(root=None):
    router = APIRouter()
    ctx = Context(root or config.ROOT)
    for section in SECTIONS:
        section.register(router, ctx)
    router.context = ctx
    return router
