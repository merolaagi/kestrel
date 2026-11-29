"""Kestrel's crew: role agents every company gets, coordinated by the Conductor.

Each crew member has a mission, the snapshots it reads, words that make the Conductor route to it, and a
data-backed reply used when no model key is configured (with a key, the same facts go to the model as tools).
Replies may hand off with @Name; hand-offs chain at most three deep per thread."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from sqlalchemy.orm import Session as DB

from . import data as D


@dataclass
class Crew:
    key: str
    name: str
    group: str
    role: str
    mission: str
    reads: list
    triggers: tuple
    sim: Callable = field(repr=False, default=None)


def _pct(x):
    return f"{x}% of budget" if x is not None else "no budget set"


def _worst(rows, n=3):
    return rows[:n]


# ------------------------------------------------------------------ data-backed replies (no model needed)
def sim_conductor(db: DB, cid: int, text: str, ch) -> tuple[str, list, list]:
    return ("I'll route this. " + "Asking the right people below.", [], [])


def sim_adoption(db, cid, text, ch):
    rows = D.adoption(db, cid)
    if not rows:
        return "No departments yet, so there is nothing to measure. Add departments in Directory first.", [], []
    low = [r for r in rows if r["adoption_pct"] < 40]
    lines = [f"• {r['department']}: {r['adoption_pct']}% active, {r['learning_pct']}% have taken a lesson, "
             f"{'no ROI goal' if not r['has_goal'] else 'goal set'}, {'no budget' if not r['has_budget'] else 'budget set'}" for r in _worst(rows)]
    causes = []
    if any(not r["learning_pct"] for r in low):
        causes.append("people were never shown how (no lessons taken)")
    if any(not r["has_goal"] for r in low):
        causes.append("nobody owns the outcome (no ROI goal)")
    if any(not r["has_budget"] for r in low):
        causes.append("no budget, so managers avoid it")
    tasks = [{"title": f"Kick-start AI in {r['department']}", "kind": "task", "owner": "delivery", "department_id": r["department_id"],
              "detail": f"Adoption {r['adoption_pct']}%. Pair a 30-minute Foundations session with one use case from the playbook."} for r in low[:3]]
    return ("Adoption by department, lowest first:\n" + "\n".join(lines) +
            (f"\nLikely root causes: {'; '.join(causes)}." if causes else "") +
            ("\n@Coach can you get these teams into Foundations level 1? @Delivery please put the kick-starts in the next sprint." if low else
             "\nEveryone is above 40%. Next lever is value: @Auditor can check goals against outcomes."),
            ["coach", "delivery"] if low else ["auditor"], tasks)


def sim_coach(db, cid, text, ch):
    a, rows = D.academy(db, cid), D.adoption(db, cid)
    lag = [r for r in rows if r["learning_pct"] < 25][:3]
    tasks = [{"title": f"Enrol {r['department']} in AI foundations level 1", "kind": "task", "owner": "tutor", "department_id": r["department_id"],
              "detail": "Three short lessons: what AI is good at, a first good prompt, what never goes in a prompt."} for r in lag]
    msg = (f"Learning so far: {a['learners']} of {a['people']} people ({a['learner_pct']}%) have started, {a['lessons_passed']} lessons passed, "
           f"{a['certificates']} certificates.")
    if lag:
        msg += "\nI'm enrolling " + ", ".join(r["department"] for r in lag) + " in AI foundations level 1 and will recognise the first finishers here. @Tutor please tailor the first lesson for each team."
    return msg, (["tutor"] if lag else []), tasks


def sim_tutor(db, cid, text, ch):
    low = text.lower()
    if re.search(r"paste|customer|personal|email|confidential|allowed|safe", low):
        return ("Short answer: not into a personal ChatGPT account. Use Kestrel's AI engine or an approved tool through the gateway: "
                "it is logged, and your company's policy can redact names, emails and card numbers before anything reaches a model.\n"
                "Rule of thumb: no customer identifiers, no passwords or keys, no health or payment data, unless your policy says redaction is on.\n"
                "Take the 7-minute lesson \"Using AI safely at work\" in Academy → AI foundations.", ["compliance"], [])
    if re.search(r"prompt|how do i|how to|start", low):
        return ("Start with Academy → AI foundations, lesson \"Asking well: the five-part prompt\". Three tips that fix most prompts: say who it's for, give an example of a good answer, "
                "and ask it to say when it's unsure. Then try one real task from your week in the AI engine.", [], [])
    return ("For each team I recommend: Foundations L1 for everyone, Builders L1 for one volunteer per team, Managers L1 for the department head. "
            "I'll nudge each person with their next lesson.", [], [])


def sim_intake(db, cid, text, ch):
    from ..auth import Principal
    from ..engine import echo
    from ..models import Person
    from sqlalchemy import select
    admin = db.scalar(select(Person).where(Person.company_id == cid, Person.role == "company_admin")) or db.scalar(
        select(Person).where(Person.company_id == cid))
    dups = echo.similar(db, Principal(admin), text) if admin else []
    words = len(text.split())
    value = "high" if re.search(r"every|daily|all|hundreds|each|customers", text.lower()) else "medium"
    effort = "low" if words < 40 and not re.search(r"integrat|api|system|sap|salesforce", text.lower()) else "medium"
    title = re.sub(r"^(can we|could we|we need|i want|please)\s+", "", text.strip(), flags=re.I)[:90]
    task = {"title": f"Idea: {title}", "kind": "idea", "owner": "intake", "detail": text[:1000]}
    if dups:
        d = dups[0]
        also = "".join(f" Also close: **{x['name']}** ({x['visibility']}, {x['status']})." for x in dups[1:2])
        return (f"Logged as an idea. Before we build: this looks like **{d['name']}** ({int(d['score'] * 100)}% similar, {d['runs']} runs).{also} "
                "Recommendation: reuse it, or fork it if yours differs, and tell me how. Value " + value + ", effort " + effort + ".",
                [], [task])
    rec = "build" if effort == "low" else "build with Architect's help"
    return (f"Logged as an idea. Value {value}, effort {effort}. Nothing similar exists, so I recommend **{rec}**: start it in the AI engine's Build mode. "
            "@Delivery can you slot it into the next sprint?", ["delivery"], [task])


def sim_delivery(db, cid, text, ch):
    open_ = [t for t in D.tasks(db, cid) if t["status"] in ("open", "doing")]
    if not open_:
        return "No open work. When ideas or kick-starts come in, I'll plan them into two-week sprints.", [], []
    plan = open_[:5]
    return ("Sprint plan (next two weeks), in order:\n" + "\n".join(f"{i + 1}. {t['title']}" + (f" — {t['department']}" if t["department"] else "")
                                                               for i, t in enumerate(plan)) +
            "\nStand-up here each morning; I'll flag anything blocked to @Command.", [], [{"_start": [t["id"] for t in plan]}])


def sim_assay(db, cid, text, ch):
    b = D.builds(db, cid)["builds"]
    if not b:
        return "No agents or apps to evaluate yet.", [], []
    untested = [x for x in b if x["runs_14d"] == 0]
    failing = [x for x in b if x["runs_14d"] and x["failed_14d"] / x["runs_14d"] >= 0.2]
    lines = [f"• {x['name']}: {x['failed_14d']}/{x['runs_14d']} runs failed" for x in failing[:4]]
    msg = f"Quality check on {len(b)} builds: {len(untested)} have no test runs in 14 days" + (", and these are failing:\n" + "\n".join(lines) if lines else ".")
    tasks = [{"title": f"Fix failing runs: {x['name']}", "kind": "task", "owner": "improver"} for x in failing[:3]]
    return msg + ("\n@Improver please propose fixes." if failing else ""), (["improver"] if failing else []), tasks


def sim_improver(db, cid, text, ch):
    b = [x for x in D.builds(db, cid)["builds"] if x["kind"] != "app"]
    props = []
    for x in b[:6]:
        if not x["has_guard"]:
            props.append(f"• {x['name']}: add a Guard block (redacts personal data, blocks injection)")
        elif not x["has_critic"] and x["failed_14d"]:
            props.append(f"• {x['name']}: add a Critic block to catch wrong answers before they ship")
        elif not x["tools"]:
            props.append(f"• {x['name']}: it answers from memory only; attach Knowledge or Web search")
    if not props:
        return "Nothing to improve right now: every agent has guards and passes its runs.", [], []
    return ("Proposed edits (I test each on the last runs' inputs before anyone adopts them):\n" + "\n".join(props[:4]) +
            "\nOwners: open the build's canvas and approve, or ask me to explain.", [], [])


def sim_command(db, cid, text, ch):
    blocked = [t for t in D.tasks(db, cid) if t["status"] == "blocked"]
    f = D.findings(db, cid)
    failing = [x for x in D.builds(db, cid)["builds"] if x["failed_14d"]]
    msg = f"Open problems: {len(f)} findings, {len(blocked)} blocked tasks, {len(failing)} builds with failures."
    tasks = [{"title": f"Own finding: {x['title'][:120]}", "kind": "task", "owner": "command"} for x in f[:2] if x["severity"] != "info"]
    return msg + " Each now has an owner and a next step on the Sync board; nothing stays red without a name.", [], tasks


def sim_reader(db, cid, text, ch):
    k = D.knowledge(db, cid)["knowledge_bases"]
    unused = [x for x in k if x["docs"] and not x["used_by_agents"]]
    if not k:
        return "No documents yet. Drop handbooks, FAQs or spec sheets into Knowledge and I'll route them to the agents that need them.", [], []
    return (f"{len(k)} knowledge bases, {sum(x['docs'] for x in k)} documents." +
            (" Not used by any agent yet: " + ", ".join(x["name"] for x in unused) + ". Attach them to a Model block with a Knowledge block." if unused else "")), [], []


def sim_auditor(db, cid, text, ch):
    v, b = D.value(db, cid), D.builds(db, cid)["builds"]
    graded = []
    for x in b[:5]:
        rate = 1 - (x["failed_14d"] / x["runs_14d"]) if x["runs_14d"] else None
        grade = "n/a (no runs)" if rate is None else "A" if rate >= .95 else "B" if rate >= .85 else "C" if rate >= .7 else "D"
        graded.append(f"• {x['name']}: {grade}")
    return (f"Accountability check: {v['departments_with_goals']} of {v['departments']} departments have an ROI goal; ${v['value_logged_mtd']:,.0f} of value logged this month.\n"
            + ("Agent grades (14-day run success):\n" + "\n".join(graded) if graded else "No agents to grade yet.")), [], []


def sim_finops(db, cid, text, ch):
    s = D.spend(db, cid)
    rows = [f"• {r['department']}: ${r['mtd']:,.0f} this month ({_pct(r['pct'])})" for r in s["by_department"][:4]]
    tip = (f"\n${s['opportunity_usd']:,.0f}/month could be saved by routing simple work to economy models; an admin can approve it from Findings."
           if s["opportunity_usd"] >= 5 else "")
    return (f"Spend this month: ${s['total_mtd']:,.0f}.\n" + "\n".join(rows) + tip +
            (" Top models: " + ", ".join(f"{m['model']} ${m['cost']:,.0f}" for m in s["top_models"]) if s["top_models"] else "")), [], []


def sim_compliance(db, cid, text, ch):
    r = D.risk(db, cid)
    kinds = ", ".join(f"{k} ×{v}" for k, v in sorted(r["kinds"].items(), key=lambda x: -x[1])[:4]) or "none"
    return (f"Sensitive data seen in prompts in the last 7 days: {r['events_7d']} events ({kinds}). Policy is '{r['pii_mode']}'." +
            (" I recommend 'redact' so names, emails and card numbers are replaced before any model sees them." if r["pii_mode"] in ("off", "log") and r["events_7d"] else "")), [], []


def sim_lookout(db, cid, text, ch):
    r = D.risk(db, cid)
    un = [t for t in r["shadow_tools"] if t["status"] != "sanctioned"]
    if not r["shadow_tools"]:
        return "No network logs yet, so I can't see unapproved AI tools. An admin can upload DNS or proxy logs on Shadow AI.", [], []
    return ("AI tools seen on the network (14 days): " + ", ".join(f"{t['tool']} ({t['clients']} devices, {t['status']})" for t in r["shadow_tools"][:5]) +
            (". Unapproved tools usually mean people want something the approved setup doesn't give them. @Tutor can show them the governed way." if un else ".")), (["tutor"] if un else []), []


CREW: dict[str, Crew] = {c.key: c for c in [
    Crew("conductor", "Conductor", "Coordination", "Super agent",
         "Run the work from idea to value for the whole company: route every request to the right crew member or team, keep "
         "everyone in sync across channels, Slack and Teams, and publish a daily situation brief.",
         ["tasks", "adoption", "spend", "risk", "findings", "academy"], (), sim_conductor),
    Crew("tutor", "Tutor", "Adoption & value", "Guide & teacher",
         "Sit beside each person: show their next step, teach AI by role through the Academy, and answer 'how do I…' and 'is it OK to…' questions.",
         ["academy", "adoption"], ("how do i", "how to", "teach", "learn", "lesson", "prompt", "is it ok", "can i", "allowed", "safe to"), sim_tutor),
    Crew("intake", "Intake", "Adoption & value", "Idea funnel",
         "Collect every AI idea in one place, check it is complete and feasible, size value and effort, look for something "
         "already built, and recommend reuse, buy or build.",
         ["builds", "tasks"], ("idea", "could we", "can we get", "we need an", "automate", "agent that", "app that", "request", "wish"), sim_intake),
    Crew("adoption", "Adoption", "Adoption & value", "Adoption & root cause",
         "Watch adoption against target per department, find the root cause when it lags, and check every launch earns the value it promised.",
         ["adoption", "value"], ("nobody uses", "adoption", "usage", "licen", "struggl", "where do we start", "not using", "low use"), sim_adoption),
    Crew("coach", "Coach", "Adoption & value", "People & agent performance",
         "Make people and agents better at AI: skills per team, fair token budgets per person and agent, recognition for good work, a fair path for those behind.",
         ["academy", "adoption", "spend"], ("training", "skills", "coach", "recogn", "budget per", "tokens per", "upskill"), sim_coach),
    Crew("delivery", "Delivery", "Delivery & quality", "Rollout sprints",
         "Run two-week AI rollout sprints over everything the company has committed to: plan, daily stand-up, review and retro.",
         ["tasks"], ("plan", "sprint", "rollout", "roll out", "timeline", "deadline", "when can"), sim_delivery),
    Crew("assay", "Assay", "Delivery & quality", "Evaluation",
         "Evaluate every agent and app before and after launch: run history, failures, test coverage, quality scores.",
         ["builds"], ("quality", "wrong answer", "accura", "test", "evaluat", "failing", "hallucin"), sim_assay),
    Crew("improver", "Improver", "Delivery & quality", "Agent improvement",
         "Propose concrete edits to agents (guards, critics, tools, instructions), test each on held-out inputs, and ask the owner before adopting.",
         ["builds"], ("improve", "better", "tune", "fix the agent", "optimi"), sim_improver),
    Crew("command", "Command", "Operations & audit", "Command center",
         "Make sure every AI problem is owned, worked and verified: detect, assign, escalate stalls, close with evidence.",
         ["tasks", "findings", "builds"], ("broken", "down", "error", "incident", "issue", "blocked", "problem", "outage"), sim_command),
    Crew("reader", "Reader", "Operations & audit", "Document intake",
         "Read documents people drop in, work out what they are and whose, and route them into knowledge bases and agents.",
         ["knowledge"], ("document", "pdf", "file", "upload", "handbook", "docs", "spreadsheet"), sim_reader),
    Crew("auditor", "Auditor", "Operations & audit", "Audit & accountability",
         "Hold AI to account: score decisions against outcomes, check ROI goals against logged value, grade every agent.",
         ["value", "builds", "findings"], ("audit", "grade", "accountab", "worth it", "roi", "value"), sim_auditor),
    Crew("finops", "FinOps", "Governance", "Spend",
         "Keep AI spend in line with value: budgets, routing to cheaper models, spikes, idle keys.",
         ["spend"], ("spend", "cost", "bill", "expensive", "money", "budget", "tokens", "invoice"), sim_finops),
    Crew("compliance", "Compliance", "Governance", "Data protection",
         "Keep personal data and secrets out of models: watch prompts, recommend redaction or blocking, explain the rules.",
         ["risk"], ("customer email", "personal data", "pii", "paste", "privacy", "gdpr", "confidential", "hipaa", "card number"), sim_compliance),
    Crew("lookout", "Lookout", "Governance", "Shadow AI",
         "Find AI tools used outside the approved ones and help people move to the governed way.",
         ["risk"], ("chatgpt", "shadow", "deepseek", "perplexity", "unapproved", "personal account", "gemini app"), sim_lookout),
]}
NAMES = {c.name.lower(): c.key for c in CREW.values()}


def route(text: str, present: list[str], limit: int = 2) -> list[str]:
    """Conductor's routing: which crew in the room should answer an un-mentioned message."""
    low = text.lower()
    scores = []
    for k in present:
        c = CREW.get(k)
        if not c or k == "conductor":
            continue
        s = sum(1 for t in c.triggers if t in low)
        if s:
            scores.append((s, k))
    scores.sort(reverse=True)
    picked = [k for _, k in scores[:limit]]
    if not picked and "tutor" in present and "?" in text:
        picked = ["tutor"]
    return picked
