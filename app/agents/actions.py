"""Applying an approved finding's action. Agents only propose; this runs after a human approves."""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from ..auth import Principal, audit
from ..models import Budget, Department, Finding, Policy, RoiGoal, utcnow
from ..services.analytics import month_key


def _budget(db: DB, dept_id: int, limit: float, hard: bool | None = None) -> None:
    mk = month_key()
    b = db.scalar(select(Budget).where(Budget.department_id == dept_id, Budget.month == mk))
    if b is None:
        db.add(Budget(department_id=dept_id, month=mk, limit_usd=float(limit), hard_cap=bool(hard)))
    else:
        b.limit_usd = float(limit)
        if hard is not None:
            b.hard_cap = bool(hard)


def _goal(db: DB, dept_id: int, g: dict, by: int) -> None:
    db.add(RoiGoal(department_id=dept_id, name=g["name"], metric=g["metric"], target=float(g["target"]),
                   month=month_key(), created_by=by))


def apply(db: DB, pr: Principal, f: Finding) -> str:
    a = f.action or {}
    t = a.get("type")
    if not t:
        return "no action"
    if t in ("enable_auto_route", "revoke_keys", "set_pii_mode", "sanction_tool"):
        cid = a.get("company_id")
        if not (pr.is_owner or (pr.role == "company_admin" and pr.person.company_id == cid)):
            raise HTTPException(403, "Only a company admin can approve this")
        if t in ("enable_auto_route", "set_pii_mode"):
            pol = db.scalar(select(Policy).where(Policy.company_id == cid))
            if pol is None:
                pol = Policy(company_id=cid)
                db.add(pol)
            if t == "enable_auto_route":
                pol.auto_route = True
                done = "auto-routing of simple tasks to economy models is on"
            else:
                pol.pii_mode = a.get("mode", "redact") if a.get("mode") in ("log", "redact", "block") else "redact"
                done = f"sensitive-data policy set to {pol.pii_mode}"
        elif t == "sanction_tool":
            from ..models import SanctionedTool
            st = db.scalar(select(SanctionedTool).where(SanctionedTool.company_id == cid, SanctionedTool.tool == a.get("tool")))
            if st is None:
                db.add(SanctionedTool(company_id=cid, tool=a.get("tool", "")[:80], status="sanctioned"))
            else:
                st.status = "sanctioned"
            done = f"{a.get('tool')} marked sanctioned"
        else:
            from ..models import ApiKey, Person, utcnow as _now
            n = 0
            for kid in a.get("key_ids") or []:
                k = db.get(ApiKey, kid)
                owner = db.get(Person, k.person_id) if k else None
                if k and owner and owner.company_id == cid and k.revoked_at is None:
                    k.revoked_at, n = _now(), n + 1
            done = f"revoked {n} idle keys"
        f.status, f.decided_by, f.decided_at = "applied", pr.id, utcnow()
        audit(db, pr, "finding.apply", "finding", f.id, {"action": a, "result": done}, company_id=cid)
        return done
    dept = db.get(Department, a.get("department_id"))
    if dept is None or not pr.can_manage_dept(dept):
        raise HTTPException(403, "You cannot change this department")
    if t == "set_budget":
        _budget(db, dept.id, a["limit_usd"], a.get("hard_cap"))
        done = f"budget set to ${a['limit_usd']:,}"
    elif t == "set_goal":
        _goal(db, dept.id, a["goal"], pr.id)
        done = f"goal '{a['goal']['name']}' = {a['goal']['target']:g}"
    elif t == "kickstart":
        mk = month_key()
        parts = []
        if not db.scalar(select(Budget).where(Budget.department_id == dept.id, Budget.month == mk)):
            _budget(db, dept.id, a["budget_usd"], False)
            parts.append(f"budget ${a['budget_usd']:,}")
        if not db.scalar(select(RoiGoal).where(RoiGoal.department_id == dept.id, RoiGoal.active.is_(True))):
            _goal(db, dept.id, a["goal"], pr.id)
            parts.append(f"goal '{a['goal']['name']}'")
        done = ", ".join(parts) or "nothing to change (budget and goal already set)"
    else:
        raise HTTPException(400, f"Unknown action {t}")
    f.status, f.decided_by, f.decided_at = "applied", pr.id, utcnow()
    audit(db, pr, "finding.apply", "finding", f.id, {"action": a, "result": done}, company_id=dept.company_id)
    return done
