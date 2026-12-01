"""Drill-down: open any number on any page and see what is behind it.

One endpoint answers "what made up this figure?" for any slice of usage: a company, department, person, model,
provider, platform, kind of work, project, key, status or day. It returns the slice's totals, its trend, what it
splits into (each split is itself drillable) and the most recent calls, so the UI can keep clicking deeper.

Privacy follows the rest of Kestrel: usage is limited to the viewer's scope, people are named only when the viewer
may name individuals (and opening one person is written to the audit log), and projects are named and linked only
when the viewer may open them."""
from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.orm import Session as DB

from .auth import Principal, audit, current
from .db import get_db
from .models import ApiKey, Build, Company, Department, ModelPrice, Outcome, Person, UsageEvent as U, utcnow
from .services.analytics import scope

api = APIRouter(prefix="/api")
_REASON: ContextVar[str] = ContextVar("drill_reason", default="")

DIMS = {"company": U.company_id, "department": U.department_id, "person": U.person_id, "model": U.model,
        "provider": U.provider, "platform": U.platform, "task_type": U.task_type, "build": U.build_id,
        "key": U.api_key_id, "status": U.status}
NAMES = {"company": "Company", "department": "Department", "person": "Person", "model": "Model", "provider": "Provider",
         "platform": "Platform", "task_type": "Kind of work", "build": "Project", "key": "Key", "status": "Outcome of the call",
         "day": "Day"}
SPLITS = ("department", "model", "build", "task_type", "platform", "person", "status")


def _int(key: str) -> int:
    try:
        return int(key)
    except ValueError:
        raise HTTPException(400, "Bad key")


def _can_open(pr: Principal, b: Build) -> bool:
    from .studio_api import can_view
    return can_view(pr, b)


def _filter(db: DB, pr: Principal, dim: str, key: str, names: bool) -> tuple[list, str, str, list]:
    """Conditions for the slice, its title and subtitle, and links to the places the slice lives."""
    links = []
    if dim == "all":
        return [], "Everything in view", "All usage in the current scope", links
    if dim == "day":
        try:
            d0 = datetime.fromisoformat(key[:10])
        except ValueError:
            raise HTTPException(400, "Bad day")
        return [U.ts >= d0, U.ts < d0 + timedelta(days=1)], d0.strftime("%a %d %b %Y"), "Every call that day", links
    if dim not in DIMS:
        raise HTTPException(400, f"Can't open {dim}")
    col = DIMS[dim]
    if dim == "company":
        c = db.get(Company, _int(key))
        if c is None or not pr.can_see_company(c.id):
            raise HTTPException(404, "Company not found")
        links.append({"label": "Look at this company everywhere", "scope_company": c.id})
        return [col == c.id], c.name, f"{c.industry or 'Company'} · {c.size_band or ''}".strip(" ·"), links
    if dim == "department":
        d = db.get(Department, _int(key))
        if d is None or not pr.can_see_dept(d):
            raise HTTPException(404, "Department not found")
        links.append({"label": "Open the department", "go": "departments", "dept": d.id, "company": d.company_id})
        links.append({"label": "ROI and outcomes", "go": "roi", "dept": d.id, "company": d.company_id})
        co = db.get(Company, d.company_id)
        return [col == d.id], d.name, f"Department · {co.name if co else ''}", links
    if dim == "person":
        p = db.get(Person, _int(key))
        if p is None:
            raise HTTPException(404, "Person not found")
        dept = db.get(Department, p.department_id) if p.department_id else None
        if p.id != pr.id and not (names and pr.can_see_company(p.company_id) and pr.can_name_individuals(dept)):
            raise HTTPException(403, "You can't look at one person's usage")
        if p.id != pr.id:
            audit(db, pr, "drill.person", "person", p.id, {"reason": _REASON.get() or "opened their usage"}, company_id=p.company_id)
            db.commit()
        if dept:
            links.append({"label": f"Their department: {dept.name}", "drill": ["department", str(dept.id)]})
        return [col == p.id], p.name, f"{p.title or p.email}{' · ' + dept.name if dept else ''}", links
    if dim == "build":
        b = db.get(Build, _int(key))
        if b is None or not _can_open(pr, b):
            raise HTTPException(404, "Project not found")
        links.append({"label": f"Open the {b.kind} in Studio", "build": b.id})
        return [col == b.id], b.name, f"{b.kind.capitalize()} · {b.status} · seen by {b.visibility}", links
    if dim == "key":
        k = db.get(ApiKey, _int(key))
        if k is None:
            raise HTTPException(404, "Key not found")
        owner = db.get(Person, k.person_id) if k.person_id else None
        if not (pr.id == k.person_id or (owner and pr.can_see_company(owner.company_id) and pr.role in ("owner", "company_admin"))):
            raise HTTPException(403, "Not your key")
        links.append({"label": "Keys", "go": "keys"})
        return [col == k.id], f"Key {k.name}", f"{k.prefix}… · {owner.name if owner else 'no owner'}", links
    if dim == "model":
        m = db.scalar(select(ModelPrice).where(ModelPrice.model == key))
        links.append({"label": "Models and prices", "go": "models"})
        sub = f"{m.provider} · {m.tier} · ${m.input_per_m:.2f} in / ${m.output_per_m:.2f} out per million tokens" if m else "Model"
        return [col == key], key, sub, links
    label = key.replace("_", " ")
    return [col == key], label or "—", NAMES[dim], links


def _rows(db: DB, conds: list, col, limit=12) -> list:
    return db.execute(select(col, func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens), func.count(U.id))
                      .where(and_(*conds)).group_by(col).order_by(func.sum(U.cost_usd).desc()).limit(limit)).all()


@api.get("/drill")
def drill(dim: str, key: str, days: int = Query(30, ge=1, le=365), company_id: int | None = None, dept_id: int | None = None,
          names: bool = False, within: str = "", reason: str = Query("", max_length=300),
          pr: Principal = Depends(current), db: DB = Depends(get_db)):
    """`names` is sent only after the viewer revealed names on People (with a reason, audited); without it people stay anonymous."""
    if dim == "company":
        company_id = None
    if dim == "department":
        dept_id = None
    _REASON.set(reason.strip())
    path = [p.split(":", 1) for p in within.split(",") if ":" in p][:6]
    if any(d == "company" for d, _ in path):
        company_id = None
    if any(d == "department" for d, _ in path):
        dept_id = None
    base = scope(db, pr, company_id, dept_id)
    for d_, k_ in path:
        base = base + _filter(db, pr, d_, k_, names)[0]
    slice_, title, sub, links = _filter(db, pr, dim, key, names)
    now = utcnow()
    start = now - timedelta(days=days)
    in_day = dim == "day" or any(d == "day" for d, _ in path)
    conds = base + slice_ + ([] if in_day else [U.ts >= start])
    used = {dim} | {d for d, _ in path}

    k = db.execute(select(func.count(U.id), func.coalesce(func.sum(U.cost_usd), 0.0), func.coalesce(func.sum(U.input_tokens + U.output_tokens), 0),
                          func.count(distinct(U.person_id)), func.coalesce(func.sum(case((U.status != "ok", 1), else_=0)), 0),
                          func.coalesce(func.avg(U.latency_ms), 0.0), func.count(distinct(U.model)), func.count(distinct(U.build_id)))
                   .where(and_(*conds))).one()
    kpis = {"calls": int(k[0]), "cost": round(float(k[1]), 2), "tokens": int(k[2]), "people": int(k[3]), "errors": int(k[4]),
            "avg_latency_ms": round(float(k[5])), "models": int(k[6]), "projects": int(k[7])}
    if dim in ("department", "person", "company") and not path:
        if dim == "company":
            oc = Outcome.department_id.in_(select(Department.id).where(Department.company_id == _int(key)))
        else:
            oc = {"department": Outcome.department_id, "person": Outcome.person_id}[dim] == _int(key)
        kpis["value"] = round(float(db.scalar(select(func.coalesce(func.sum(Outcome.value_usd), 0.0))
                                              .where(oc, Outcome.ts >= start)) or 0), 2)

    # trend: per hour for a day, per day otherwise
    if in_day:
        hour = func.strftime("%H", U.ts)
        have = {str(h): (c, t) for h, c, t in db.execute(select(hour, func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens))
                                                         .where(and_(*conds)).group_by(hour))}
        xs = [f"{h:02d}" for h in range(24)]
        trend = {"x": [x + ":00" for x in xs], "keys": [], "cost": [round(float(have.get(x, (0, 0))[0] or 0), 2) for x in xs],
                 "tokens": [int(have.get(x, (0, 0))[1] or 0) for x in xs], "unit": "hour"}
    else:
        day = func.date(U.ts)
        have = {str(d): (c, t) for d, c, t in db.execute(select(day, func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens))
                                                         .where(and_(*conds)).group_by(day))}
        keys = [(now - timedelta(days=i)).date().isoformat() for i in range(min(days, 90), -1, -1)]
        trend = {"x": [d[5:] for d in keys], "keys": keys, "cost": [round(float(have.get(d, (0, 0))[0] or 0), 2) for d in keys],
                 "tokens": [int(have.get(d, (0, 0))[1] or 0) for d in keys], "unit": "day"}

    depts = {d.id: d for d in db.scalars(select(Department))}
    can_name_any = pr.can_name_individuals() or pr.role == "dept_head" and pr.can_name_individuals(depts.get(pr.person.department_id))

    def label(dim_, v):
        if v is None:
            return None, "—", False
        if dim_ == "department":
            d = depts.get(v)
            return str(v), d.name if d else "—", d is not None and pr.can_see_dept(d)
        if dim_ == "build":
            b = db.get(Build, v)
            if b and _can_open(pr, b):
                return str(v), b.name, True
            return None, f"A private {b.kind}" if b else "Deleted project", False
        if dim_ == "person":
            p = db.get(Person, v)
            if p and (p.id == pr.id or (names and pr.can_name_individuals(depts.get(p.department_id)))):
                return str(v), p.name, True
            return None, None, False
        return str(v), str(v).replace("_", " ") if dim_ in ("task_type", "platform") else str(v), True

    splits = {}
    for s in SPLITS:
        if s in used:
            continue
        out, anon = [], 0
        for v, c, t, n in _rows(db, conds, DIMS[s]):
            kk, lab, ok = label(s, v)
            if s == "person" and lab is None:
                anon += 1
                lab = f"Person {anon}"
            out.append({"key": kk, "label": lab, "cost": round(float(c or 0), 2), "tokens": int(t or 0), "calls": n, "open": bool(ok and kk)})
        if out and not (len(out) == 1 and out[0]["label"] in ("—", "ok") and s in ("status", "build")):
            splits[s] = out

    recent = []
    for e in db.scalars(select(U).where(and_(*conds)).order_by(U.id.desc()).limit(40)):
        dk, dl, dok = label("department", e.department_id)
        bk, bl, bok = label("build", e.build_id) if e.build_id else (None, "", False)
        pk, pl, pok = label("person", e.person_id) if e.person_id else (None, None, False)
        recent.append({"id": e.id, "ts": e.ts.isoformat(), "model": e.model, "provider": e.provider, "platform": e.platform,
                       "task_type": e.task_type, "tokens": e.input_tokens + e.output_tokens, "input_tokens": e.input_tokens,
                       "output_tokens": e.output_tokens, "cost": round(e.cost_usd, 4), "latency_ms": e.latency_ms, "status": e.status,
                       "error": e.error, "source": e.source, "routed_from": e.routed_from, "request_id": e.request_id,
                       "department": {"id": dk if dok else None, "name": dl}, "project": {"id": bk if bok else None, "name": bl},
                       "person": {"id": pk if pok else None, "name": pl}})
    return {"dim": dim, "key": key, "kind": NAMES.get(dim, dim), "title": title, "sub": sub, "days": days, "links": links,
            "kpis": kpis, "trend": trend, "splits": splits, "recent": recent, "names_hidden": not names, "can_reveal": bool(can_name_any)}
