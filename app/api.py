"""JSON API for the dashboard. Every route resolves the signed-in Principal and checks scope."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .agents import actions, bystander, llm, scout
from .auth import Principal, audit, client_ip, current, require
from . import mailer
from .db import get_db
from .gateway import providers as P
from .models import (OUTCOME_KINDS, PLATFORMS, ROLES, TASK_TYPES, AgentRun, ApiKey, AuditLog, Budget, Company,
                     Department, Finding, ModelPrice, Outcome, Person, Policy, RoiGoal, Session, UsageEvent, utcnow)
from .pricing import cost
from .security import hash_password, new_api_key, verify_password  # noqa: F401
from .services import analytics as A
from .services.maturity import SIGNAL_HELP, WEIGHTS, company_maturity

api = APIRouter(prefix="/api")
ADMINS = ("owner", "company_admin")
MANAGERS = ("owner", "company_admin", "dept_head")


def _dept(db: DB, pr: Principal, dept_id: int, manage=False) -> Department:
    d = db.get(Department, dept_id)
    if d is None or not pr.can_see_dept(d):
        raise HTTPException(404, "Department not found")
    if manage and not pr.can_manage_dept(d):
        raise HTTPException(403, "You cannot change this department")
    return d


def _company(db: DB, pr: Principal, cid: int) -> Company:
    c = db.get(Company, cid)
    if c is None or not pr.can_see_company(cid):
        raise HTTPException(404, "Company not found")
    return c


# ------------------------------------------------------------------ me
class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=10, max_length=200)


@api.post("/me/password")
def change_password(body: PasswordIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    p = db.get(Person, pr.id)
    if not verify_password(body.current, p.password_hash):
        raise HTTPException(400, "Current password is wrong")
    p.password_hash = hash_password(body.new)
    db.execute(Session.__table__.delete().where(Session.person_id == p.id, Session.id != (pr.session.id if pr.session else -1)))
    audit(db, pr, "auth.password_changed", "person", p.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}


class EmailChangeIn(BaseModel):
    password: str = Field(max_length=200)
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@api.post("/me/email")
def change_email(body: EmailChangeIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    p = db.get(Person, pr.id)
    if not verify_password(body.password, p.password_hash):
        raise HTTPException(400, "Password is wrong")
    new = body.email.strip().lower()
    if db.scalar(select(Person).where(func.lower(Person.email) == new, Person.id != p.id)):
        raise HTTPException(409, "That email is already used")
    old, p.email = p.email, new
    audit(db, pr, "auth.email_changed", "person", p.id, {"from": old, "to": new}, ip=client_ip(request))
    db.commit()
    return {"ok": True}


def _needs_2fa(db: DB, p: Person) -> bool:
    if p.totp_enabled or not p.company_id:
        return False
    pol = db.scalar(select(Policy).where(Policy.company_id == p.company_id))
    return bool(pol and pol.require_2fa and p.signup_source != "sso")


@api.get("/me")
def me(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    p = pr.person
    co = db.get(Company, p.company_id) if p.company_id else None
    de = db.get(Department, p.department_id) if p.department_id else None
    return {"id": p.id, "name": p.name, "email": p.email, "title": p.title, "role": p.role,
            "company": {"id": co.id, "name": co.name} if co else None,
            "department": {"id": de.id, "name": de.name} if de else None,
            "csrf": pr.session.csrf if pr.session else "", "helper_llm": llm.available(), "email_enabled": mailer.enabled(),
            "two_factor": bool(p.totp_enabled), "must_enroll_2fa": _needs_2fa(db, p),
            "providers": {pv: P.configured(pv) for pv in ("anthropic", "openai", "google", "openrouter", "ollama", "simulated")},
            "can": {"name_individuals": pr.can_name_individuals(de) if pr.role == "dept_head" else pr.can_name_individuals(),
                    "manage": pr.role in MANAGERS, "admin": pr.role in ADMINS, "owner": pr.is_owner}}


@api.get("/scope")
def scope(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    q = select(Company).order_by(Company.name)
    if pr.company_filter() is not None:
        q = q.where(Company.id == pr.company_filter())
    out = []
    for c in db.scalars(q):
        dq = select(Department).where(Department.company_id == c.id).order_by(Department.name)
        if pr.dept_filter() is not None:
            dq = dq.where(Department.id == pr.dept_filter())
        out.append({"id": c.id, "name": c.name, "departments": [{"id": d.id, "name": d.name, "kind": d.kind} for d in db.scalars(dq)]})
    return {"companies": out, "task_types": TASK_TYPES, "platforms": PLATFORMS, "outcome_kinds": OUTCOME_KINDS, "roles": ROLES}


# ------------------------------------------------------------------ analytics
@api.get("/summary")
def summary(days: int = 30, company_id: int | None = None, dept_id: int | None = None,
            pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return A.summary(db, pr, days, company_id, dept_id)


@api.get("/daily")
def daily(days: int = 30, company_id: int | None = None, dept_id: int | None = None,
          pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return A.daily(db, pr, min(days, 180), company_id, dept_id)


@api.get("/breakdown")
def breakdown(by: str, days: int = 30, company_id: int | None = None, dept_id: int | None = None,
              pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return A.breakdown(db, pr, by, days, company_id, dept_id)


@api.get("/companies")
def companies(days: int = 30, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role in ("dept_head", "member"):
        raise HTTPException(403, "Company view needs an analyst, admin or owner role")
    rows = A.companies(db, pr, days)
    for r in rows:
        m = company_maturity(db, db.get(Company, r["id"]))
        r.update({"score": m["score"], "stage": m["stage"], "signals": m["signals"], "new_to_ai": m["new_to_ai"]})
    return rows


@api.get("/departments")
def departments(company_id: int | None = None, days: int = 30, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "member":
        raise HTTPException(403, "Members see their own usage only")
    return A.departments(db, pr, company_id, days)


@api.get("/maturity")
def maturity(company_id: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "member":
        raise HTTPException(403, "Members see their own usage only")
    m = company_maturity(db, _company(db, pr, company_id))
    if pr.dept_filter() is not None:
        m["departments"] = [d for d in m["departments"] if d["department_id"] == pr.dept_filter()]
    m["weights"], m["help"] = WEIGHTS, SIGNAL_HELP
    return m


@api.get("/people")
def people(company_id: int | None = None, dept_id: int | None = None, days: int = 30,
           pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "member":
        raise HTTPException(403, "Members see their own usage only")
    return A.people(db, pr, dept_id, company_id, days, named=False)


class RevealIn(BaseModel):
    company_id: int | None = None
    dept_id: int | None = None
    days: int = 30
    reason: str = Field(min_length=8, max_length=300)


@api.post("/people/reveal")
def reveal(body: RevealIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    dept = _dept(db, pr, body.dept_id) if body.dept_id else None
    if pr.role == "dept_head" and dept is None:
        dept = _dept(db, pr, pr.person.department_id)
        body.dept_id = dept.id
    if not pr.can_name_individuals(dept):
        raise HTTPException(403, "Your role cannot see named individuals")
    if body.company_id is not None:
        _company(db, pr, body.company_id)
    rows = A.people(db, pr, body.dept_id, body.company_id, body.days, named=True)
    audit(db, pr, "people.reveal", "department" if dept else "company", dept.id if dept else (body.company_id or ""),
          {"reason": body.reason, "rows": len(rows), "days": body.days}, ip=client_ip(request),
          company_id=dept.company_id if dept else body.company_id)
    db.commit()
    return rows


@api.get("/me/usage")
def my_usage(days: int = 30, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    since = utcnow() - timedelta(days=max(1, min(days, 365)))
    U = UsageEvent
    rows = db.execute(select(U.model, func.count(U.id), func.sum(U.cost_usd), func.sum(U.input_tokens + U.output_tokens))
                      .where(U.person_id == pr.id, U.ts >= since).group_by(U.model)).all()
    return [{"model": r[0], "calls": r[1], "cost": round(float(r[2] or 0), 2), "tokens": int(r[3] or 0)} for r in rows]


# ------------------------------------------------------------------ budgets, goals, outcomes
class BudgetIn(BaseModel):
    limit_usd: float = Field(ge=0, le=10_000_000)
    hard_cap: bool = False
    alert_pct: int = Field(80, ge=1, le=100)
    month: str | None = None

    @field_validator("month")
    @classmethod
    def _m(cls, v):
        if v is not None and not re.fullmatch(r"\d{4}-\d{2}", v):
            raise ValueError("month must be YYYY-MM")
        return v


@api.put("/departments/{dept_id}/budget")
def set_budget(dept_id: int, body: BudgetIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = _dept(db, pr, dept_id, manage=True)
    mk = body.month or A.month_key()
    b = db.scalar(select(Budget).where(Budget.department_id == d.id, Budget.month == mk))
    before = {"limit_usd": b.limit_usd, "hard_cap": b.hard_cap} if b else None
    if b is None:
        b = Budget(department_id=d.id, month=mk, limit_usd=body.limit_usd)
        db.add(b)
    b.limit_usd, b.hard_cap, b.alert_pct = body.limit_usd, body.hard_cap, body.alert_pct
    audit(db, pr, "budget.set", "department", d.id, {"month": mk, "before": before, "after": body.model_dump()},
          ip=client_ip(request), company_id=d.company_id)
    db.commit()
    return {"ok": True}


class GoalIn(BaseModel):
    name: str = Field(min_length=3, max_length=160)
    metric: str = Field(pattern="^(value_per_dollar|hours_saved|value_per_mtok)$")
    target: float = Field(gt=0, le=1e9)
    hourly_rate_usd: float = Field(60.0, ge=0, le=10000)


@api.get("/departments/{dept_id}/goals")
def goals(dept_id: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = _dept(db, pr, dept_id)
    mk = A.month_key()
    spend = A.mtd_spend_for_dept(db, d.id)
    tokens = int(db.scalar(select(func.coalesce(func.sum(UsageEvent.input_tokens + UsageEvent.output_tokens), 0))
                           .where(UsageEvent.department_id == d.id, UsageEvent.ts >= A.month_start())) or 0)
    value = float(db.scalar(select(func.coalesce(func.sum(Outcome.value_usd), 0.0))
                            .where(Outcome.department_id == d.id, Outcome.ts >= A.month_start())) or 0)
    out = []
    for g in db.scalars(select(RoiGoal).where(RoiGoal.department_id == d.id, RoiGoal.active.is_(True)).order_by(RoiGoal.id.desc())):
        row = A.roi_progress(g, spend, tokens, value, db)
        row["month"] = g.month
        row["current"] = g.month == mk
        out.append(row)
    return {"goals": out, "mtd_spend": round(spend, 2), "mtd_value": round(value, 2), "mtd_tokens": tokens}


@api.post("/departments/{dept_id}/goals")
def add_goal(dept_id: int, body: GoalIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = _dept(db, pr, dept_id, manage=True)
    for g in db.scalars(select(RoiGoal).where(RoiGoal.department_id == d.id, RoiGoal.active.is_(True))):
        g.active = False  # one active goal per department keeps the ROI story clear
    g = RoiGoal(department_id=d.id, name=body.name, metric=body.metric, target=body.target,
                hourly_rate_usd=body.hourly_rate_usd, month=A.month_key(), created_by=pr.id)
    db.add(g)
    audit(db, pr, "goal.set", "department", d.id, body.model_dump(), ip=client_ip(request), company_id=d.company_id)
    db.commit()
    return {"ok": True, "id": g.id}


class OutcomeIn(BaseModel):
    department_id: int
    kind: str
    quantity: float = Field(ge=0, le=1e9)
    value_usd: float | None = Field(None, ge=0, le=1e10)
    note: str = Field("", max_length=400)
    source: str = Field("self", pattern="^(self|kpi|estimate)$")

    @field_validator("kind")
    @classmethod
    def _k(cls, v):
        if v not in OUTCOME_KINDS:
            raise ValueError(f"kind must be one of {OUTCOME_KINDS}")
        return v


@api.post("/outcomes")
def add_outcome(body: OutcomeIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = _dept(db, pr, body.department_id)
    if pr.role == "analyst":
        raise HTTPException(403, "Analysts are read-only")
    value = body.value_usd
    if value is None and body.kind == "hours_saved":
        g = db.scalar(select(RoiGoal).where(RoiGoal.department_id == d.id, RoiGoal.active.is_(True)))
        value = body.quantity * (g.hourly_rate_usd if g else 60.0)
    o = Outcome(department_id=d.id, person_id=pr.id, kind=body.kind, quantity=body.quantity, value_usd=value or 0.0,
                note=body.note, source=body.source, created_by=pr.id)
    db.add(o)
    audit(db, pr, "outcome.add", "department", d.id, body.model_dump(), ip=client_ip(request), company_id=d.company_id)
    db.commit()
    return {"ok": True, "id": o.id, "value_usd": o.value_usd}


@api.get("/outcomes")
def list_outcomes(dept_id: int, limit: int = 50, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = _dept(db, pr, dept_id)
    q = select(Outcome).where(Outcome.department_id == d.id)
    if pr.role == "member":
        q = q.where(Outcome.person_id == pr.id)
    return [{"id": o.id, "ts": o.ts.isoformat(), "kind": o.kind, "quantity": o.quantity, "value_usd": o.value_usd,
             "source": o.source, "note": o.note} for o in db.scalars(q.order_by(Outcome.ts.desc()).limit(min(limit, 500)))]


# ------------------------------------------------------------------ agents
@api.post("/agents/scout/run")
async def run_scout(request: Request, pr: Principal = Depends(require(*ADMINS)), db: DB = Depends(get_db)):
    ar = scout.run(db, pr.id)
    from .main import post_new_findings
    await post_new_findings(ar.started_at)
    audit(db, pr, "agent.scout_run", "agent_run", ar.id, {"summary": ar.summary}, ip=client_ip(request))
    db.commit()
    return {"id": ar.id, "status": ar.status, "summary": ar.summary}


@api.get("/agents/runs")
def agent_runs(pr: Principal = Depends(require(*ADMINS, "analyst")), db: DB = Depends(get_db)):
    return [{"id": r.id, "agent": r.agent, "status": r.status, "summary": r.summary, "started_at": r.started_at.isoformat(),
             "finished_at": r.finished_at.isoformat() if r.finished_at else None}
            for r in db.scalars(select(AgentRun).order_by(AgentRun.id.desc()).limit(20))]


def _finding_q(pr: Principal, company_id: int | None):
    q = select(Finding)
    cf = company_id if company_id is not None else pr.company_filter()
    if cf is not None:
        if not pr.can_see_company(cf):
            raise HTTPException(403, "Outside your scope")
        q = q.where(Finding.company_id == cf)
    if pr.dept_filter() is not None:
        q = q.where(Finding.department_id == pr.dept_filter())
    return q


@api.get("/findings")
def findings(status: str = "open", company_id: int | None = None, kind: str | None = None,
             pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "member":
        raise HTTPException(403, "Members see their own usage only")
    q = _finding_q(pr, company_id)
    if status != "all":
        q = q.where(Finding.status == status)
    if kind:
        q = q.where(Finding.kind.in_(kind.split(",")))
    names = {c.id: c.name for c in db.scalars(select(Company))}
    dnames = {d.id: d.name for d in db.scalars(select(Department))}
    return [{"id": f.id, "ts": f.ts.isoformat(), "agent": f.agent, "severity": f.severity, "kind": f.kind, "title": f.title,
             "body": f.body, "action": f.action, "status": f.status, "company": names.get(f.company_id, ""),
             "company_id": f.company_id, "department": dnames.get(f.department_id, ""), "department_id": f.department_id}
            for f in db.scalars(q.order_by(Finding.ts.desc()).limit(300))]


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|dismiss)$")


@api.post("/findings/{fid}/decide")
def decide(fid: int, body: DecideIn, request: Request, pr: Principal = Depends(require(*MANAGERS)), db: DB = Depends(get_db)):
    f = db.get(Finding, fid)
    if f is None or (f.company_id and not pr.can_see_company(f.company_id)):
        raise HTTPException(404, "Finding not found")
    if f.department_id:
        _dept(db, pr, f.department_id, manage=True)
    elif pr.role not in ADMINS:
        raise HTTPException(403, "Only admins decide company-level findings")
    if f.status != "open":
        raise HTTPException(409, f"Finding is already {f.status}")
    if body.decision == "dismiss":
        f.status, f.decided_by, f.decided_at = "dismissed", pr.id, utcnow()
        audit(db, pr, "finding.dismiss", "finding", f.id, ip=client_ip(request), company_id=f.company_id)
        result = "dismissed"
    elif f.action:
        result = actions.apply(db, pr, f)
    else:
        f.status, f.decided_by, f.decided_at = "approved", pr.id, utcnow()
        audit(db, pr, "finding.ack", "finding", f.id, ip=client_ip(request), company_id=f.company_id)
        result = "acknowledged"
    db.commit()
    return {"ok": True, "result": result, "status": f.status}


@api.get("/helper/nudges")
def nudges(page: str = "", company_id: int | None = None, dept_id: int | None = None,
           pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if company_id is not None and not pr.can_see_company(company_id):
        company_id = None
    return bystander.nudges(db, pr, page, company_id, dept_id)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    page: str = Field("", max_length=40)
    company_id: int | None = None
    dept_id: int | None = None


@api.post("/helper/ask")
async def ask(body: AskIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if body.company_id is not None and not pr.can_see_company(body.company_id):
        raise HTTPException(403, "Outside your scope")
    return await bystander.ask(db, pr, body.question, body.page, body.company_id, body.dept_id)


# ------------------------------------------------------------------ gateway admin: keys, models, policy
class KeyIn(BaseModel):
    name: str = Field("default", min_length=1, max_length=120)
    person_id: int | None = None
    rpm_limit: int | None = Field(None, ge=1, le=100000)


def _key_owner(db: DB, pr: Principal, person_id: int | None) -> Person:
    if person_id is None or person_id == pr.id:
        return db.get(Person, pr.id)
    p = db.get(Person, person_id)
    if p is None or not pr.can_see_company(p.company_id):
        raise HTTPException(404, "Person not found")
    if pr.role == "dept_head" and p.department_id != pr.person.department_id:
        raise HTTPException(403, "Department heads issue keys only inside their department")
    if pr.role not in MANAGERS:
        raise HTTPException(403, "You can only manage your own keys")
    return p


@api.get("/keys")
def list_keys(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    q = select(ApiKey, Person).join(Person, Person.id == ApiKey.person_id)
    if pr.role in ("member", "analyst"):
        q = q.where(ApiKey.person_id == pr.id)
    elif pr.role == "dept_head":
        q = q.where(Person.department_id == pr.person.department_id)
    elif not pr.is_owner:
        q = q.where(Person.company_id == pr.person.company_id)
    return [{"id": k.id, "name": k.name, "prefix": k.prefix, "owner": p.name, "owner_id": p.id, "rpm_limit": k.rpm_limit,
             "created_at": k.created_at.isoformat(), "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
             "revoked": k.revoked_at is not None}
            for k, p in db.execute(q.order_by(ApiKey.id.desc()).limit(500))]


@api.post("/keys")
def create_key(body: KeyIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    owner = _key_owner(db, pr, body.person_id)
    if owner.company_id is None:
        raise HTTPException(400, "Key owners must belong to a company so usage can be attributed")
    full, prefix, h = new_api_key()
    k = ApiKey(person_id=owner.id, name=body.name, prefix=prefix, key_hash=h, rpm_limit=body.rpm_limit)
    db.add(k)
    db.flush()
    audit(db, pr, "key.create", "api_key", k.id, {"owner": owner.id, "name": body.name}, ip=client_ip(request),
          company_id=owner.company_id)
    db.commit()
    return {"id": k.id, "key": full, "prefix": prefix, "note": "Copy this key now. Kestrel stores only a hash of it."}


@api.delete("/keys/{kid}")
def revoke_key(kid: int, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    k = db.get(ApiKey, kid)
    if k is None:
        raise HTTPException(404, "Key not found")
    owner = _key_owner(db, pr, k.person_id)
    k.revoked_at = utcnow()
    audit(db, pr, "key.revoke", "api_key", k.id, ip=client_ip(request), company_id=owner.company_id)
    db.commit()
    return {"ok": True}


@api.get("/models")
def models(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return [{"id": m.id, "model": m.model, "provider": m.provider, "family": m.family, "tier": m.tier,
             "input_per_m": m.input_per_m, "output_per_m": m.output_per_m, "upstream_model": m.upstream_model,
             "enabled": m.enabled, "configured": P.configured(m.provider)}
            for m in db.scalars(select(ModelPrice).order_by(ModelPrice.provider, ModelPrice.model))]


class ModelIn(BaseModel):
    model: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:/-]+$")
    provider: str = Field(pattern="^(anthropic|openai|google|openrouter|ollama|simulated)$")
    family: str = Field("", max_length=60)
    tier: str = Field(pattern="^(frontier|standard|economy|local)$")
    input_per_m: float = Field(ge=0, le=10000)
    output_per_m: float = Field(ge=0, le=10000)
    upstream_model: str = Field("", max_length=160)
    enabled: bool = True


@api.post("/models")
def upsert_model(body: ModelIn, request: Request, pr: Principal = Depends(require("owner")), db: DB = Depends(get_db)):
    m = db.scalar(select(ModelPrice).where(ModelPrice.model == body.model))
    before = None
    if m is None:
        m = ModelPrice(model=body.model)
        db.add(m)
    else:
        before = {"input_per_m": m.input_per_m, "output_per_m": m.output_per_m, "enabled": m.enabled}
    for k, v in body.model_dump().items():
        setattr(m, k, v)
    if not m.upstream_model:
        m.upstream_model = m.model
    audit(db, pr, "model.upsert", "model", body.model, {"before": before, "after": body.model_dump()}, ip=client_ip(request))
    db.commit()
    return {"ok": True}


class PolicyIn(BaseModel):
    allowed_models: list[str] = []
    blocked_models: list[str] = []
    max_tier: str = Field("frontier", pattern="^(local|economy|standard|frontier)$")
    require_task_tag: bool = False
    auto_route: bool = False
    route_map: dict = {}
    pii_mode: str = Field("log", pattern="^(off|log|redact|block)$")
    require_2fa: bool = False


@api.get("/policies/{company_id}")
def get_policy(company_id: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _company(db, pr, company_id)
    p = db.scalar(select(Policy).where(Policy.company_id == company_id))
    if p is None:
        return {"exists": False, "allowed_models": [], "blocked_models": [], "max_tier": "frontier", "require_task_tag": False,
                "auto_route": False, "route_map": {}, "pii_mode": "log", "require_2fa": False}
    return {"exists": True, "allowed_models": p.allowed_models or [], "blocked_models": p.blocked_models or [],
            "max_tier": p.max_tier, "require_task_tag": p.require_task_tag, "auto_route": p.auto_route,
            "route_map": p.route_map or {}, "pii_mode": p.pii_mode, "require_2fa": p.require_2fa}


@api.put("/policies/{company_id}")
def put_policy(company_id: int, body: PolicyIn, request: Request, pr: Principal = Depends(require(*ADMINS)),
               db: DB = Depends(get_db)):
    _company(db, pr, company_id)
    known = {m for (m,) in db.execute(select(ModelPrice.model))}
    bad = [m for m in body.allowed_models + body.blocked_models + list(body.route_map) + list(body.route_map.values()) if m not in known]
    if bad:
        raise HTTPException(400, f"Unknown models: {', '.join(bad)}")
    p = db.scalar(select(Policy).where(Policy.company_id == company_id))
    if p is None:
        p = Policy(company_id=company_id)
        db.add(p)
    p.allowed_models, p.blocked_models = body.allowed_models, body.blocked_models
    p.max_tier, p.require_task_tag = body.max_tier, body.require_task_tag
    p.auto_route, p.route_map, p.pii_mode, p.require_2fa = body.auto_route, body.route_map, body.pii_mode, body.require_2fa
    audit(db, pr, "policy.set", "company", company_id, body.model_dump(), ip=client_ip(request), company_id=company_id)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ connectors: CSV import of vendor usage
IMPORT_COLS = ("date", "email", "model", "input_tokens", "output_tokens")


@api.post("/import/usage")
async def import_usage(request: Request, company_id: int, platform: str = "other", file: UploadFile = File(...),
                       pr: Principal = Depends(require(*ADMINS)), db: DB = Depends(get_db)):
    _company(db, pr, company_id)
    if platform not in PLATFORMS:
        raise HTTPException(400, f"platform must be one of {PLATFORMS}")
    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "CSV larger than 20 MB; split it")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "CSV must be UTF-8")
    rd = csv.DictReader(io.StringIO(text))
    cols = {c.strip().lower() for c in (rd.fieldnames or [])}
    missing = [c for c in IMPORT_COLS if c not in cols]
    if missing:
        raise HTTPException(400, f"CSV is missing columns: {', '.join(missing)}")
    people = {p.email.lower(): p for p in db.scalars(select(Person).where(Person.company_id == company_id))}
    prices = {m.model: m for m in db.scalars(select(ModelPrice))}
    ok, skipped, errors = 0, 0, []
    for i, row in enumerate(rd, start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        try:
            p = people.get(r["email"].lower())
            if p is None:
                raise ValueError(f"unknown person {r['email']}")
            ts = datetime.fromisoformat(r["date"][:19].replace("Z", ""))
            tin, tout = int(float(r["input_tokens"] or 0)), int(float(r["output_tokens"] or 0))
            mp = prices.get(r["model"])
            c = float(r["cost_usd"]) if r.get("cost_usd") else cost(mp, tin, tout)
            task = r.get("task_type") or "other"
            db.add(UsageEvent(ts=ts, company_id=company_id, department_id=p.department_id, person_id=p.id,
                              platform=platform, provider=mp.provider if mp else "", model=r["model"],
                              task_type=task if task in TASK_TYPES else "other", input_tokens=tin, output_tokens=tout,
                              cost_usd=c, status="ok", source="import"))
            ok += 1
        except (ValueError, KeyError) as e:
            skipped += 1
            if len(errors) < 20:
                errors.append(f"line {i}: {e}")
    audit(db, pr, "import.usage", "company", company_id, {"rows": ok, "skipped": skipped, "platform": platform,
                                                           "file": file.filename}, ip=client_ip(request), company_id=company_id)
    db.commit()
    return {"imported": ok, "skipped": skipped, "errors": errors}


# ------------------------------------------------------------------ directory: companies, departments, people
class CompanyIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    industry: str = Field("", max_length=80)
    size_band: str = Field("", max_length=40)


@api.post("/companies")
def create_company(body: CompanyIn, request: Request, pr: Principal = Depends(require("owner")), db: DB = Depends(get_db)):
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:70] or "company"
    base, n = slug, 2
    while db.scalar(select(Company).where(Company.slug == slug)):
        slug, n = f"{base}-{n}", n + 1
    c = Company(name=body.name, slug=slug, industry=body.industry, size_band=body.size_band)
    db.add(c)
    db.flush()
    audit(db, pr, "company.create", "company", c.id, body.model_dump(), ip=client_ip(request), company_id=c.id)
    db.commit()
    return {"id": c.id}


class DeptIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field("other", pattern="^(sales|support|engineering|marketing|finance|hr|operations|legal|other)$")


@api.post("/companies/{company_id}/departments")
def create_dept(company_id: int, body: DeptIn, request: Request, pr: Principal = Depends(require(*ADMINS)),
                db: DB = Depends(get_db)):
    _company(db, pr, company_id)
    if db.scalar(select(Department).where(Department.company_id == company_id, Department.name == body.name)):
        raise HTTPException(409, "A department with that name exists")
    d = Department(company_id=company_id, name=body.name, kind=body.kind)
    db.add(d)
    db.flush()
    audit(db, pr, "department.create", "department", d.id, body.model_dump(), ip=client_ip(request), company_id=company_id)
    db.commit()
    return {"id": d.id}


@api.get("/directory/people")
def directory(company_id: int | None = None, pr: Principal = Depends(require(*MANAGERS)), db: DB = Depends(get_db)):
    q = select(Person).order_by(Person.name)
    cf = company_id if company_id is not None else pr.company_filter()
    if cf is not None:
        _company(db, pr, cf)
        q = q.where(Person.company_id == cf)
    if pr.role == "dept_head":
        q = q.where(Person.department_id == pr.person.department_id)
    dn = {d.id: d.name for d in db.scalars(select(Department))}
    return [{"id": p.id, "name": p.name, "email": p.email, "title": p.title, "role": p.role, "active": p.active,
             "company_id": p.company_id, "department_id": p.department_id, "department": dn.get(p.department_id, ""),
             "can_sign_in": bool(p.password_hash),
             "last_login_at": p.last_login_at.isoformat() if p.last_login_at else None}
            for p in db.scalars(q.limit(2000))]


class PersonIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    title: str = Field("", max_length=120)
    company_id: int
    department_id: int | None = None
    role: str = Field("member", pattern="^(company_admin|dept_head|analyst|member)$")
    password: str | None = Field(None, min_length=10, max_length=200)


@api.post("/directory/people")
def add_person(body: PersonIn, request: Request, bg: BackgroundTasks, pr: Principal = Depends(require(*ADMINS)),
               db: DB = Depends(get_db)):
    _company(db, pr, body.company_id)
    if body.department_id:
        d = _dept(db, pr, body.department_id)
        if d.company_id != body.company_id:
            raise HTTPException(400, "Department is in another company")
    if db.scalar(select(Person).where(func.lower(Person.email) == body.email.lower())):
        raise HTTPException(409, "Someone with that email exists")
    p = Person(name=body.name, email=body.email.lower(), title=body.title, company_id=body.company_id,
               department_id=body.department_id, role=body.role, signup_source="admin",
               password_hash=hash_password(body.password) if body.password else None,
               email_verified_at=utcnow() if body.password else None)
    db.add(p)
    db.flush()
    from .accounts import invite
    invited = False if body.password else invite(db, bg, request, p)
    audit(db, pr, "person.create", "person", p.id, {"email": p.email, "role": p.role, "invited": invited},
          ip=client_ip(request), company_id=body.company_id)
    db.commit()
    return {"id": p.id, "invited": invited}


class PersonPatch(BaseModel):
    role: str | None = Field(None, pattern="^(company_admin|dept_head|analyst|member)$")
    active: bool | None = None
    department_id: int | None = None
    password: str | None = Field(None, min_length=10, max_length=200)


@api.patch("/directory/people/{pid}")
def patch_person(pid: int, body: PersonPatch, request: Request, pr: Principal = Depends(require(*ADMINS)),
                 db: DB = Depends(get_db)):
    p = db.get(Person, pid)
    if p is None or not pr.can_see_company(p.company_id) or p.role == "owner":
        raise HTTPException(404, "Person not found")
    ch = body.model_dump(exclude_none=True)
    if "department_id" in ch:
        d = _dept(db, pr, ch["department_id"])
        if d.company_id != p.company_id:
            raise HTTPException(400, "Department is in another company")
    if "password" in ch:
        p.password_hash = hash_password(ch.pop("password"))
        ch["password"] = "(reset)"
    for k in ("role", "active", "department_id"):
        if k in ch:
            setattr(p, k, ch[k])
    if body.active is False:
        db.execute(Session.__table__.delete().where(Session.person_id == p.id))
    audit(db, pr, "person.update", "person", p.id, ch, ip=client_ip(request), company_id=p.company_id)
    db.commit()
    return {"ok": True}


@api.get("/audit")
def audit_log(company_id: int | None = None, action: str | None = None, limit: int = 200,
              pr: Principal = Depends(require(*ADMINS)), db: DB = Depends(get_db)):
    q = select(AuditLog, Person.name).outerjoin(Person, Person.id == AuditLog.actor_id)
    cf = company_id if company_id is not None else pr.company_filter()
    if cf is not None:
        _company(db, pr, cf)
        q = q.where(AuditLog.company_id == cf)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    return [{"id": a.id, "ts": a.ts.isoformat(), "actor": n or "system", "action": a.action, "target_type": a.target_type,
             "target_id": a.target_id, "detail": a.detail, "ip": a.ip}
            for a, n in db.execute(q.order_by(AuditLog.id.desc()).limit(min(limit, 1000)))]
