"""Two more swarm agents that only propose:
  Compliance  patterns of sensitive data in prompts -> suggest redaction
  Lookout     AI tools seen in network logs that the company hasn't sanctioned"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .models import (AgentRun, Company, ComplianceEvent, Department, Finding, Policy, SanctionedTool, ShadowHit, utcnow)
from .services.analytics import month_key, month_start

log = logging.getLogger("kestrel.sentinels")


def _filer(db: DB, agent: str):
    seen = {k for (k,) in db.execute(select(Finding.dedupe_key).where(Finding.ts >= month_start(), Finding.agent == agent))}
    count = [0]

    def file(**kw):
        if kw["dedupe_key"] in seen:
            return
        seen.add(kw["dedupe_key"])
        db.add(Finding(agent=agent, **kw))
        count[0] += 1
    return file, count


def run_compliance(db: DB, triggered_by: int | None = None) -> AgentRun:
    ar = AgentRun(agent="compliance", triggered_by=triggered_by)
    db.add(ar)
    db.commit()
    file, n = _filer(db, "compliance")
    try:
        since, mk = utcnow() - timedelta(days=7), month_key()
        rows = db.execute(select(ComplianceEvent.company_id, ComplianceEvent.department_id, func.count(ComplianceEvent.id))
                          .where(ComplianceEvent.ts >= since).group_by(ComplianceEvent.company_id, ComplianceEvent.department_id)).all()
        for cid, did, cnt in rows:
            if cnt < 5:
                continue
            pol = db.scalar(select(Policy).where(Policy.company_id == cid))
            mode = pol.pii_mode if pol else "log"
            dname = (db.get(Department, did).name if did else "people without a department")
            kinds: dict = {}
            for (k,) in db.execute(select(ComplianceEvent.kinds).where(ComplianceEvent.company_id == cid, ComplianceEvent.department_id == did,
                                                                      ComplianceEvent.ts >= since)):
                for kk, vv in (k or {}).items():
                    kinds[kk] = kinds.get(kk, 0) + vv
            top = ", ".join(f"{k} ×{v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:4])
            action = {"type": "set_pii_mode", "company_id": cid, "mode": "redact"} if mode == "log" else None
            file(company_id=cid, department_id=did, severity="warn", kind="compliance_pattern",
                 dedupe_key=f"compliance_pattern:{cid}:{did}:{mk}",
                 title=f"{dname}: {cnt} prompts with sensitive data in 7 days",
                 body=(f"Found: {top}. Policy is '{mode}'. "
                       + ("Approving switches the company to redact: those values are replaced with [EMAIL], [CARD] and so on "
                          "before any model sees them." if action else "Consider a short reminder to the team about what not to paste.")),
                 action=action)
        db.commit()
        ar.status, ar.summary = "ok", f"Filed {n[0]} new findings"
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.exception("compliance run failed")
        ar.status, ar.summary = "error", f"{type(e).__name__}: {e}"[:500]
    ar.finished_at = utcnow()
    db.add(ar)
    db.commit()
    return ar


def run_lookout(db: DB, triggered_by: int | None = None) -> AgentRun:
    ar = AgentRun(agent="lookout", triggered_by=triggered_by)
    db.add(ar)
    db.commit()
    file, n = _filer(db, "lookout")
    try:
        since = (utcnow() - timedelta(days=14)).strftime("%Y-%m-%d")
        mk = month_key()
        for co in db.scalars(select(Company)):
            known = {t.tool: t.status for t in db.scalars(select(SanctionedTool).where(SanctionedTool.company_id == co.id))}
            for tool, clients, hits in db.execute(select(ShadowHit.tool, func.count(func.distinct(ShadowHit.client)), func.sum(ShadowHit.hits))
                                                  .where(ShadowHit.company_id == co.id, ShadowHit.day >= since).group_by(ShadowHit.tool)):
                status = known.get(tool)
                if status == "sanctioned":
                    continue
                if status == "blocked" or clients >= 3:
                    file(company_id=co.id, severity="bad" if status == "blocked" else "warn", kind="shadow_ai",
                         dedupe_key=f"shadow_ai:{co.id}:{tool}:{mk}",
                         title=f"{tool} is in use at {co.name}: {clients} devices or people, {int(hits)} requests in 14 days"
                               + (" (blocked tool)" if status == "blocked" else ""),
                         body=("Seen in your DNS/proxy logs and not on the sanctioned list. Approving marks it sanctioned; "
                               "dismiss to keep watching. If it should not be used, mark it blocked on the Shadow AI page and offer "
                               "a governed alternative through the gateway."),
                         action={"type": "sanction_tool", "company_id": co.id, "tool": tool} if status != "blocked" else None)
        db.commit()
        ar.status, ar.summary = "ok", f"Filed {n[0]} new findings"
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.exception("lookout run failed")
        ar.status, ar.summary = "error", f"{type(e).__name__}: {e}"[:500]
    ar.finished_at = utcnow()
    db.add(ar)
    db.commit()
    return ar
