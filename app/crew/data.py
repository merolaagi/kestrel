"""What the crew can see: company-scoped, department-level facts. Individuals are never named here; coaching of a
person happens only in that person's own Academy and Tutor views."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from ..models import (Budget, Build, Certificate, Company, ComplianceEvent, Department, Finding, KBDoc, KnowledgeBase,
                      LessonProgress, Outcome, Person, Policy, RoiGoal, Run, SanctionedTool, ShadowHit, Task,
                      UsageEvent as U, utcnow)
from ..services.analytics import month_key, month_start
from ..services.maturity import company_maturity


def depts(db: DB, cid: int) -> list[Department]:
    return list(db.scalars(select(Department).where(Department.company_id == cid).order_by(Department.name)))


def adoption(db: DB, cid: int) -> list[dict]:
    co = db.get(Company, cid)
    m = company_maturity(db, co) if co else {"departments": []}
    learned = dict(db.execute(select(Person.department_id, func.count(func.distinct(LessonProgress.person_id)))
                              .join(Person, Person.id == LessonProgress.person_id)
                              .where(Person.company_id == cid, LessonProgress.status == "passed")
                              .group_by(Person.department_id)).all())
    out = []
    for d in m["departments"]:
        head = d["headcount"] or 0
        out.append({"department": d["department"], "department_id": d["department_id"], "headcount": head,
                    "active": d["active_people"], "adoption_pct": round(100 * d["active_people"] / head) if head else 0,
                    "learning_pct": round(100 * learned.get(d["department_id"], 0) / head) if head else 0,
                    "stage": d["stage"], "score": d["score"], "has_goal": d["facts"]["has_goal"],
                    "has_budget": d["facts"]["has_budget"]})
    return sorted(out, key=lambda r: r["adoption_pct"])


def spend(db: DB, cid: int) -> dict:
    ms, mk = month_start(), month_key()
    by = {r[0]: float(r[1] or 0) for r in db.execute(select(U.department_id, func.sum(U.cost_usd))
                                                     .where(U.company_id == cid, U.ts >= ms).group_by(U.department_id))}
    budgets = {b.department_id: b.limit_usd for b in db.scalars(select(Budget).join(Department, Department.id == Budget.department_id)
                                                               .where(Department.company_id == cid, Budget.month == mk))}
    names = {d.id: d.name for d in depts(db, cid)}
    rows = [{"department": names.get(k, "No department"), "mtd": round(v, 2), "budget": budgets.get(k),
             "pct": round(100 * v / budgets[k]) if budgets.get(k) else None} for k, v in by.items()]
    models = db.execute(select(U.model, func.sum(U.cost_usd)).where(U.company_id == cid, U.ts >= ms)
                        .group_by(U.model).order_by(func.sum(U.cost_usd).desc()).limit(3)).all()
    from ..finops import savings
    return {"total_mtd": round(sum(by.values()), 2), "by_department": sorted(rows, key=lambda r: -r["mtd"]),
            "top_models": [{"model": m, "cost": round(float(c or 0), 2)} for m, c in models], **savings(db, cid, 30)}


def risk(db: DB, cid: int) -> dict:
    since = utcnow() - timedelta(days=7)
    kinds: Counter = Counter()
    by_dept: Counter = Counter()
    names = {d.id: d.name for d in depts(db, cid)}
    for e in db.scalars(select(ComplianceEvent).where(ComplianceEvent.company_id == cid, ComplianceEvent.ts >= since)):
        kinds.update(e.kinds or {})
        by_dept[names.get(e.department_id, "No department")] += 1
    sanctioned = {t.tool: t.status for t in db.scalars(select(SanctionedTool).where(SanctionedTool.company_id == cid))}
    day = (utcnow() - timedelta(days=14)).strftime("%Y-%m-%d")
    shadow = [{"tool": t, "clients": int(c), "status": sanctioned.get(t, "unreviewed")} for t, c in db.execute(
        select(ShadowHit.tool, func.count(func.distinct(ShadowHit.client))).where(ShadowHit.company_id == cid, ShadowHit.day >= day)
        .group_by(ShadowHit.tool).order_by(func.count(func.distinct(ShadowHit.client)).desc()))]
    pol = db.scalar(select(Policy).where(Policy.company_id == cid))
    return {"pii_mode": pol.pii_mode if pol else "log", "events_7d": sum(by_dept.values()), "kinds": dict(kinds),
            "by_department": dict(by_dept), "shadow_tools": shadow}


def builds(db: DB, cid: int) -> dict:
    rows = list(db.scalars(select(Build).where(Build.company_id == cid, Build.status != "archived")))
    since = utcnow() - timedelta(days=14)
    runs = db.execute(select(Run.build_id, Run.status, func.count(Run.id)).where(Run.company_id == cid, Run.started_at >= since)
                      .group_by(Run.build_id, Run.status)).all()
    stats: dict = {}
    for bid, st, n in runs:
        stats.setdefault(bid, Counter())[st] += n
    out = []
    for b in rows:
        s = stats.get(b.id, Counter())
        nodes = (b.graph or {}).get("nodes", [])
        out.append({"id": b.id, "name": b.name, "kind": b.kind, "status": b.status, "runs_14d": sum(s.values()),
                    "failed_14d": s["error"] + s["blocked"], "has_guard": any(n.get("type") == "guard" for n in nodes),
                    "has_critic": any(n.get("type") == "critic" for n in nodes),
                    "tools": sum(1 for n in nodes if n.get("type") in ("web_search", "web_fetch", "http", "python", "knowledge", "sub_agent")),
                    "stale_days": (utcnow() - (b.updated_at or b.created_at)).days})
    return {"count": len(out), "by_kind": dict(Counter(b["kind"] for b in out)), "builds": out}


def tasks(db: DB, cid: int, status: str | None = None) -> list[dict]:
    q = select(Task).where(Task.company_id == cid)
    if status:
        q = q.where(Task.status == status)
    names = {d.id: d.name for d in depts(db, cid)}
    return [{"id": t.id, "title": t.title, "kind": t.kind, "status": t.status, "owner": t.owner_crew or "",
             "department": names.get(t.department_id, ""), "due": t.due}
            for t in db.scalars(q.order_by(Task.id.desc()).limit(60))]


def academy(db: DB, cid: int) -> dict:
    passed = db.scalar(select(func.count(LessonProgress.id)).where(LessonProgress.company_id == cid, LessonProgress.status == "passed")) or 0
    learners = db.scalar(select(func.count(func.distinct(LessonProgress.person_id))).where(LessonProgress.company_id == cid)) or 0
    certs = db.scalar(select(func.count(Certificate.id)).where(Certificate.company_id == cid)) or 0
    people = db.scalar(select(func.count(Person.id)).where(Person.company_id == cid, Person.active.is_(True))) or 0
    return {"people": people, "learners": learners, "lessons_passed": passed, "certificates": certs,
            "learner_pct": round(100 * learners / people) if people else 0}


def knowledge(db: DB, cid: int) -> dict:
    kbs = list(db.scalars(select(KnowledgeBase).where(KnowledgeBase.company_id == cid)))
    used = set()
    for b in db.scalars(select(Build).where(Build.company_id == cid)):
        for n in (b.graph or {}).get("nodes", []):
            if n.get("type") == "knowledge":
                used.update(int(k) for k in (n.get("config") or {}).get("kb_ids") or [])
    return {"knowledge_bases": [{"id": k.id, "name": k.name, "docs": db.scalar(select(func.count(KBDoc.id)).where(KBDoc.kb_id == k.id)) or 0,
                                 "used_by_agents": k.id in used} for k in kbs]}


def value(db: DB, cid: int) -> dict:
    ms = month_start()
    goals = db.scalar(select(func.count(RoiGoal.id)).join(Department, Department.id == RoiGoal.department_id)
                      .where(Department.company_id == cid, RoiGoal.active.is_(True))) or 0
    val = float(db.scalar(select(func.coalesce(func.sum(Outcome.value_usd), 0.0)).join(Department, Department.id == Outcome.department_id)
                          .where(Department.company_id == cid, Outcome.ts >= ms)) or 0)
    return {"departments_with_goals": goals, "departments": len(depts(db, cid)), "value_logged_mtd": round(val, 2)}


def findings(db: DB, cid: int) -> list[dict]:
    return [{"id": f.id, "agent": f.agent, "severity": f.severity, "title": f.title}
            for f in db.scalars(select(Finding).where(Finding.company_id == cid, Finding.status == "open").order_by(Finding.id.desc()).limit(15))]


SNAPSHOTS = {"adoption": adoption, "spend": spend, "risk": risk, "builds": builds, "tasks": tasks, "academy": academy,
             "knowledge": knowledge, "value": value, "findings": findings}
