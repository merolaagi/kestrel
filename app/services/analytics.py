"""Aggregations over usage, always scoped to what the signed-in principal may see."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.orm import Session as DB

from ..auth import Principal
from ..models import (Budget, Company, Department, ModelPrice, Outcome, Person, RoiGoal, UsageEvent, utcnow)

U = UsageEvent


def month_key(d: datetime | None = None) -> str:
    return (d or utcnow()).strftime("%Y-%m")


def month_start(d: datetime | None = None) -> datetime:
    d = d or utcnow()
    return datetime(d.year, d.month, 1)


def scope(db: DB, pr: Principal, company_id: int | None = None, dept_id: int | None = None) -> list:
    """Conditions on UsageEvent for this principal plus the requested narrowing. 403 if outside scope."""
    conds = []
    cf = pr.company_filter()
    if company_id is not None:
        if not pr.can_see_company(company_id):
            raise HTTPException(403, "Outside your scope")
        conds.append(U.company_id == company_id)
    elif cf is not None:
        conds.append(U.company_id == cf)
    if dept_id is not None:
        dept = db.get(Department, dept_id)
        if not pr.can_see_dept(dept):
            raise HTTPException(403, "Outside your scope")
        conds.append(U.department_id == dept_id)
    elif pr.dept_filter() is not None:
        conds.append(U.department_id == pr.dept_filter())
    if pr.person_filter() is not None:
        conds.append(U.person_id == pr.person_filter())
    return conds


def _window(days: int) -> tuple[datetime, datetime, datetime]:
    days = max(1, min(int(days), 365))
    end = utcnow()
    start = end - timedelta(days=days)
    prev = start - timedelta(days=days)
    return prev, start, end


def summary(db: DB, pr: Principal, days=30, company_id=None, dept_id=None) -> dict:
    conds = scope(db, pr, company_id, dept_id)
    prev, start, end = _window(days)

    def agg(a, b):
        row = db.execute(select(
            func.count(U.id), func.coalesce(func.sum(U.cost_usd), 0.0),
            func.coalesce(func.sum(U.input_tokens + U.output_tokens), 0),
            func.count(distinct(U.person_id)), func.coalesce(func.sum(U.bytes_in + U.bytes_out), 0),
            func.coalesce(func.sum(case((U.status != "ok", 1), else_=0)), 0),
            func.coalesce(func.avg(U.latency_ms), 0.0),
        ).where(and_(*conds, U.ts >= a, U.ts < b))).one()
        return {"calls": int(row[0]), "cost": float(row[1]), "tokens": int(row[2]), "active_people": int(row[3]),
                "bytes": int(row[4]), "errors": int(row[5]), "avg_latency_ms": round(float(row[6]))}

    cur, old = agg(start, end), agg(prev, start)

    def delta(k):
        return None if not old[k] else round((cur[k] - old[k]) / old[k] * 100, 1)

    cur["delta"] = {k: delta(k) for k in ("calls", "cost", "tokens", "active_people")}
    cur["days"] = days
    cur["models"] = int(db.scalar(select(func.count(distinct(U.model))).where(and_(*conds, U.ts >= start))) or 0)
    return cur


def daily(db: DB, pr: Principal, days=30, company_id=None, dept_id=None) -> dict:
    conds = scope(db, pr, company_id, dept_id)
    _, start, _ = _window(days)
    day = func.date(U.ts)
    rows = db.execute(select(day, func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens), func.count(U.id))
                      .where(and_(*conds, U.ts >= start)).group_by(day).order_by(day)).all()
    have = {str(r[0]): r for r in rows}
    x, cost, tok, calls = [], [], [], []
    for i in range(days, -1, -1):
        d = (utcnow() - timedelta(days=i)).date().isoformat()
        r = have.get(d)
        x.append(d[5:])
        cost.append(round(float(r[1]), 2) if r else 0)
        tok.append(int(r[2]) if r else 0)
        calls.append(int(r[3]) if r else 0)
    return {"x": x, "cost": cost, "tokens": tok, "calls": calls}


def breakdown(db: DB, pr: Principal, by: str, days=30, company_id=None, dept_id=None, limit=50) -> list[dict]:
    conds = scope(db, pr, company_id, dept_id)
    _, start, _ = _window(days)
    cols = {"model": U.model, "platform": U.platform, "task_type": U.task_type, "provider": U.provider}
    if by in cols:
        key = cols[by]
        q = select(key, func.count(U.id), func.sum(U.cost_usd), func.sum(U.input_tokens), func.sum(U.output_tokens),
                   func.count(distinct(U.person_id)), func.avg(U.latency_ms), func.sum(U.bytes_in + U.bytes_out)) \
            .where(and_(*conds, U.ts >= start)).group_by(key)
        rows = db.execute(q).all()
        out = [{"key": r[0] or "—", "calls": r[1], "cost": round(float(r[2] or 0), 2), "input_tokens": int(r[3] or 0),
                "output_tokens": int(r[4] or 0), "people": r[5], "avg_latency_ms": round(float(r[6] or 0)),
                "bytes": int(r[7] or 0)} for r in rows]
        if by == "model":
            meta = {m.model: m for m in db.scalars(select(ModelPrice))}
            for o in out:
                m = meta.get(o["key"])
                o["provider"] = m.provider if m else ""
                o["tier"] = m.tier if m else ""
        return sorted(out, key=lambda o: -o["cost"])[:limit]
    raise HTTPException(400, f"Unknown breakdown {by}")


def departments(db: DB, pr: Principal, company_id: int | None, days=30) -> list[dict]:
    """Department table with spend, MTD vs budget and ROI progress."""
    cf = company_id if company_id is not None else pr.company_filter()
    if cf is not None and not pr.can_see_company(cf):
        raise HTTPException(403, "Outside your scope")
    q = select(Department)
    if cf is not None:
        q = q.where(Department.company_id == cf)
    if pr.dept_filter() is not None:
        q = q.where(Department.id == pr.dept_filter())
    depts = list(db.scalars(q.order_by(Department.company_id, Department.name)))
    if not depts:
        return []
    ids = [d.id for d in depts]
    _, start, _ = _window(days)
    ms, mk = month_start(), month_key()

    def per(where_extra, *cols):
        return {r[0]: r[1:] for r in db.execute(select(U.department_id, *cols).where(
            and_(U.department_id.in_(ids), *where_extra)).group_by(U.department_id))}

    win = per([U.ts >= start], func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens),
              func.count(distinct(U.person_id)), func.count(U.id))
    mtd = per([U.ts >= ms], func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens))
    heads = {r[0]: r[1] for r in db.execute(select(Person.department_id, func.count(Person.id))
                                            .where(Person.department_id.in_(ids), Person.active.is_(True))
                                            .group_by(Person.department_id))}
    budgets = {b.department_id: b for b in db.scalars(select(Budget).where(Budget.department_id.in_(ids), Budget.month == mk))}
    goals = {g.department_id: g for g in db.scalars(select(RoiGoal).where(RoiGoal.department_id.in_(ids),
                                                                          RoiGoal.month == mk, RoiGoal.active.is_(True)))}
    value = {r[0]: float(r[1] or 0) for r in db.execute(select(Outcome.department_id, func.sum(Outcome.value_usd))
                                                         .where(Outcome.department_id.in_(ids), Outcome.ts >= ms)
                                                         .group_by(Outcome.department_id))}
    companies = {c.id: c.name for c in db.scalars(select(Company).where(Company.id.in_({d.company_id for d in depts})))}
    out = []
    for d in depts:
        w = win.get(d.id, (0, 0, 0, 0))
        m = mtd.get(d.id, (0, 0))
        b, g = budgets.get(d.id), goals.get(d.id)
        spend_mtd = float(m[0] or 0)
        out.append({
            "id": d.id, "name": d.name, "kind": d.kind, "company_id": d.company_id, "company": companies.get(d.company_id, ""),
            "headcount": heads.get(d.id, 0), "active_people": int(w[2] or 0),
            "cost": round(float(w[0] or 0), 2), "tokens": int(w[1] or 0), "calls": int(w[3] or 0),
            "mtd_cost": round(spend_mtd, 2), "mtd_tokens": int(m[1] or 0),
            "budget": round(b.limit_usd, 2) if b else None, "hard_cap": bool(b and b.hard_cap),
            "budget_pct": round(spend_mtd / b.limit_usd * 100, 1) if b and b.limit_usd else None,
            "goal": roi_progress(g, spend_mtd, int(m[1] or 0), value.get(d.id, 0.0), db) if g else None,
            "mtd_value": round(value.get(d.id, 0.0), 2),
        })
    return out


def roi_progress(g: RoiGoal, spend: float, tokens: int, value: float, db: DB | None = None) -> dict:
    if g.metric == "value_per_dollar":
        actual = value / spend if spend else 0.0
    elif g.metric == "hours_saved":
        hours = 0.0
        if db is not None:
            hours = float(db.scalar(select(func.coalesce(func.sum(Outcome.quantity), 0.0)).where(
                Outcome.department_id == g.department_id, Outcome.kind == "hours_saved",
                Outcome.ts >= month_start())) or 0)
        actual = hours
    elif g.metric == "value_per_mtok":
        actual = value / (tokens / 1e6) if tokens else 0.0
    else:
        actual = 0.0
    return {"id": g.id, "name": g.name, "metric": g.metric, "target": g.target, "actual": round(actual, 2),
            "pct": round(actual / g.target * 100, 1) if g.target else None, "hourly_rate_usd": g.hourly_rate_usd}


def companies(db: DB, pr: Principal, days=30) -> list[dict]:
    q = select(Company).order_by(Company.name)
    if pr.company_filter() is not None:
        q = q.where(Company.id == pr.company_filter())
    cos = list(db.scalars(q))
    _, start, _ = _window(days)
    ids = [c.id for c in cos]
    win = {r[0]: r[1:] for r in db.execute(select(U.company_id, func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens),
                                                  func.count(distinct(U.person_id)), func.count(U.id), func.min(U.ts))
                                           .where(U.company_id.in_(ids), U.ts >= start).group_by(U.company_id))}
    first = {r[0]: r[1] for r in db.execute(select(U.company_id, func.min(U.ts)).where(U.company_id.in_(ids)).group_by(U.company_id))}
    heads = {r[0]: r[1] for r in db.execute(select(Person.company_id, func.count(Person.id))
                                            .where(Person.company_id.in_(ids), Person.active.is_(True)).group_by(Person.company_id))}
    ndept = {r[0]: r[1] for r in db.execute(select(Department.company_id, func.count(Department.id))
                                            .where(Department.company_id.in_(ids)).group_by(Department.company_id))}
    out = []
    for c in cos:
        w = win.get(c.id, (0, 0, 0, 0, None))
        f = first.get(c.id)
        out.append({"id": c.id, "name": c.name, "industry": c.industry, "size_band": c.size_band,
                    "headcount": heads.get(c.id, 0), "departments": ndept.get(c.id, 0),
                    "cost": round(float(w[0] or 0), 2), "tokens": int(w[1] or 0), "active_people": int(w[2] or 0),
                    "calls": int(w[3] or 0), "first_usage": f.isoformat() if f else None,
                    "days_on_ai": (utcnow() - f).days if f else 0})
    return out


def people(db: DB, pr: Principal, dept_id: int | None, company_id: int | None, days=30, named=False) -> list[dict]:
    """Per-person rows. Names are only returned when `named` was authorised (and audited) by the caller."""
    conds = scope(db, pr, company_id, dept_id)
    _, start, _ = _window(days)
    rows = db.execute(select(U.person_id, func.count(U.id), func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens),
                             func.count(distinct(U.model)), func.count(distinct(U.task_type)), func.max(U.ts))
                      .where(and_(*conds, U.ts >= start, U.person_id.isnot(None))).group_by(U.person_id)).all()
    pids = [r[0] for r in rows]
    ppl = {p.id: p for p in db.scalars(select(Person).where(Person.id.in_(pids)))} if pids else {}
    vals = {r[0]: float(r[1] or 0) for r in db.execute(select(Outcome.person_id, func.sum(Outcome.value_usd))
                                                        .where(Outcome.person_id.in_(pids), Outcome.ts >= start)
                                                        .group_by(Outcome.person_id))} if pids else {}
    out = []
    for i, r in enumerate(sorted(rows, key=lambda r: -(r[2] or 0))):
        p = ppl.get(r[0])
        cost_ = float(r[2] or 0)
        v = vals.get(r[0], 0.0)
        row = {"rank": i + 1, "calls": r[1], "cost": round(cost_, 2), "tokens": int(r[3] or 0), "models": r[4],
               "task_types": r[5], "last_seen": r[6].isoformat() if r[6] else None, "value": round(v, 2),
               "value_per_dollar": round(v / cost_, 2) if cost_ else None}
        if named and p:
            row.update({"id": p.id, "name": p.name, "email": p.email, "title": p.title})
        else:
            row["label"] = f"Person {i + 1}"
        out.append(row)
    return out


def mtd_spend_for_dept(db: DB, dept_id: int) -> float:
    return float(db.scalar(select(func.coalesce(func.sum(U.cost_usd), 0.0)).where(
        U.department_id == dept_id, U.ts >= month_start())) or 0.0)
