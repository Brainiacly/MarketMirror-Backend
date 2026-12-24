# /marketmirror/database/update.py
"""A model's state is not stored as a value: it is its newest decision (approved, rejected, retired or restored)."""
from datetime import datetime, timezone
from sqlalchemy import insert
from marketmirror.database.design import version_decisions

DECISION = {'approved': 'approved', 'rejected': 'rejected', 'retired': 'retired', 'restored': 'restored'}


def set_model_state(c, version, state, by=None, note=None, evaluation=None):
    if isinstance(by, str):
        from sqlalchemy import select
        from marketmirror.database.design import admins
        by = c.execute(select(admins.c.admin_id).where(admins.c.username == by)).scalar_one_or_none()
    c.execute(insert(version_decisions).values(version_id=version, evaluation_id=evaluation, decided_by=by, decision=DECISION[state],
                                               decided_at=datetime.now(timezone.utc).replace(tzinfo=None), note=note))
