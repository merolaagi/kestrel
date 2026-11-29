"""Scout: the hawk-eye agent. Sweeps every company and department, scores AI maturity, finds the newcomers
and the gaps, and files findings. Findings that change something carry an `action` that a human approves."""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from ..models import (AgentRun, Budget, Company, Department, Finding, RoiGoal, UsageEvent as U, utcnow)
from ..services.analytics import month_key, month_start
from ..services.maturity import company_maturity
from . import llm
from .playbooks import for_kind

log = logging.getLogger("kestrel.scout")


def _r(x: float, step: int = 50) -> int:
    return max(step, int(round(x / step)) * step)


def _file(db: DB, seen: set, **kw) -> int:
    key = kw["dedupe_key"]
    if key in seen:
        return 0
    seen.add(key)
    db.add(Finding(agent="scout", **kw))
    return 1


def _kickstart_text(m: dict, pb: dict) -> str:
    uc = "\n".join(f"  {i + 1}. {u}" for i, u in enumerate(pb["use_cases"]))
    return (f"{m['department']} has {m['headcount']} people and {m['active_people']} used AI in the last 30 days "
            f"(maturity {m['score']}/100, {m['stage']}).\n\nStart with three use cases:\n{uc}\n\n"
            f"Suggested model tier: {pb['tier']}. Suggested first budget: ${pb['budget']}/month, soft cap. "
            f"Suggested first ROI goal: {pb['goal'][0]} = {pb['goal'][2]:g}.\n"
            f"Approving applies the budget and the goal if the department has none yet.")


def run(db: DB, triggered_by: int | None = None) -> AgentRun:
    ar = AgentRun(agent="scout", triggered_by=triggered_by)
    db.add(ar)
    db.commit()
    mk, ms = month_key(), month_start()
    seen = {k for (k,) in db.execute(select(Finding.dedupe_key).where(Finding.ts >= ms, Finding.agent == "scout"))}
    filed, scanned = 0, 0
    try:
        now = utcnow()
        days_in = (now - ms).days + 1
        dim = ((ms.replace(month=ms.month % 12 + 1, year=ms.year + (ms.month == 12))) - ms).days
        for co in db.scalars(select(Company).where(Company.status == "active")):
            cm = company_maturity(db, co)
            if cm["new_to_ai"]:
                newcomers = [d["department"] for d in cm["departments"] if d["stage"] == "Newcomer"]
                filed += _file(db, seen, company_id=co.id, severity="info", kind="new_company",
                               dedupe_key=f"new_company:{co.id}:{mk}",
                               title=f"{co.name} is early in its AI journey ({cm['stage']}, {cm['score']}/100)",
                               body=(f"{co.name} has been on AI for {cm['days_on_ai']} days. "
                                     f"Departments still at Newcomer: {', '.join(newcomers) or 'none'}. "
                                     "Each has its own kick-start finding below."))
            for m in cm["departments"]:
                scanned += 1
                dept = db.get(Department, m["department_id"])
                pb = for_kind(dept.kind)
                base = {"company_id": co.id, "department_id": dept.id}
                budget = db.scalar(select(Budget).where(Budget.department_id == dept.id, Budget.month == mk))
                goal = db.scalar(select(RoiGoal).where(RoiGoal.department_id == dept.id, RoiGoal.active.is_(True)))
                if m["stage"] == "Newcomer":
                    filed += _file(db, seen, **base, severity="info", kind="kickstart",
                                   dedupe_key=f"kickstart:{dept.id}:{mk}",
                                   title=f"Kick-start plan for {dept.name} at {co.name}",
                                   body=_kickstart_text(m, pb),
                                   action={"type": "kickstart", "department_id": dept.id, "budget_usd": pb["budget"],
                                           "goal": {"name": pb["goal"][0], "metric": pb["goal"][1], "target": pb["goal"][2]}})
                    continue
                spend30 = float(db.scalar(select(func.coalesce(func.sum(U.cost_usd), 0.0)).where(
                    U.department_id == dept.id, U.ts >= now - timedelta(days=30))) or 0)
                mtd = float(db.scalar(select(func.coalesce(func.sum(U.cost_usd), 0.0)).where(
                    U.department_id == dept.id, U.ts >= ms)) or 0)
                if not budget and spend30 > 0:
                    lim = _r(spend30 * 1.2)
                    filed += _file(db, seen, **base, severity="warn", kind="no_budget",
                                   dedupe_key=f"no_budget:{dept.id}:{mk}",
                                   title=f"{dept.name} at {co.name} spends ${spend30:,.0f}/30d with no budget",
                                   body=f"Suggested budget ${lim:,}/month (last 30 days plus 20%), soft cap with an 80% alert.",
                                   action={"type": "set_budget", "department_id": dept.id, "limit_usd": lim, "hard_cap": False})
                elif budget and days_in >= 3:
                    projected = mtd / days_in * dim
                    if projected > budget.limit_usd * 1.05:
                        filed += _file(db, seen, **base, severity="bad" if budget.hard_cap else "warn", kind="budget_burn",
                                       dedupe_key=f"budget_burn:{dept.id}:{mk}",
                                       title=f"{dept.name} at {co.name} is on pace for ${projected:,.0f} against a ${budget.limit_usd:,.0f} budget",
                                       body=(f"${mtd:,.0f} spent in {days_in} days. "
                                             + ("Hard cap is on: calls will be refused once the budget is used. "
                                                if budget.hard_cap else "Soft cap: calls keep flowing. ")
                                             + "Approve to raise the budget to the projected spend, or dismiss and talk to the team."),
                                       action={"type": "set_budget", "department_id": dept.id, "limit_usd": _r(projected * 1.05),
                                               "hard_cap": budget.hard_cap})
                if not goal and m["calls_30d"] > 20:
                    filed += _file(db, seen, **base, severity="info", kind="no_goal",
                                   dedupe_key=f"no_goal:{dept.id}:{mk}",
                                   title=f"{dept.name} at {co.name} uses AI but has no ROI goal",
                                   body=f"Suggested goal: {pb['goal'][0]} = {pb['goal'][2]:g}. Without a goal there is no way to tell if the spend pays off.",
                                   action={"type": "set_goal", "department_id": dept.id,
                                           "goal": {"name": pb["goal"][0], "metric": pb["goal"][1], "target": pb["goal"][2]}})
                if m["facts"]["simple_on_frontier_usd"] >= 20:
                    filed += _file(db, seen, **base, severity="warn", kind="frontier_on_simple",
                                   dedupe_key=f"frontier_on_simple:{dept.id}:{mk}",
                                   title=f"{dept.name} at {co.name} sends simple work to frontier models",
                                   body=(f"${m['facts']['simple_on_frontier_usd']:,.2f} in 30 days went to frontier-priced models for "
                                         "summaries, translation, chat and extraction. Economy models usually do these well at a "
                                         "fraction of the price. Suggest a default economy model for those task tags."))
                kicked = db.scalar(select(Finding.id).where(Finding.dedupe_key == f"kickstart:{dept.id}:{mk}"))
                if m["headcount"] >= 5 and m["signals"]["adoption"] < 35 and not kicked:  # a kick-start this month covers it
                    filed += _file(db, seen, **base, severity="info", kind="low_adoption",
                                   dedupe_key=f"low_adoption:{dept.id}:{mk}",
                                   title=f"Only {m['signals']['adoption']}% of {dept.name} at {co.name} uses AI",
                                   body=(f"{m['active_people']} of {m['headcount']} people were active in 30 days. "
                                         f"A 30-minute session on: {pb['use_cases'][0].lower()} usually moves this most."))
        db.commit()
        ar.status, ar.finished_at = "ok", utcnow()
        ar.summary = f"Scanned {scanned} departments, filed {filed} new findings"
    except Exception as e:  # keep the run record honest
        db.rollback()
        log.exception("scout run failed")
        ar.status, ar.finished_at, ar.summary = "error", utcnow(), f"{type(e).__name__}: {e}"[:500]
    db.add(ar)
    db.commit()
    return ar


async def narrate(finding: Finding) -> str | None:
    """Optional richer write-up for one finding (used by the Bystander when a key is configured)."""
    return await llm.complete(
        "You are Scout, an AI-adoption analyst. Rewrite the finding as a short, concrete note to the department head: "
        "what we saw, why it matters, the first step this week. Under 120 words, no headings.",
        f"Title: {finding.title}\n\n{finding.body}")
