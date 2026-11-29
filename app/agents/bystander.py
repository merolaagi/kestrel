"""Bystander: the helper that stands beside every page. It watches what you are looking at, offers nudges
unprompted, and answers questions from the data you are allowed to see. Uses Claude when a key is set."""
from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from ..auth import Principal
from ..models import Finding
from ..services import analytics as A
from . import llm


def _ctx(db: DB, pr: Principal, company_id, dept_id) -> dict:
    s = A.summary(db, pr, 30, company_id, dept_id)
    models = A.breakdown(db, pr, "model", 30, company_id, dept_id, limit=6)
    depts = A.departments(db, pr, company_id) if pr.role != "member" else []
    q = select(Finding).where(Finding.status == "open")
    cf = company_id or pr.company_filter()
    if cf:
        q = q.where(Finding.company_id == cf)
    if pr.dept_filter():
        q = q.where(Finding.department_id == pr.dept_filter())
    findings = list(db.scalars(q.order_by(Finding.ts.desc()).limit(8)))
    return {"summary": s, "models": models, "departments": depts, "findings": findings}


def nudges(db: DB, pr: Principal, page: str, company_id=None, dept_id=None) -> list[dict]:
    c = _ctx(db, pr, company_id, dept_id)
    out: list[dict] = []
    if pr.role in ("company_admin", "owner") and (company_id or pr.company_filter()) and not c["departments"]:
        out.append({"severity": "warn", "go": "directory",
                    "text": "New workspace: add your first department, then invite people or issue gateway keys."})
    elif pr.role in ("company_admin", "owner") and c["summary"]["calls"] == 0 and c["departments"]:
        out.append({"severity": "info", "go": "keys",
                    "text": "No AI usage yet. Issue a gateway key, or import a usage export from your vendors."})
    for d in c["departments"]:
        if d["budget_pct"] is not None and d["budget_pct"] >= 80:
            out.append({"severity": "bad" if d["budget_pct"] >= 100 else "warn", "go": "departments",
                        "text": f"{d['name']} ({d['company']}) has used {d['budget_pct']:.0f}% of this month's budget."})
    no_goal = [d for d in c["departments"] if d["goal"] is None and d["calls"] > 20]
    if no_goal:
        out.append({"severity": "info", "go": "roi",
                    "text": f"{len(no_goal)} active department(s) have no ROI goal yet, e.g. {no_goal[0]['name']}."})
    if c["models"]:
        top = c["models"][0]
        if top.get("tier") == "frontier" and c["summary"]["cost"] and top["cost"] / c["summary"]["cost"] > 0.6:
            out.append({"severity": "info", "go": "models",
                        "text": f"{top['key']} is {top['cost'] / c['summary']['cost'] * 100:.0f}% of spend. Check whether simple tasks could use an economy model."})
    nf = len(c["findings"])
    if nf and page != "findings":
        out.append({"severity": "info", "go": "findings", "text": f"Scout has {nf} open finding(s) waiting for a decision."})
    if c["summary"]["errors"] and c["summary"]["calls"] and c["summary"]["errors"] / c["summary"]["calls"] > 0.03:
        out.append({"severity": "warn", "go": "spend",
                    "text": f"{c['summary']['errors']} calls failed or were blocked in 30 days ({c['summary']['errors'] / c['summary']['calls'] * 100:.1f}%)."})
    tips = {
        "keys": "Each key belongs to one person, so usage rolls up to their department automatically.",
        "roi": "Pick one metric per department. 'Value per $1' needs outcomes with a dollar value; 'hours saved' needs hours.",
        "people": "Names stay hidden until you give a reason. Every reveal is written to the audit log.",
        "policies": "An empty allow-list means every enabled model is allowed. Blocked models always win.",
        "import": "Export usage from a vendor console as CSV and map it here, so non-gateway usage is counted too.",
    }
    if page in tips:
        out.append({"severity": "info", "go": None, "text": tips[page]})
    return out[:6]


def _money(x: float) -> str:
    return f"${x:,.2f}"


def _rule_answer(q: str, c: dict, pr: Principal) -> str:
    ql = q.lower()
    s = c["summary"]
    if re.search(r"\b(model|models|which ai|llm)\b", ql):
        if not c["models"]:
            return "No model usage in the last 30 days in your view."
        rows = "; ".join(f"{m['key']} ({m['tier'] or 'n/a'}) {_money(m['cost'])}, {m['calls']:,} calls" for m in c["models"][:5])
        return f"Models used in the last 30 days: {rows}."
    if re.search(r"\b(spend|cost|money|bill|how much)\b", ql):
        top = ", ".join(f"{m['key']} {_money(m['cost'])}" for m in c["models"][:3])
        d = s["delta"]["cost"]
        trend = f" ({d:+.0f}% vs the previous 30)" if d is not None else ""
        return (f"Last 30 days: {_money(s['cost'])} across {s['calls']:,} calls and {s['tokens']:,} tokens{trend}. "
                f"Biggest models: {top or 'none yet'}.")
    if re.search(r"\b(budget|cap|over)\b", ql):
        hot = sorted([d for d in c["departments"] if d["budget_pct"] is not None], key=lambda d: -d["budget_pct"])[:3]
        none = [d["name"] for d in c["departments"] if d["budget"] is None and d["calls"]]
        txt = "; ".join(f"{d['name']} at {d['budget_pct']:.0f}% of {_money(d['budget'])}" for d in hot) or "No budgets set yet."
        return txt + "." + (f" Without a budget: {', '.join(none[:5])}." if none else "")
    if re.search(r"\b(roi|goal|value|worth|pay)\b", ql):
        g = [d for d in c["departments"] if d["goal"]]
        if not g:
            return "No ROI goals are set in your view. Open ROI goals, pick a department and set one metric with a target."
        return "; ".join(f"{d['name']}: {d['goal']['name']} {d['goal']['actual']:g} of {d['goal']['target']:g} ({d['goal']['pct'] or 0:.0f}%)" for d in g[:5]) + "."
    if re.search(r"\b(new|newcomer|start|kick|begin|adopt)\b", ql):
        f = [x for x in c["findings"] if x.kind in ("kickstart", "new_company", "low_adoption")]
        if not f:
            return "Scout has no open kick-start findings in your view. Run Scout from the Scout page to refresh."
        return " ".join(f"• {x.title}." for x in f[:4]) + " Open Scout to approve a plan."
    if re.search(r"\b(key|gateway|connect|integrate|api|base url)\b", ql):
        return ("Issue a personal key on Gateway → Keys, then point any OpenAI-compatible client at this server's /v1 "
                "with that key. Add the header X-Kestrel-Task (e.g. coding, summarize) so usage is tagged by kind of work.")
    if re.search(r"\b(who|person|people|individual|top user)\b", ql):
        if pr.role in ("analyst", "member"):
            return "Your role sees people only in aggregate. A department head or company admin can reveal names with a stated reason."
        return "Open People: rows are anonymous until you click Reveal names and give a reason (it is logged)."
    return ("I can answer about spend, models, budgets, ROI goals, newcomer departments, people and the gateway. "
            "Try: 'which models cost the most?' or 'which departments are near budget?'")


async def ask(db: DB, pr: Principal, question: str, page: str, company_id=None, dept_id=None) -> dict:
    c = _ctx(db, pr, company_id, dept_id)
    if llm.available():
        brief = {
            "viewer_role": pr.role, "page": page, "summary_30d": c["summary"], "top_models": c["models"],
            "departments": [{k: d[k] for k in ("name", "company", "headcount", "active_people", "cost", "mtd_cost",
                                               "budget", "budget_pct", "goal")} for d in c["departments"][:25]],
            "open_findings": [{"title": f.title, "severity": f.severity, "kind": f.kind} for f in c["findings"]],
        }
        text = await llm.complete(
            "You are Bystander, the helper inside Kestrel, an AI-usage governance platform. Answer only from the JSON "
            "data provided, which is already limited to what this viewer may see. Be concrete and brief (under 150 words), "
            "use numbers from the data, and suggest one next step in the app when useful (pages: Fleet, Spend, Models, "
            "Departments, ROI goals, People, Scout, Findings, Keys, Policies, Import). Never invent figures. "
            "Do not reveal individual names; the data has none.",
            f"Data:\n{json.dumps(brief, default=str)[:24000]}\n\nQuestion: {question}")
        if text:
            return {"answer": text, "source": "claude"}
    return {"answer": _rule_answer(question, c, pr), "source": "rules"}
