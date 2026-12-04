"""vix mode (2.13): Kestrel as the agent workspace of one company, vix (the simulated data-center company), opened
from vix's Agent lab.

Turned on by vix when it starts this Kestrel (KESTREL_MODE=vix, VIX_BRIDGE_SECRET, VIX_URL, VIX_MCP_URL):

- One company, "vix". Its departments, its founder (the owner), its simulated staff and its agents are kept in
  step by vix through the bridge. People who sign up join vix as members instead of getting a workspace of their own.
- The bridge: vix calls any Kestrel API as a named person by sending the shared secret (x-vix-bridge) and the
  person's email (x-vix-as). The founder opens Kestrel from vix with a short-lived signed link (/auth/vix?t=...).
- Agents people build here can use vix itself: its MCP server (data, workbooks, connectors, the tool library) is the
  one private address the HTTP and MCP blocks may reach, and the shelf gains ready-made vix specialists.
- Hybrid or headless. While vix is hybrid, people sign in and build. When vix goes headless (the council recommends,
  the founder approves), vix's agents adopt what people built, people's sign-in stops (the founder keeps the bridge),
  and the engine keeps running the adopted agents for vix.
- vix sends its own agents' model usage here, so budgets, ROI goals, Scout, FinOps and the drill-downs cover the
  agents and the people together.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .db import SessionLocal, get_db
from .models import (AppSetting, Budget, Build, Company, Department, Person, RoiGoal, Run, UsageEvent, utcnow)

SECRET = os.environ.get("VIX_BRIDGE_SECRET", "")
VIX_URL = os.environ.get("VIX_URL", "").rstrip("/")
VIX_MCP_URL = os.environ.get("VIX_MCP_URL", "").rstrip("/")
VIX_PUBLIC_URL = os.environ.get("VIX_PUBLIC_URL", "").rstrip("/")
SLUG = "vix"
SOURCES = {"founder": "vix-founder", "staff": "vix-staff", "agent": "vix-agent"}


def _naive(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None)


def enabled() -> bool:
    return os.environ.get("KESTREL_MODE", "").strip().lower() == "vix" and len(SECRET) >= 32


# ------------------------------------------------------------------ the company and its mode
_cid: list = [None]


def company(db: DB) -> Company:
    co = db.scalar(select(Company).where(Company.slug == SLUG))
    if co is None:
        co = Company(name="vix", slug=SLUG, industry="Digital infrastructure (simulated)", size_band="agents + people")
        db.add(co)
        db.flush()
    _cid[0] = co.id
    return co


def company_id() -> int | None:
    if _cid[0] is None and enabled():
        with SessionLocal() as db:
            company(db)
            db.commit()
    return _cid[0]


_mode: list = ["", 0.0]


def mode() -> str:
    """hybrid (people and agents) or headless (agents only). Cached for a few seconds."""
    if not enabled():
        return ""
    if time.monotonic() - _mode[1] > 5:
        with SessionLocal() as db:
            row = db.get(AppSetting, "vix.mode")
        _mode[0], _mode[1] = (row.value if row and row.value in ("hybrid", "headless") else "hybrid"), time.monotonic()
    return _mode[0]


def headless() -> bool:
    return mode() == "headless"


def _set_mode(db: DB, m: str) -> None:
    row = db.get(AppSetting, "vix.mode")
    if row is None:
        db.add(AppSetting(key="vix.mode", value=m, secret=False))
    else:
        row.value = m
    _mode[1] = 0.0


def bootstrap() -> None:
    if not enabled():
        return
    with SessionLocal() as db:
        company(db)
        db.commit()


# ------------------------------------------------------------------ the bridge (vix → Kestrel, server to server)
def is_bridge(request: Request) -> bool:
    sent = request.headers.get("x-vix-bridge", "")
    return enabled() and bool(sent) and hmac.compare_digest(sent, SECRET)


def bridge_person(request: Request, db: DB) -> Person | None:
    """The person vix acts as: x-vix-as (an email), else the founder."""
    if not is_bridge(request):
        return None
    email = request.headers.get("x-vix-as", "").strip().lower()
    q = select(Person).where(func.lower(Person.email) == email) if email else \
        select(Person).where(Person.role == "owner").order_by(Person.id)
    p = db.scalar(q)
    return p if p is not None and p.active else None


def blocked_session(p: Person) -> bool:
    """While vix is headless, only the founder (owner) keeps a browser session."""
    return enabled() and headless() and p.role != "owner"


def allowed_url(url: str) -> bool:
    """The only private addresses agents may reach in vix mode: vix's own HQ and MCP server."""
    if not enabled():
        return False
    return any(base and (url == base or url.startswith(base + "/") or url.startswith(base + "?"))
               for base in (VIX_URL, VIX_MCP_URL))


def _sign(email: str, exp: int) -> str:
    return hmac.new(SECRET.encode(), f"enter|{email}|{exp}".encode(), hashlib.sha256).hexdigest()


def enter_token(email: str, ttl: int = 120) -> str:
    exp = int(time.time()) + ttl
    raw = f"{email}|{exp}|{_sign(email, exp)}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def read_token(t: str) -> str | None:
    try:
        raw = base64.urlsafe_b64decode(t + "=" * (-len(t) % 4)).decode()
        email, exp, sig = raw.rsplit("|", 2)
        if int(exp) < time.time() or not hmac.compare_digest(sig, _sign(email, int(exp))):
            return None
        return email
    except (ValueError, UnicodeDecodeError):
        return None


def need_bridge(request: Request) -> None:
    if not is_bridge(request):
        raise HTTPException(404, "Not found")


router = APIRouter()


@router.get("/auth/vix")
def enter(t: str, request: Request, db: DB = Depends(get_db)):
    """The founder (or a person vix names) arrives from vix's Agent lab with a signed link valid for two minutes."""
    from .auth import audit, client_ip, create_session, set_session_cookie, Principal
    if not enabled():
        raise HTTPException(404, "Not found")
    email = read_token(t)
    if email == "@owner":   # the founder: whoever owns this Kestrel
        p = db.scalar(select(Person).where(Person.role == "owner", Person.active.is_(True)).order_by(Person.id))
    else:
        p = db.scalar(select(Person).where(func.lower(Person.email) == (email or "").lower())) if email else None
    if p is None or not p.active or blocked_session(p):
        return RedirectResponse("/#link-expired", status_code=303)
    token, s = create_session(db, p, request)
    audit(db, Principal(p), "auth.vix_enter", "person", p.id, ip=client_ip(request))
    db.commit()
    resp = RedirectResponse("/", status_code=303)
    set_session_cookie(resp, request, token)
    return resp


@router.get("/api/vix/state")
def state():
    """Public: whether this Kestrel is vix's, and who runs vix right now (the UI shows it)."""
    if not enabled():
        return {"on": False}
    return {"on": True, "mode": mode(), "vix_url": VIX_PUBLIC_URL or VIX_URL}


# ------------------------------------------------------------------ sync: departments, founder, staff, agents
class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: str = Field(min_length=3, max_length=200)
    dept: str = ""
    title: str = Field("", max_length=120)
    role: str = Field("member", pattern="^(dept_head|member|analyst|company_admin)$")
    active: bool = True


class DeptIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field("other", max_length=40)
    budget_usd: float | None = None


class SyncIn(BaseModel):
    founder: dict = {}
    departments: list[DeptIn] = []
    staff: list[PersonIn] = []
    agents: list[PersonIn] = []
    mode: str = Field("", pattern="^(|hybrid|headless)$")
    outcomes: list[dict] = []    # [{key, dept, kind, quantity, value_usd, note}] from vix's KPIs, once per key


def _upsert_person(db: DB, co: Company, depts: dict, x: PersonIn, source: str) -> Person:
    email = x.email.strip().lower()
    p = db.scalar(select(Person).where(func.lower(Person.email) == email))
    d = depts.get(x.dept)
    if p is None:
        p = Person(name=x.name, email=email, company_id=co.id, department_id=d.id if d else None, title=x.title or "",
                   role=x.role, password_hash=None, active=x.active, signup_source=source, email_verified_at=utcnow())
        db.add(p)
    elif p.signup_source in SOURCES.values():   # only people vix made; a real person's account is theirs
        p.name, p.title, p.role, p.active = x.name, x.title or p.title, x.role, x.active
        p.department_id = d.id if d else p.department_id
    return p


@router.post("/api/vix/sync")
def sync(body: SyncIn, request: Request, db: DB = Depends(get_db)):
    need_bridge(request)
    co = company(db)
    have = {d.name: d for d in db.scalars(select(Department).where(Department.company_id == co.id))}
    for d in body.departments:
        if d.name not in have:
            have[d.name] = Department(company_id=co.id, name=d.name, kind=d.kind or "other")
            db.add(have[d.name])
        else:
            have[d.name].kind = d.kind or have[d.name].kind
    db.flush()
    month = utcnow().strftime("%Y-%m")
    for d in body.departments:
        if d.budget_usd and not db.scalar(select(Budget).where(Budget.department_id == have[d.name].id, Budget.month == month)):
            db.add(Budget(department_id=have[d.name].id, month=month, limit_usd=float(d.budget_usd), hard_cap=False))
    f = body.founder or {}
    if f.get("email"):
        email = str(f["email"]).strip().lower()
        p = db.scalar(select(Person).where(func.lower(Person.email) == email))
        if p is None:
            owner = db.scalar(select(Person).where(Person.role == "owner"))
            if owner is None:
                db.add(Person(name=str(f.get("name") or "Founder")[:160], email=email, title="Founder", role="owner",
                              password_hash=None, email_verified_at=utcnow(), signup_source=SOURCES["founder"]))
    n = {"staff": 0, "agents": 0}
    seen: set = set()
    for x in body.staff + body.agents:
        if x.email.strip().lower() in seen:
            raise HTTPException(422, f"{x.email} is listed twice")
        seen.add(x.email.strip().lower())
    for x in body.staff:
        _upsert_person(db, co, have, x, SOURCES["staff"])
        n["staff"] += 1
    for x in body.agents:
        _upsert_person(db, co, have, x, SOURCES["agent"])
        n["agents"] += 1
    from .models import OUTCOME_KINDS, Outcome
    for o in body.outcomes[:500]:
        key, d = f"vix:{o.get('key')}", have.get(str(o.get("dept") or ""))
        if not o.get("key") or d is None or db.scalar(select(Outcome.id).where(Outcome.department_id == d.id, Outcome.note.like(key + "%"))):
            continue
        db.add(Outcome(department_id=d.id, kind=o.get("kind") if o.get("kind") in OUTCOME_KINDS else "other",
                       quantity=float(o.get("quantity") or 0), value_usd=float(o.get("value_usd") or 0), source="kpi",
                       note=(key + " " + str(o.get("note") or ""))[:400]))
        n.setdefault("outcomes", 0)
        n["outcomes"] += 1
    if body.mode:
        _set_mode(db, body.mode)
    db.commit()
    return {"company_id": co.id, "departments": {k: v.id for k, v in have.items()}, **n, "mode": mode()}


class ModeIn(BaseModel):
    mode: str = Field(pattern="^(hybrid|headless)$")


@router.post("/api/vix/mode")
def set_mode(body: ModeIn, request: Request, db: DB = Depends(get_db)):
    """Headless: end every session except the founder's. Hybrid: people may sign in again."""
    need_bridge(request)
    from .models import Session as S_
    _set_mode(db, body.mode)
    ended = 0
    if body.mode == "headless":
        ids = [p.id for p in db.scalars(select(Person).where(Person.role != "owner"))]
        if ids:
            ended = db.execute(S_.__table__.delete().where(S_.person_id.in_(ids))).rowcount or 0
    db.commit()
    return {"mode": mode(), "sessions_ended": ended}


# ------------------------------------------------------------------ vix's own agents' usage
class UsageRow(BaseModel):
    id: int
    ts: float
    agent_email: str = ""
    dept: str = ""
    provider: str = ""
    model: str = ""
    in_tokens: int = 0
    out_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    ok: bool = True
    error: str = ""
    task: str = "other"
    bytes_in: int = 0
    bytes_out: int = 0


class UsageIn(BaseModel):
    rows: list[UsageRow] = Field(default_factory=list, max_length=5000)


TASKS = {"chat", "analysis", "summarize", "drafting", "coding", "research", "support", "translation", "data_extraction", "other"}


@router.post("/api/vix/usage")
def usage(body: UsageIn, request: Request, db: DB = Depends(get_db)):
    """Model calls vix's agents made outside Kestrel, so governance sees the whole company. Idempotent per call id."""
    need_bridge(request)
    co = company(db)
    depts = {d.name: d.id for d in db.scalars(select(Department).where(Department.company_id == co.id))}
    people = {p.email: p for p in db.scalars(select(Person).where(Person.company_id == co.id))}
    rids = [f"vix:{r.id}" for r in body.rows]
    seen = set(db.scalars(select(UsageEvent.request_id).where(UsageEvent.request_id.in_(rids)))) if rids else set()
    added = 0
    for r in body.rows:
        rid = f"vix:{r.id}"
        if rid in seen:
            continue
        p = people.get(r.agent_email.lower()) if r.agent_email else None
        db.add(UsageEvent(ts=_naive(r.ts), company_id=co.id,
                          department_id=(p.department_id if p and p.department_id else depts.get(r.dept)),
                          person_id=p.id if p else None, platform="other", provider=(r.provider or "")[:40], model=(r.model or "")[:120],
                          task_type=r.task if r.task in TASKS else "other", input_tokens=r.in_tokens, output_tokens=r.out_tokens,
                          cost_usd=r.cost_usd, latency_ms=r.latency_ms, bytes_in=r.bytes_in, bytes_out=r.bytes_out,
                          status="ok" if r.ok else "error", request_id=rid, error=(r.error or "")[:300], source="connector"))
        added += 1
    db.commit()
    return {"added": added, "skipped": len(body.rows) - added}


# ------------------------------------------------------------------ what vix reads back
def _kind(p: Person | None) -> str:
    if p is None:
        return "nobody"
    if p.signup_source == SOURCES["agent"]:
        return "agent"
    if p.signup_source == SOURCES["staff"]:
        return "staff"
    if p.role == "owner":
        return "founder"
    return "person"   # a real person who signed up or was invited


@router.get("/api/vix/summary")
def summary(request: Request, days: int = 30, db: DB = Depends(get_db)):
    """Who builds and runs what: people (real and simulated) against vix's agents, for vix's readiness score."""
    need_bridge(request)
    co = company(db)
    since_dt = _naive(time.time() - days * 86400)
    people = {p.id: p for p in db.scalars(select(Person).where((Person.company_id == co.id) | (Person.role == "owner")))}
    kinds = {pid: _kind(p) for pid, p in people.items()}
    by_kind: dict = {}
    for p in people.values():
        k = kinds[p.id]
        e = by_kind.setdefault(k, {"people": 0, "active": 0})
        e["people"] += 1
        e["active"] += int(bool(p.active))
    builds = list(db.scalars(select(Build).where(Build.company_id == co.id, Build.status != "archived")))
    bstat: dict = {}
    for b in builds:
        k = kinds.get(b.owner_id, "nobody")
        e = bstat.setdefault(k, {"builds": 0, "published": 0, "adopted": 0, "made_by_agents": 0})
        e["builds"] += 1
        e["published"] += int(b.status == "published")
        e["adopted"] += int(k == "agent" and "adopted from" in (b.deviation_note or ""))
        e["made_by_agents"] += int(k == "agent" and "adopted from" not in (b.deviation_note or ""))
    rstat: dict = {}
    for r in db.scalars(select(Run).where(Run.company_id == co.id, Run.started_at >= since_dt)):
        k = kinds.get(r.person_id, "nobody")   # who ran it, not who owns the build now
        e = rstat.setdefault(k, {"runs": 0, "ok": 0, "error": 0, "waiting": 0, "cost": 0.0})
        e["runs"] += 1
        e["ok"] += int(r.status == "ok")
        e["error"] += int(r.status in ("error", "blocked"))
        e["waiting"] += int(r.status == "waiting")
        e["cost"] += r.cost_usd or 0
    ustat: dict = {}
    for pid, src, n, tin, tout, cost in db.execute(
            select(UsageEvent.person_id, UsageEvent.source, func.count(), func.sum(UsageEvent.input_tokens),
                   func.sum(UsageEvent.output_tokens), func.sum(UsageEvent.cost_usd))
            .where(UsageEvent.company_id == co.id, UsageEvent.ts >= since_dt).group_by(UsageEvent.person_id, UsageEvent.source)):
        k = "vix agents (outside Kestrel)" if src == "connector" else kinds.get(pid, "nobody")
        e = ustat.setdefault(k, {"calls": 0, "tokens": 0, "cost": 0.0})
        e["calls"] += n
        e["tokens"] += int((tin or 0) + (tout or 0))
        e["cost"] += float(cost or 0)
    goals = db.scalar(select(func.count(RoiGoal.id)).join(Department, RoiGoal.department_id == Department.id)
                      .where(Department.company_id == co.id)) or 0
    recent = [{"id": b.id, "name": b.name, "kind": b.kind, "owner": people[b.owner_id].name if b.owner_id in people else "",
               "owner_kind": kinds.get(b.owner_id, "nobody"), "status": b.status, "runs": b.run_count,
               "updated": b.updated_at.isoformat() if b.updated_at else None}
              for b in sorted(builds, key=lambda b: b.updated_at or b.created_at, reverse=True)[:25]]
    from .main import __version__
    return {"version": __version__, "mode": mode(), "company_id": co.id, "people": by_kind, "builds": bstat, "runs": rstat,
            "usage": ustat, "roi_goals": goals, "recent": recent, "days": days}


class AdoptIn(BaseModel):
    build_ids: list[int] = []
    human_built: bool = False
    note: str = Field("", max_length=300)


@router.post("/api/vix/adopt")
def adopt(body: AdoptIn, request: Request, db: DB = Depends(get_db)):
    """Hand people's builds to vix's agents: each goes to the agent of its department (or vix's first agent),
    keeps its history, and gets an 'adopted from' note. The engine keeps running it, now as the agent's."""
    need_bridge(request)
    from .auth import audit, Principal
    co = company(db)
    people = {p.id: p for p in db.scalars(select(Person).where((Person.company_id == co.id) | (Person.role == "owner")))}
    agents = [p for p in people.values() if p.signup_source == SOURCES["agent"] and p.active]
    if not agents:
        raise HTTPException(409, "vix has sent no agents to adopt the builds yet")
    by_dept = {}
    for a in agents:
        by_dept.setdefault(a.department_id, a)
    q = select(Build).where(Build.company_id == co.id, Build.status != "archived")
    rows = [b for b in db.scalars(q) if (b.id in body.build_ids) or
            (body.human_built and _kind(people.get(b.owner_id)) in ("staff", "person", "founder", "nobody"))]
    done = []
    founder = next((p for p in people.values() if p.role == "owner"), None)
    for b in rows:
        if _kind(people.get(b.owner_id)) == "agent":
            continue
        to = by_dept.get(b.department_id) or agents[0]
        was = people[b.owner_id].name if b.owner_id in people else "nobody"
        b.deviation_note = ((b.deviation_note or "") + f"\nadopted from {was} by {to.name}"
                            + (f": {body.note}" if body.note else "")).strip()
        b.owner_id = to.id
        if b.visibility == "private":
            b.visibility = "team"
        done.append({"id": b.id, "name": b.name, "from": was, "to": to.name})
    if founder is not None:
        audit(db, Principal(founder), "vix.adopt", "build", ",".join(str(d["id"]) for d in done)[:60], {"count": len(done)},
              company_id=co.id)
    db.commit()
    return {"adopted": done}


# ------------------------------------------------------------------ vix specialists on the shelf
VIX_SPECIALISTS = [
    ("vix_analyst", "Data analyst",
     "Answers questions from vix's data: the warehouse, CRM, finance and the simulated world, with the numbers checked.",
     "You are a data analyst at vix, a simulated data-center company. Use the vix tools to find the right data source "
     "(wb_catalog, bi_metrics), query it (wb_query, bi_explore, crm_query, fin_summary) and answer exactly. Say which "
     "source and filters you used. Never invent a number.",
     ["wb_catalog", "wb_query", "wb_explain", "bi_metrics", "bi_metric", "bi_explore_model", "bi_explore", "crm_describe",
      "crm_query", "fin_summary", "dept_compare", "explain_figure"], "Every number names its source and filters."),
    ("vix_viz", "Dashboard builder",
     "Turns a question into a checked worksheet or a dashboard in vix's Workbooks, or a Looker Studio report link.",
     "You build visualizations in vix. Find the data (wb_catalog, bi_metrics), check it with wb_query, then either ask an "
     "analyst agent to author a worksheet (wb_author), pin an explore (bi_pin_explore) or save a dashboard of metrics "
     "(bi_save_dashboard). For Looker Studio, give the report link (looker_report_link). Report what you built and where.",
     ["wb_catalog", "wb_query", "wb_author", "bi_metrics", "bi_explore_model", "bi_explore", "bi_pin_explore",
      "bi_save_dashboard", "looker_status", "looker_report_link", "company_run_status", "company_report"],
     "Names what was built and where to open it; the data was checked first."),
    ("vix_toolsmith", "Tool smith",
     "Makes the tools a workflow needs in vix's tool library: drafts the code, writes tests, runs them and publishes.",
     "You make tools for vix's workflows. Check the library first (tools_library) and reuse a tool when one fits. "
     "Otherwise draft one with tool_create (a run(...) function using only math, statistics, json, datetime and re), "
     "add tests, run tool_test until it passes, then tool_publish. Report the tool's slug and what it does.",
     ["tools_library", "tool_create", "tool_update", "tool_test", "tool_publish", "skills_library", "skill_get"],
     "The tool's tests pass before it is published; an existing tool is reused when it fits."),
    ("vix_connector", "Connector scout",
     "Finds which connector holds the data a job needs, what is connected and what to connect next.",
     "You know vix's connectors. List them (connectors_catalog), check what is connected and what each holds, and say "
     "which one the job needs, what is missing and the next step to connect it. Use wb_catalog to see what has landed.",
     ["connectors_catalog", "wb_catalog", "looker_status", "guide_next_steps"], ""),
]


def shelf_entries(agent, node) -> list:
    """(key, group, name, description, graph factory) for the shelf, when vix mode is on."""
    if not enabled() or not VIX_MCP_URL:
        return []
    out = []
    for key, name, desc, system, tools, critic in VIX_SPECIALISTS:
        def make(system=system, tools=tools, critic=critic):
            g = agent(system, ("mcp",), critic=critic)
            for n in g["nodes"]:
                if n["type"] == "mcp":
                    n["config"].update({"url": VIX_MCP_URL, "tools": list(tools), "secret": ""})
                    n["label"] = "vix"
            return g
        out.append((key, "vix", name, desc, make))
    return out
