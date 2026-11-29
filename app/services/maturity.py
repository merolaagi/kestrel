"""AI maturity: a 0-100 score per department (and rolled up per company) from six measured signals."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import and_, distinct, func, select
from sqlalchemy.orm import Session as DB

from ..models import Budget, Company, Department, ModelPrice, Outcome, Person, Policy, RoiGoal, UsageEvent as U, utcnow
from .analytics import month_key

SIMPLE_TASKS = ("summarize", "translation", "chat", "data_extraction")
WEIGHTS = {"adoption": 30, "depth": 15, "breadth": 15, "value": 20, "governance": 10, "efficiency": 10}
SIGNAL_HELP = {
    "adoption": "Share of the department that used AI in the last 30 days",
    "depth": "Calls per active person per week (25 a week counts as full marks)",
    "breadth": "Distinct kinds of work AI is used for (6 or more counts as full marks)",
    "value": "An ROI goal is set and outcomes are being logged against it",
    "governance": "A monthly budget is set and the company has a model policy",
    "efficiency": "Simple tasks are not being sent to frontier-priced models",
}


def stage(score: float) -> str:
    return "Newcomer" if score < 25 else "Explorer" if score < 50 else "Practitioner" if score < 75 else "Leader"


def dept_maturity(db: DB, dept: Department) -> dict:
    since = utcnow() - timedelta(days=30)
    head = db.scalar(select(func.count(Person.id)).where(Person.department_id == dept.id, Person.active.is_(True))) or 0
    w = and_(U.department_id == dept.id, U.ts >= since)
    active = db.scalar(select(func.count(distinct(U.person_id))).where(w)) or 0
    calls = db.scalar(select(func.count(U.id)).where(w)) or 0
    kinds = db.scalar(select(func.count(distinct(U.task_type))).where(w)) or 0
    frontier = {m for (m,) in db.execute(select(ModelPrice.model).where(ModelPrice.tier == "frontier"))}
    simple_cost = float(db.scalar(select(func.coalesce(func.sum(U.cost_usd), 0.0)).where(w, U.task_type.in_(SIMPLE_TASKS))) or 0)
    simple_frontier = float(db.scalar(select(func.coalesce(func.sum(U.cost_usd), 0.0)).where(
        w, U.task_type.in_(SIMPLE_TASKS), U.model.in_(frontier))) or 0) if frontier else 0.0
    mk = month_key()
    has_goal = bool(db.scalar(select(func.count(RoiGoal.id)).where(RoiGoal.department_id == dept.id, RoiGoal.active.is_(True))))
    n_out = db.scalar(select(func.count(Outcome.id)).where(Outcome.department_id == dept.id, Outcome.ts >= since)) or 0
    has_budget = bool(db.scalar(select(func.count(Budget.id)).where(Budget.department_id == dept.id, Budget.month == mk)))
    has_policy = bool(db.scalar(select(func.count(Policy.id)).where(Policy.company_id == dept.company_id)))
    first = db.scalar(select(func.min(U.ts)).where(U.department_id == dept.id))

    s = {
        "adoption": min(1.0, active / head) if head else 0.0,
        "depth": min(1.0, (calls / active / (30 / 7)) / 25) if active else 0.0,
        "breadth": min(1.0, kinds / 6),
        "value": (0.4 if has_goal else 0.0) + 0.6 * min(1.0, n_out / 5),
        "governance": (0.5 if has_budget else 0.0) + (0.5 if has_policy else 0.0),
        "efficiency": (1.0 - simple_frontier / simple_cost) if simple_cost else (1.0 if calls else 0.0),
    }
    score = round(sum(s[k] * WEIGHTS[k] for k in WEIGHTS), 1)
    return {"department_id": dept.id, "department": dept.name, "kind": dept.kind, "company_id": dept.company_id,
            "score": score, "stage": stage(score), "signals": {k: round(v * 100) for k, v in s.items()},
            "headcount": head, "active_people": active, "calls_30d": calls,
            "days_on_ai": (utcnow() - first).days if first else 0,
            "facts": {"has_goal": has_goal, "outcomes_30d": n_out, "has_budget": has_budget, "has_policy": has_policy,
                      "simple_on_frontier_usd": round(simple_frontier, 2)}}


def company_maturity(db: DB, company: Company) -> dict:
    depts = list(db.scalars(select(Department).where(Department.company_id == company.id)))
    rows = [dept_maturity(db, d) for d in depts]
    total = sum(r["headcount"] for r in rows) or 1
    score = round(sum(r["score"] * (r["headcount"] or 0) for r in rows) / total, 1) if rows else 0.0
    sig = {k: round(sum(r["signals"][k] * (r["headcount"] or 0) for r in rows) / total) if rows else 0 for k in WEIGHTS}
    days = max((r["days_on_ai"] for r in rows), default=0)
    return {"company_id": company.id, "company": company.name, "industry": company.industry, "score": score,
            "stage": stage(score), "signals": sig, "departments": rows, "days_on_ai": days,
            "new_to_ai": days < 45 or score < 25}
