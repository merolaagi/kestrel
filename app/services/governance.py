"""One place that decides whether a person may call a model right now, and records what the call cost.
The gateway and every Studio run (chat, agents, workflows, apps, Slack, Teams) go through here."""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Budget, ModelPrice, Person, Policy, UsageEvent
from ..pricing import TIER_ORDER, cost
from .analytics import month_key, mtd_spend_for_dept

log = logging.getLogger("kestrel.governance")


import contextvars

CURRENT_BUILD: contextvars.ContextVar[int | None] = contextvars.ContextVar("kestrel_build", default=None)
"""The project (build) a model call is made for, set while a build runs or an app is generated. Usage events carry it,
so a spike in tokens can be traced back to the project that caused it."""


class Blocked(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def policy_block(pol: Policy | None, m: ModelPrice) -> str | None:
    if pol is None:
        return None
    if m.model in (pol.blocked_models or []):
        return f"{m.model} is blocked by your company's policy"
    if pol.allowed_models and m.model not in pol.allowed_models:
        return f"{m.model} is not on your company's allowed list"
    if TIER_ORDER.get(m.tier, 0) > TIER_ORDER.get(pol.max_tier or "frontier", 3):
        return f"{m.model} is a {m.tier} model; your company allows up to {pol.max_tier}"
    return None


def admit(person: Person, model: str) -> ModelPrice:
    """Raise Blocked unless this person may use this model now. Returns the model's catalog row (detached)."""
    from ..gateway import providers as P
    with SessionLocal() as db:
        mp = db.scalar(select(ModelPrice).where(ModelPrice.model == model, ModelPrice.enabled.is_(True)))
        if mp is None:
            raise Blocked(404, "model_not_found", f"Unknown or disabled model '{model}'")
        db.expunge(mp)
        if person.company_id:
            why = policy_block(db.scalar(select(Policy).where(Policy.company_id == person.company_id)), mp)
            if why:
                raise Blocked(403, "policy_blocked", why)
        if person.department_id:
            b = db.scalar(select(Budget).where(Budget.department_id == person.department_id, Budget.month == month_key()))
            if b and b.hard_cap and mtd_spend_for_dept(db, person.department_id) >= b.limit_usd:
                raise Blocked(402, "budget_exhausted",
                              f"Your department's AI budget for {b.month} (${b.limit_usd:,.2f}) is used up")
    if not P.configured(mp.provider):
        raise Blocked(503, "provider_unavailable", f"Provider '{mp.provider}' is not set up (Settings → Providers)")
    return mp


def record(person: Person | None, company_id: int | None, model: str, provider: str, task: str, tin: int, tout: int,
           ms: int, platform: str, status: str = "ok", error: str = "", bytes_in: int = 0, bytes_out: int = 0,
           api_key_id: int | None = None, request_id: str = "", routed_from: str = "") -> float:
    """Write one usage event. Returns its cost. Never raises."""
    db = SessionLocal()
    try:
        mp = db.scalar(select(ModelPrice).where(ModelPrice.model == model))
        c = cost(mp, tin, tout) if status == "ok" else 0.0
        cid = company_id or (person.company_id if person else None)
        if cid is None:
            return c
        db.add(UsageEvent(company_id=cid, department_id=person.department_id if person else None,
                          person_id=person.id if person else None, api_key_id=api_key_id, platform=platform,
                          provider=provider, model=model, task_type=task, input_tokens=tin, output_tokens=tout,
                          cost_usd=c, latency_ms=ms, bytes_in=bytes_in, bytes_out=bytes_out, status=status,
                          request_id=request_id or "kst-" + uuid.uuid4().hex[:16], error=error[:300],
                          source="gateway" if platform == "gateway" else "studio", routed_from=routed_from,
                          build_id=CURRENT_BUILD.get()))
        db.commit()
        return c
    except Exception:  # noqa: BLE001
        log.exception("failed to record usage")
        db.rollback()
        return 0.0
    finally:
        db.close()


def usable_models() -> list[ModelPrice]:
    from ..gateway import providers as P
    with SessionLocal() as db:
        rows = list(db.scalars(select(ModelPrice).where(ModelPrice.enabled.is_(True)).order_by(ModelPrice.model)))
        for r in rows:
            db.expunge(r)
    return [m for m in rows if P.configured(m.provider)]


def pick_model(wanted: str | None, fallback_setting: str = "default_chat_model") -> str:
    """The wanted model if usable, else the configured default, else the best usable model, else simulated."""
    from .. import settings_store as S
    usable = {m.model: m for m in usable_models()}
    for m in (wanted, S.get(fallback_setting)):
        if m and m in usable:
            return m
    for tier in ("standard", "frontier", "economy", "local"):
        for m in usable.values():
            if m.tier == tier and m.provider != "simulated":
                return m.model
    return "kestrel-sim-large" if "kestrel-sim-large" in usable else (next(iter(usable), "kestrel-sim-large"))
