"""Bootstrap: the owner account, the model catalog, and (optionally) a simulated fleet of companies so every
screen has data on first run. Simulated rows are tagged source='simulated' and can be wiped with --wipe-demo."""
from __future__ import annotations

import argparse
import logging
import os
import random
import secrets
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DB

from .config import ROOT, settings
from .db import SessionLocal
from .models import (Budget, Build, Company, Department, Outcome, Person, Policy, RoiGoal, UsageEvent, utcnow)
from .pricing import ensure_catalog
from .security import hash_password

log = logging.getLogger("kestrel.seed")
CRED_FILE = ROOT / "data" / "initial_credentials.txt"

FIRST = ["Ava", "Liam", "Maya", "Noah", "Priya", "Ethan", "Sofia", "Arjun", "Chloe", "Diego", "Hana", "Isaac", "Jun",
         "Kiran", "Lena", "Mateo", "Nora", "Omar", "Pia", "Quinn", "Rosa", "Sam", "Tara", "Uma", "Victor", "Wen", "Yara",
         "Zane", "Aiko", "Bilal", "Cora", "Dev", "Elif", "Farah", "Gabe", "Ines", "Jonah", "Keya", "Luca", "Mina"]
LAST = ["Shah", "Nguyen", "Garcia", "Kim", "Patel", "Okafor", "Rossi", "Silva", "Chen", "Haddad", "Kowalski", "Mehta",
        "Ortiz", "Sato", "Adeyemi", "Larsen", "Moreau", "Novak", "Reyes", "Tanaka", "Weber", "Yilmaz", "Bose", "Costa"]

TASKS_BY_KIND = {
    "engineering": {"coding": 6, "analysis": 2, "summarize": 1, "research": 1},
    "support": {"support": 6, "summarize": 2, "translation": 1, "drafting": 1},
    "sales": {"drafting": 5, "research": 3, "summarize": 2},
    "marketing": {"drafting": 6, "research": 2, "translation": 1, "summarize": 1},
    "finance": {"data_extraction": 4, "analysis": 4, "summarize": 2},
    "operations": {"summarize": 4, "drafting": 3, "data_extraction": 2, "chat": 1},
    "legal": {"analysis": 5, "summarize": 3, "research": 2},
    "hr": {"drafting": 5, "chat": 3, "summarize": 2},
    "other": {"chat": 5, "summarize": 3, "drafting": 2},
}
PLATFORM_MODELS = {
    "gateway": ["claude-sonnet-5-5", "claude-haiku-5-5", "gpt-5-mini", "claude-opus-5-5", "gpt-5"],
    "copilot": ["gpt-4.1", "gpt-5"],
    "chatgpt_enterprise": ["gpt-5", "gpt-5-mini"],
    "claude_team": ["claude-sonnet-5-5", "claude-opus-5-5"],
    "gemini_workspace": ["gemini-2.5-flash", "gemini-2.5-pro"],
    "cursor": ["claude-sonnet-5-5", "gpt-5"],
}

# projects each kind of department builds: (name, kind, description, task type, visibility)
PROJECTS = {
    "engineering": [("Release notes writer", "agent", "Turns merged pull requests into customer-facing release notes.", "summarize", "company"),
                    ("Test case generator", "agent", "Suggests unit tests for a diff.", "coding", "team"),
                    ("Legacy code explainer", "agent", "Explains old modules before a refactor.", "coding", "private")],
    "support": [("Ticket triage", "workflow", "Routes incoming tickets to billing, technical or other, with a draft reply.", "support", "company"),
                ("Refund policy assistant", "agent", "Answers agents' refund questions from the policy handbook.", "support", "team"),
                ("Escalation summariser", "agent", "Summarises a long ticket thread for a supervisor.", "summarize", "private")],
    "sales": [("Account brief", "agent", "One-page brief on a prospect before a call.", "research", "company"),
              ("Proposal drafter", "agent", "First draft of a proposal from call notes.", "drafting", "private")],
    "marketing": [("Campaign copy studio", "app", "Drafts ad and email copy variants in the brand voice.", "drafting", "company"),
                  ("Competitor watch", "workflow", "Weekly summary of competitors' announcements.", "research", "team")],
    "finance": [("Invoice extractor", "workflow", "Pulls vendor, amount and due date from PDF invoices.", "data_extraction", "team"),
                ("Variance explainer", "agent", "Explains budget-vs-actual variances in plain English.", "analysis", "private")],
    "operations": [("Shift handover notes", "agent", "Summarises the shift log into a handover note.", "summarize", "company"),
                   ("SOP assistant", "agent", "Answers questions from standard operating procedures.", "chat", "team")],
    "legal": [("Clause comparer", "agent", "Compares a contract clause against our standard positions.", "analysis", "private")],
    "hr": [("Policy Q&A", "agent", "Answers employee questions from the handbook.", "chat", "company"),
           ("Job description writer", "agent", "Drafts job descriptions from a role brief.", "drafting", "team")],
}

# name, industry, size, maturity 0..1, days on AI, departments [(name, kind, headcount)]
FLEET = [
    ("Northwind Logistics", "Logistics", "500-1000", 0.85, 300,
     [("Engineering", "engineering", 18), ("Customer Support", "support", 14), ("Sales", "sales", 10),
      ("Operations", "operations", 12), ("Finance", "finance", 6)]),
    ("Bayview Health Partners", "Healthcare", "200-500", 0.55, 150,
     [("Clinical Operations", "operations", 12), ("Patient Support", "support", 10), ("Finance", "finance", 5),
      ("IT", "engineering", 6), ("HR", "hr", 4)]),
    ("Golden Gate Fuel & Mart", "Retail / convenience", "50-200", 0.22, 24,
     [("Store Operations", "operations", 9), ("Back Office", "finance", 4), ("Marketing", "marketing", 3)]),
    ("Meridian Legal LLP", "Legal services", "50-200", 0.12, 12,
     [("Litigation", "legal", 8), ("Corporate", "legal", 6), ("Admin & HR", "hr", 4)]),
    ("Sierra Robotics", "Manufacturing", "200-500", 0.68, 210,
     [("Firmware", "engineering", 12), ("Field Service", "support", 8), ("Sales", "sales", 6),
      ("Marketing", "marketing", 4), ("Legal", "legal", 2)]),
    # the sample struggling company: licences bought, little use, shadow AI, overspend on frontier models, no goals
    ("Harbor & Pine", "Home goods retail", "200-500", 0.1, 45,
     [("Marketing", "marketing", 14), ("Support", "support", 16), ("Engineering", "engineering", 12),
      ("Finance", "finance", 8), ("Operations", "operations", 12), ("HR", "hr", 8)]),
]
STRUGGLING = "Harbor & Pine"


def _write_creds(lines: list[str]) -> None:
    CRED_FILE.parent.mkdir(exist_ok=True)
    CRED_FILE.write_text("\n".join(lines) + "\n")
    try:
        os.chmod(CRED_FILE, 0o600)
    except OSError:
        pass


def ensure_owner(db: DB) -> list[str]:
    """Headless installs only: if KESTREL_OWNER_EMAIL and KESTREL_OWNER_PASSWORD are both set, create the owner.
    Otherwise the first person to open Kestrel creates the owner account on the setup screen."""
    email = os.environ.get("KESTREL_OWNER_EMAIL", "").strip().lower()
    pw = os.environ.get("KESTREL_OWNER_PASSWORD", "")
    if not (email and pw) or db.scalar(select(Person).where(Person.role == "owner")):
        return []
    db.add(Person(name=os.environ.get("KESTREL_OWNER_NAME", "Platform Owner"), email=email, title="Platform owner",
                  role="owner", password_hash=hash_password(pw), email_verified_at=utcnow(), signup_source="setup"))
    db.commit()
    return [f"owner           {email}  (password from KESTREL_OWNER_PASSWORD)"]


def _slug(name: str) -> str:
    return name.lower().replace("&", "and").replace(" ", "-").replace(".", "")


def demo_present(db: DB) -> bool:
    return bool(db.scalar(select(Company.id).where(Company.slug.in_([_slug(n) for n, *_ in FLEET])).limit(1)))


def _pick(weights: dict) -> str:
    return random.choices(list(weights), weights=list(weights.values()))[0]


def harbor_missing(db: DB) -> bool:
    return demo_present(db) and db.scalar(select(Company.id).where(Company.name == STRUGGLING)) is None


def seed_demo(db: DB, force: bool = False, only: str | None = None) -> list[str]:
    """The demo fleet. only=<company name> adds just that one (used to add Harbor & Pine to an older demo)."""
    if only is None and (demo_present(db) or (not force and db.scalar(select(Company.id).limit(1)))):
        return []
    random.seed(7)
    demo_pw = os.environ.get("KESTREL_DEMO_PASSWORD") or secrets.token_urlsafe(10)
    pwh = hash_password(demo_pw)
    creds = []
    used = set()
    now = utcnow()
    month0 = datetime(now.year, now.month, 1)
    rows = []
    new_cos = []
    for ci, (name, industry, size, mat, days_on, depts) in enumerate(FLEET):
        if only and name != only:
            continue
        slug = _slug(name)
        dom = slug.split("-")[0] + ".demo"
        co = Company(name=name, slug=slug, industry=industry, size_band=size, created_at=now - timedelta(days=days_on + 5))
        db.add(co)
        db.flush()
        new_cos.append(co.id)
        if mat > 0.5:
            db.add(Policy(company_id=co.id, blocked_models=["deepseek-chat"] if industry == "Healthcare" else [],
                          max_tier="frontier"))
        people_by_dept = {}
        for di, (dname, kind, head) in enumerate(depts):
            d = Department(company_id=co.id, name=dname, kind=kind)
            db.add(d)
            db.flush()
            ppl = []
            for i in range(head):
                while True:
                    fn, ln = random.choice(FIRST), random.choice(LAST)
                    em = f"{fn}.{ln}@{dom}".lower()
                    if em not in used:
                        used.add(em)
                        break
                role = "dept_head" if i == 0 else "member"
                p = Person(company_id=co.id, department_id=d.id, name=f"{fn} {ln}", email=em, role=role,
                           signup_source="seed", email_verified_at=now,
                           title=("Head of " + dname) if i == 0 else random.choice(["Specialist", "Analyst", "Associate", "Lead", "Manager"]))
                if ci == 0 and (i == 0 and di in (0, 1)):
                    p.password_hash = pwh
                    creds.append(f"dept_head       {em}  {demo_pw}   ({dname}, {name})")
                db.add(p)
                ppl.append(p)
            db.flush()
            people_by_dept[d] = ppl
            # budgets and goals for the more mature companies
            if mat >= 0.6 and kind != "legal":
                metric = "value_per_dollar" if kind in ("engineering", "sales", "support") else "hours_saved"
                db.add(RoiGoal(department_id=d.id, name="Value per $1 of AI spend" if metric == "value_per_dollar" else "Hours saved this month",
                               metric=metric, target=4.0 if metric == "value_per_dollar" else head * 6.0,
                               hourly_rate_usd=65.0, month=month0.strftime("%Y-%m")))
        if ci == 0:
            for role, label in (("company_admin", "admin"), ("analyst", "analyst")):
                em = f"{label}@{dom}"
                db.add(Person(company_id=co.id, name=f"Northwind {label.title()}", email=em, role=role,
                              signup_source="seed", email_verified_at=now,
                              title=role.replace("_", " ").title(), password_hash=pwh))
                creds.append(f"{role:<15} {em}  {demo_pw}")
        db.flush()

        # ---- projects people built (only where AI has taken root)
        from .engine.runner import simple_agent_graph
        projects_by_dept = {}
        if mat >= 0.4:
            for d, ppl in people_by_dept.items():
                plist = []
                for pi, (pname, pkind, pdesc, ptask, pvis) in enumerate(PROJECTS.get(d.kind, [])):
                    owner = ppl[min(len(ppl) - 1, 1 + pi)]
                    b = Build(company_id=co.id, department_id=d.id, owner_id=owner.id, kind=pkind, name=pname,
                              slug=f"{slug}-{_slug(pname)}"[:80], description=pdesc, visibility=pvis,
                              status="published" if pvis != "private" else "draft",
                              graph=simple_agent_graph("claude-sonnet-5-5", pdesc, []),
                              created_at=now - timedelta(days=random.randint(10, min(60, days_on))))
                    db.add(b)
                    db.flush()
                    plist.append((b, ptask))
                projects_by_dept[d.id] = plist

        # ---- simulated usage: one aggregated row per person, day, platform and model
        platforms = ["gateway", "copilot", "chatgpt_enterprise", "claude_team", "gemini_workspace", "cursor"]
        for d, ppl in people_by_dept.items():
            tasks = TASKS_BY_KIND.get(d.kind, TASKS_BY_KIND["other"])
            dept_mat = max(0.05, min(1.0, mat + random.uniform(-0.2, 0.15)))
            adopters = ppl[: max(1, int(len(ppl) * dept_mat))]
            plats = random.sample(platforms, k=max(1, int(1 + dept_mat * 3)))
            if d.kind == "engineering" and "cursor" not in plats:
                plats.append("cursor")
            for p in adopters:
                intensity = random.lognormvariate(0, 0.6) * (0.5 + dept_mat)
                start_day = min(days_on, 60)
                for back in range(start_day, -1, -1):
                    day = now - timedelta(days=back)
                    if day.weekday() >= 5 and random.random() < 0.8:
                        continue
                    ramp = 1.0 if days_on > 60 else (start_day - back + 1) / (start_day + 1)
                    if random.random() > min(0.95, 0.35 + dept_mat * 0.6) * ramp:
                        continue
                    for _ in range(random.randint(1, 3)):
                        plat = random.choice(plats)
                        model = random.choice(PLATFORM_MODELS[plat])
                        task = _pick(tasks)
                        if task in ("summarize", "translation", "chat", "data_extraction") and random.random() < 0.5:
                            model = random.choice(["claude-haiku-5-5", "gpt-5-mini", "gemini-2.5-flash"]) \
                                if dept_mat > 0.5 else model
                        calls = max(1, int(random.gauss(6, 3) * intensity))
                        tin = int(calls * random.uniform(9000, 40000) * (2.5 if task == "coding" else 1))
                        tout = int(tin * random.uniform(0.15, 0.45))
                        bid = None
                        plist = projects_by_dept.get(d.id) or []
                        if plist and random.random() < 0.35:
                            b, ptask = random.choice(plist)
                            # a project's busy days: launch weeks and the odd heavy batch run
                            if b.visibility == "private" or random.random() < 0.6:
                                bid, task, plat = b.id, ptask, "studio"
                                model = random.choice(["claude-sonnet-5-5", "claude-haiku-5-5", "gpt-5-mini"])
                                if (now - day).days % 17 == b.id % 17:
                                    tin, tout = tin * 6, tout * 6
                        rows.append(dict(ts=day.replace(hour=random.randint(8, 18), minute=random.randint(0, 59)),
                                         company_id=co.id, department_id=d.id, person_id=p.id, platform=plat,
                                         provider={"c": "anthropic", "g": "openai"}.get(model[0], "google"), model=model,
                                         task_type=task, input_tokens=tin, output_tokens=tout,
                                         latency_ms=int(random.uniform(400, 4000)), bytes_in=tin * 4, bytes_out=tout * 4,
                                         status="ok" if random.random() > 0.015 else "error", source="simulated", build_id=bid))
                # outcomes
                if mat >= 0.45 and random.random() < 0.7:
                    for _ in range(random.randint(1, 4)):
                        kind = {"support": "tickets_resolved", "engineering": "code_merged", "sales": "revenue_influenced"}.get(d.kind, "hours_saved")
                        qty = random.randint(2, 30) if kind != "revenue_influenced" else random.randint(1, 3)
                        if kind == "hours_saved":
                            qty = random.randint(2, 14)
                        val = {"tickets_resolved": qty * 9.0, "code_merged": qty * 18.0,
                               "revenue_influenced": qty * random.randint(40, 160), "hours_saved": qty * 65.0}[kind]
                        db.add(Outcome(department_id=d.id, person_id=p.id, kind=kind, quantity=qty, value_usd=val,
                                       source=random.choice(["self", "kpi", "estimate"]),
                                       ts=now - timedelta(days=random.randint(0, min(25, (now - month0).days + 20))),
                                       note="seeded demo outcome"))
    db.flush()
    # price the simulated rows
    from .models import ModelPrice
    from .pricing import cost
    prices = {m.model: m for m in db.scalars(select(ModelPrice))}
    for r in rows:
        r["cost_usd"] = cost(prices.get(r["model"]), r["input_tokens"], r["output_tokens"]) if r["status"] == "ok" else 0.0
    db.bulk_insert_mappings(UsageEvent, rows)
    db.flush()
    # one Run per project, person and day, so project history matches the usage it caused
    from .models import Run
    runs = defaultdict(lambda: [0, 0, 0.0, 0, None])
    for r in rows:
        if r.get("build_id"):
            k = (r["build_id"], r["person_id"], r["ts"].date())
            x = runs[k]
            x[0] += r["input_tokens"]; x[1] += r["output_tokens"]; x[2] += r["cost_usd"]; x[3] += r["status"] != "ok"; x[4] = r["ts"]
    run_rows = [dict(build_id=b, person_id=p, company_id=None, trigger="chat", input="(simulated)", output="(simulated run)",
                     status="error" if x[3] else "ok", error="Model returned an error" if x[3] else "", steps=[],
                     input_tokens=x[0], output_tokens=x[1], cost_usd=round(x[2], 6), started_at=x[4], finished_at=x[4])
                for (b, p, _), x in runs.items()]
    if run_rows:
        bco = {b.id: b.company_id for b in db.scalars(select(Build).where(Build.id.in_({r["build_id"] for r in run_rows})))}
        for r in run_rows:
            r["company_id"] = bco[r["build_id"]]
        db.bulk_insert_mappings(Run, run_rows)
        for bid, n in Counter(r["build_id"] for r in run_rows).items():
            b = db.get(Build, bid)
            b.run_count = n
            b.last_run_at = max(r["started_at"] for r in run_rows if r["build_id"] == bid)
    db.flush()
    spend30 = defaultdict(float)
    for r in rows:
        if r["ts"] >= now - timedelta(days=30):
            spend30[r["department_id"]] += r["cost_usd"]
    mat_by_co = {c.id: m for c, m in ((db.scalar(select(Company).where(Company.name == n)), m) for n, _, _, m, _, _ in FLEET) if c}
    for d in db.scalars(select(Department).where(Department.company_id.in_(new_cos))):
        m = mat_by_co.get(d.company_id, 0)
        if spend30[d.id] <= 0 or (m < 0.2) or (m < 0.5 and random.random() < 0.5):
            continue
        factor = random.choice([0.8, 0.95, 1.2, 1.4, 1.6])
        db.add(Budget(department_id=d.id, month=month0.strftime("%Y-%m"), alert_pct=80, hard_cap=(d.kind == "finance"),
                      limit_usd=float(max(50, round(spend30[d.id] * factor / 50) * 50))))
    db.commit()
    log.info("seeded %d simulated usage rows", len(rows))
    hp = db.scalar(select(Company).where(Company.name == STRUGGLING))
    if hp is not None:
        creds += seed_struggling(db, hp, pwh, demo_pw)
    return creds


def seed_struggling(db: DB, co: Company, pwh: str, demo_pw: str) -> list[str]:
    """Harbor & Pine: the problems Kestrel exists to fix, plus the crew's first conversation about them."""
    from .crew import engine as CE
    from .crew.registry import CREW
    from .engine.runner import simple_agent_graph
    from .models import Build, Channel, ComplianceEvent, Run, SanctionedTool, ShadowHit
    rnd = random.Random(42)
    now = utcnow()
    depts = {d.name: d for d in db.scalars(select(Department).where(Department.company_id == co.id))}
    people = {d: list(db.scalars(select(Person).where(Person.department_id == d.id))) for d in depts.values()}
    admin = Person(company_id=co.id, name="Harbor Admin", email="admin@harbor.demo", role="company_admin", title="IT Director",
                   signup_source="seed", email_verified_at=now, password_hash=pwh)
    db.add(admin)
    heads = {n: people[d][0] for n, d in depts.items()}
    heads["Support"].password_hash = pwh
    db.flush()
    creds = [f"company_admin   admin@harbor.demo  {demo_pw}   (Harbor & Pine, the struggling sample)",
             f"dept_head       {heads['Support'].email}  {demo_pw}   (Support, Harbor & Pine)"]

    # Marketing pays frontier prices for short drafts and summaries
    mk = depts["Marketing"]
    for back in range(0, 20):
        day = now - timedelta(days=back)
        for p in people[mk][:3]:
            tin = rnd.randint(60_000, 180_000)
            tout = int(tin * 0.3)
            db.add(UsageEvent(ts=day.replace(hour=rnd.randint(9, 17)), company_id=co.id, department_id=mk.id, person_id=p.id,
                              platform="gateway", provider="anthropic", model="claude-opus-5-5", task_type=rnd.choice(["summarize", "drafting"]),
                              input_tokens=tin, output_tokens=tout, cost_usd=round(tin / 1e6 * 15 + tout / 1e6 * 75, 4),
                              latency_ms=rnd.randint(1500, 6000), bytes_in=tin * 4, bytes_out=tout * 4, status="ok", source="simulated"))

    # people paste customer details; nothing is redacted because there is no policy
    sup = depts["Support"]
    for i in range(14):
        p = rnd.choice(people[sup])
        db.add(ComplianceEvent(ts=now - timedelta(days=rnd.randint(0, 6), hours=rnd.randint(0, 9)), company_id=co.id, department_id=sup.id,
                               person_id=p.id, platform="gateway", model="gpt-5", kinds=rnd.choice([{"email": 1}, {"email": 2, "phone": 1}, {"card": 1}]),
                               action="log"))

    # unapproved AI tools on the network
    for tool, domain, n in (("ChatGPT (personal)", "chatgpt.com", 23), ("DeepSeek", "chat.deepseek.com", 6),
                            ("Perplexity", "perplexity.ai", 9), ("Gemini app", "gemini.google.com", 11)):
        pool = [x for ps in people.values() for x in ps]
        for who in rnd.sample(pool, n):
            for back in rnd.sample(range(0, 12), 3):
                db.add(ShadowHit(company_id=co.id, day=(now - timedelta(days=back)).strftime("%Y-%m-%d"), domain=domain, tool=tool,
                                 client=who.email, person_id=who.id, hits=rnd.randint(3, 40), source="simulated"))
    db.add(SanctionedTool(company_id=co.id, tool="Gemini app", status="sanctioned", note="Included in Workspace"))

    # two teams built the same thing without knowing
    g = simple_agent_graph("kestrel-sim-large", "Draft a polite reply to the customer email below. Keep it under 150 words.", [])
    b1 = Build(company_id=co.id, department_id=sup.id, owner_id=heads["Support"].id, kind="agent", name="Customer reply drafter",
               slug="customer-reply-drafter", description="Drafts replies to customer emails for the support team to review.",
               status="published", visibility="company", graph=g, run_count=31, last_run_at=now - timedelta(days=1))
    b2 = Build(company_id=co.id, department_id=mk.id, owner_id=heads["Marketing"].id, kind="agent", name="Email response writer",
               slug="email-response-writer", description="Writes responses to customer emails about orders and returns.",
               status="draft", visibility="team", graph=g, run_count=4, last_run_at=now - timedelta(days=3))
    db.add_all([b1, b2])
    db.flush()
    for i in range(12):
        ok = rnd.random() > 0.3
        db.add(Run(build_id=b1.id, person_id=rnd.choice(people[sup]).id, company_id=co.id, trigger="chat", input="Customer asks where order is",
                   output="Draft reply…" if ok else "", status="ok" if ok else "error", error="" if ok else "Model timed out",
                   input_tokens=900, output_tokens=220, cost_usd=0.01, started_at=now - timedelta(days=rnd.randint(0, 12)),
                   finished_at=now - timedelta(days=rnd.randint(0, 12))))

    # channels: where the company and the crew work together
    def chan(name, kind, topic, crew, dept=None):
        ch = Channel(company_id=co.id, name=name, kind=kind, topic=topic, crew=crew, department_id=dept.id if dept else None,
                     created_by=admin.id)
        db.add(ch)
        db.flush()
        return ch
    every = list(CREW)
    cmd = chan("ai-command", "command", "Leaders and the crew coordinate AI across Harbor & Pine", every)
    rollout = chan("ai-rollout", "project", "Getting every team started: lessons, first uses, wins", ["conductor", "tutor", "coach", "adoption", "delivery"])
    ideas = chan("ai-ideas", "project", "Every AI idea, in one place. Intake sizes it and checks for duplicates", ["conductor", "intake", "delivery", "assay"])
    risk = chan("ai-risk", "project", "Data protection, unapproved tools and spend", ["conductor", "compliance", "lookout", "finops", "command"])
    for n, d in depts.items():
        chan(n.lower() + "-ai", "department", f"{n}: using AI in our work", ["conductor", "tutor", "coach", "intake"], d)
    db.flush()

    def say(ch, who, text):
        p = CE.create_post(db, ch, text, "person", person_id=who.id)
        db.flush()
        CE.respond_sync(db, p)
        db.flush()

    say(cmd, admin, "We bought AI licences for everyone three months ago and almost nobody uses them. Where do we start?")
    say(rollout, heads["Support"], "How do I get my team to write better prompts? Most of them tried once and gave up.")
    say(ideas, heads["Operations"], "Can we get an agent that drafts replies to customer emails about orders and returns?")
    say(risk, heads["Support"], "Is it OK to paste a customer's email into ChatGPT to draft a reply?")
    say(risk, heads["Finance"], "Why is our AI bill so high this month? Marketing alone looks expensive.")
    p = CE.create_post(db, cmd, CE.brief_text(db, co.id), "crew", crew_key="conductor", meta={"brief": True})
    from .activity import log_event
    log_event(co.id, "crew.brief", "Conductor posted the situation brief", actor="Conductor", actor_type="crew", link="#sync", db=db)
    db.commit()
    return creds


def wipe_demo(db: DB) -> None:
    db.execute(delete(UsageEvent).where(UsageEvent.source == "simulated"))
    from .models import Activity, Build, Channel, Task
    for c in db.scalars(select(Company).where(Company.slug.in_([_slug(n) for n, *_ in FLEET]))):
        for m in (Activity, Task, Channel, Build):
            db.execute(delete(m).where(m.company_id == c.id))
    from .models import ApiKey, AuditLog, Finding
    for c in db.scalars(select(Company).where(Company.slug.in_([_slug(n) for n, *_ in FLEET]))):
        pids = [p for (p,) in db.execute(select(Person.id).where(Person.company_id == c.id))]
        if pids:
            db.execute(delete(ApiKey).where(ApiKey.person_id.in_(pids)))
            db.execute(delete(AuditLog).where(AuditLog.company_id == c.id))
        db.execute(delete(Finding).where(Finding.company_id == c.id))
        db.execute(delete(UsageEvent).where(UsageEvent.company_id == c.id))
        db.execute(delete(Person).where(Person.company_id == c.id))
        db.delete(c)
    db.commit()


def bootstrap() -> None:
    with SessionLocal() as db:
        ensure_catalog(db)
        creds = ensure_owner(db)
        if settings.seed_demo and db.scalar(select(Person).where(Person.role == "owner")):
            demo = seed_demo(db)
            creds += demo
            if demo:
                from .agents import scout
                scout.run(db)
        if creds:
            _write_creds(["Kestrel initial sign-ins (change these passwords after first sign-in):", *creds])
            log.warning("Initial credentials written to %s", CRED_FILE)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--wipe-demo", action="store_true", help="delete the simulated companies and usage")
    ap.add_argument("--add-sample", action="store_true", help="add Harbor & Pine, the sample struggling company, and print its sign-ins")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    if a.add_sample:
        from .main import migrate
        migrate()
        with SessionLocal() as db:
            if db.scalar(select(Company.id).where(Company.name == STRUGGLING)):
                print(f"{STRUGGLING} is already loaded. Sign in as admin@harbor.demo, or as the owner.")
            else:
                ensure_catalog(db)
                os.environ.setdefault("KESTREL_DEMO_PASSWORD", secrets.token_urlsafe(10))
                lines = seed_demo(db, force=True, only=STRUGGLING)
                print(f"{STRUGGLING} added. Sign-ins:")
                print("\n".join("  " + x for x in lines))
    elif a.wipe_demo:
        with SessionLocal() as db:
            wipe_demo(db)
        print("Simulated demo data removed.")
    else:
        bootstrap()
