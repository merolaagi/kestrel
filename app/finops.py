"""FinOps agent: routes simple work to economy models when a company allows it, measures what that saved,
and files findings (savings left on the table, spend spikes, idle keys) for people to approve."""
from __future__ import annotations

import logging
import statistics
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .db import SessionLocal
from .gateway import providers as P
from .models import AgentRun, ApiKey, Company, Department, Finding, ModelPrice, Person, Policy, UsageEvent as U, utcnow
from .pricing import TIER_ORDER, cost
from .services.analytics import month_key, month_start

log = logging.getLogger("kestrel.finops")
SIMPLE_TASKS = ("summarize", "translation", "chat", "data_extraction")


def economy_for(db: DB, mp: ModelPrice, route_map: dict | None, configured_only: bool = True) -> ModelPrice | None:
    """The cheaper model to use instead of mp: the company's own mapping first, else the cheapest enabled,
    configured economy model from the same provider."""
    target = (route_map or {}).get(mp.model)
    if target:
        t = db.scalar(select(ModelPrice).where(ModelPrice.model == target, ModelPrice.enabled.is_(True)))
        if t and P.configured(t.provider):
            return t
    rows = [m for m in db.scalars(select(ModelPrice).where(ModelPrice.provider == mp.provider, ModelPrice.enabled.is_(True),
                                                             ModelPrice.tier == "economy")) if not configured_only or P.configured(m.provider)]
    return min(rows, key=lambda m: m.input_per_m + m.output_per_m) if rows else None


def route(company_id: int | None, model: str, task: str) -> tuple[str, str]:
    """(model to call, model originally asked for or '') for one call."""
    if not company_id or task not in SIMPLE_TASKS:
        return model, ""
    with SessionLocal() as db:
        pol = db.scalar(select(Policy).where(Policy.company_id == company_id))
        if not pol or not pol.auto_route:
            return model, ""
        mp = db.scalar(select(ModelPrice).where(ModelPrice.model == model))
        if not mp or TIER_ORDER.get(mp.tier, 0) < TIER_ORDER["frontier"]:
            return model, ""
        eco = economy_for(db, mp, pol.route_map)
        return (eco.model, model) if eco and eco.model != model else (model, "")


def savings(db: DB, company_id: int | None, days: int = 30) -> dict:
    """Realised savings from routing, and the opportunity still open (simple work on frontier models)."""
    since = utcnow() - timedelta(days=days)
    prices = {m.model: m for m in db.scalars(select(ModelPrice))}
    q = select(U.model, U.routed_from, U.input_tokens, U.output_tokens, U.cost_usd).where(U.ts >= since, U.routed_from != "")
    if company_id:
        q = q.where(U.company_id == company_id)
    saved = sum(max(0.0, cost(prices.get(f), ti, to) - c) for m, f, ti, to, c in db.execute(q))
    frontier = [m for m, p in prices.items() if p.tier == "frontier"]
    q2 = select(U.model, func.sum(U.input_tokens), func.sum(U.output_tokens), func.sum(U.cost_usd)).where(
        U.ts >= since, U.task_type.in_(SIMPLE_TASKS), U.model.in_(frontier), U.status == "ok").group_by(U.model)
    if company_id:
        q2 = q2.where(U.company_id == company_id)
    open_ = 0.0
    for m, ti, to, c in db.execute(q2):
        eco = economy_for(db, prices[m], None, configured_only=False) if m in prices else None  # what it would cost, keys or not
        if eco:
            open_ += max(0.0, float(c or 0) - cost(eco, int(ti or 0), int(to or 0)))
    return {"saved_usd": round(saved, 2), "opportunity_usd": round(open_, 2), "days": days}


def run(db: DB, triggered_by: int | None = None) -> AgentRun:
    ar = AgentRun(agent="finops", triggered_by=triggered_by)
    db.add(ar)
    db.commit()
    mk, ms = month_key(), month_start()
    seen = {k for (k,) in db.execute(select(Finding.dedupe_key).where(Finding.ts >= ms, Finding.agent == "finops"))}
    filed = 0

    def file(**kw):
        nonlocal filed
        if kw["dedupe_key"] in seen:
            return
        seen.add(kw["dedupe_key"])
        db.add(Finding(agent="finops", **kw))
        filed += 1

    try:
        now = utcnow()
        for co in db.scalars(select(Company).where(Company.status == "active")):
            pol = db.scalar(select(Policy).where(Policy.company_id == co.id))
            sv = savings(db, co.id, 30)
            if sv["opportunity_usd"] >= 10 and not (pol and pol.auto_route):
                file(company_id=co.id, severity="info", kind="finops_routing", dedupe_key=f"finops_routing:{co.id}:{mk}",
                     title=f"{co.name} could save about ${sv['opportunity_usd']:,.0f}/month by routing simple work to economy models",
                     body=("Summaries, translation, chat and data extraction went to frontier-priced models in the last 30 days. "
                           "Approving turns on auto-routing: for those task tags only, the gateway and Studio send the call to the "
                           "cheapest economy model from the same provider, and every routed call records what it saved."),
                     action={"type": "enable_auto_route", "company_id": co.id})
            for d in db.scalars(select(Department).where(Department.company_id == co.id)):
                days = [float(c or 0) for (c,) in db.execute(
                    select(func.sum(U.cost_usd)).where(U.department_id == d.id, U.ts >= now - timedelta(days=15), U.ts < now - timedelta(days=1))
                    .group_by(func.date(U.ts)))]
                today = float(db.scalar(select(func.coalesce(func.sum(U.cost_usd), 0.0)).where(
                    U.department_id == d.id, U.ts >= now - timedelta(days=1))) or 0)
                if len(days) >= 5:
                    med = statistics.median(days)
                    if med > 1 and today > 3 * med:
                        file(company_id=co.id, department_id=d.id, severity="warn", kind="finops_spike",
                             dedupe_key=f"finops_spike:{d.id}:{now.date()}",
                             title=f"{d.name} at {co.name} spent ${today:,.0f} in 24 hours, {today / med:.1f}× its usual day",
                             body=f"Typical day over the last two weeks: ${med:,.0f}. Check the Spend page by model and person for the source.")
            idle = list(db.scalars(select(ApiKey).join(Person, Person.id == ApiKey.person_id).where(
                Person.company_id == co.id, ApiKey.revoked_at.is_(None),
                func.coalesce(ApiKey.last_used_at, ApiKey.created_at) < now - timedelta(days=60))))
            if len(idle) >= 3:
                file(company_id=co.id, severity="info", kind="finops_idle_keys", dedupe_key=f"finops_idle_keys:{co.id}:{mk}",
                     title=f"{len(idle)} gateway keys at {co.name} have not been used for 60 days",
                     body="Unused keys are risk without benefit. Approving revokes them; owners can create new ones any time.",
                     action={"type": "revoke_keys", "company_id": co.id, "key_ids": [k.id for k in idle][:200]})
        db.commit()
        ar.status, ar.summary = "ok", f"Filed {filed} new findings"
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.exception("finops run failed")
        ar.status, ar.summary = "error", f"{type(e).__name__}: {e}"[:500]
    ar.finished_at = utcnow()
    db.add(ar)
    db.commit()
    return ar
