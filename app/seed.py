"""Bootstrap: the owner account, the model catalog, and (optionally) a simulated fleet of companies so every
screen has data on first run. Simulated rows are tagged source='simulated' and can be wiped with --wipe-demo."""
from __future__ import annotations

import argparse
import logging
import os
import random
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DB

from .config import ROOT, settings
from .db import SessionLocal
from .models import (Budget, Company, Department, Outcome, Person, Policy, RoiGoal, UsageEvent, utcnow)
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
]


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


def seed_demo(db: DB, force: bool = False) -> list[str]:
    if demo_present(db) or (not force and db.scalar(select(Company.id).limit(1))):
        return []
    random.seed(7)
    demo_pw = os.environ.get("KESTREL_DEMO_PASSWORD") or secrets.token_urlsafe(10)
    pwh = hash_password(demo_pw)
    creds = []
    used = set()
    now = utcnow()
    month0 = datetime(now.year, now.month, 1)
    rows = []
    for ci, (name, industry, size, mat, days_on, depts) in enumerate(FLEET):
        slug = _slug(name)
        dom = slug.split("-")[0] + ".demo"
        co = Company(name=name, slug=slug, industry=industry, size_band=size, created_at=now - timedelta(days=days_on + 5))
        db.add(co)
        db.flush()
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
                        rows.append(dict(ts=day.replace(hour=random.randint(8, 18), minute=random.randint(0, 59)),
                                         company_id=co.id, department_id=d.id, person_id=p.id, platform=plat,
                                         provider={"c": "anthropic", "g": "openai"}.get(model[0], "google"), model=model,
                                         task_type=task, input_tokens=tin, output_tokens=tout,
                                         latency_ms=int(random.uniform(400, 4000)), bytes_in=tin * 4, bytes_out=tout * 4,
                                         status="ok" if random.random() > 0.015 else "error", source="simulated"))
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
    from collections import defaultdict
    spend30 = defaultdict(float)
    for r in rows:
        if r["ts"] >= now - timedelta(days=30):
            spend30[r["department_id"]] += r["cost_usd"]
    mat_by_co = {c.id: m for c, m in ((db.scalar(select(Company).where(Company.name == n)), m) for n, _, _, m, _, _ in FLEET)}
    for d in db.scalars(select(Department)):
        m = mat_by_co.get(d.company_id, 0)
        if spend30[d.id] <= 0 or (m < 0.2) or (m < 0.5 and random.random() < 0.5):
            continue
        factor = random.choice([0.8, 0.95, 1.2, 1.4, 1.6])
        db.add(Budget(department_id=d.id, month=month0.strftime("%Y-%m"), alert_pct=80, hard_cap=(d.kind == "finance"),
                      limit_usd=float(max(50, round(spend30[d.id] * factor / 50) * 50))))
    db.commit()
    log.info("seeded %d simulated usage rows", len(rows))
    return creds


def wipe_demo(db: DB) -> None:
    db.execute(delete(UsageEvent).where(UsageEvent.source == "simulated"))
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
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    if a.wipe_demo:
        with SessionLocal() as db:
            wipe_demo(db)
        print("Simulated demo data removed.")
    else:
        bootstrap()
