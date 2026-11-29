"""The shared activity feed: one line per thing that happened, so people and agents stay in sync."""
from __future__ import annotations

import logging

from .db import SessionLocal
from .models import Activity

log = logging.getLogger("kestrel.activity")


def log_event(company_id: int | None, kind: str, text: str, actor: str = "", actor_type: str = "person", link: str = "",
              department_id: int | None = None, db=None) -> None:
    try:
        row = Activity(company_id=company_id, kind=kind, text=text[:500], actor=actor[:120], actor_type=actor_type,
                       link=link[:200], department_id=department_id)
        if db is not None:
            db.add(row)
            return
        with SessionLocal() as s:
            s.add(row)
            s.commit()
    except Exception:  # noqa: BLE001 - the feed must never break the action it describes
        log.exception("activity log failed")
