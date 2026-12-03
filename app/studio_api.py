"""Studio API: the AI engine chat, builds (agents, workflows, apps), runs, knowledge bases, vault, schedules,
comments, sharing, app hosting, and company integrations."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from . import settings_store as S
from .config import settings as boot
from .auth import Principal, audit, client_ip, current, optional
from .db import get_db
from .engine import architect, echo, knowledge, llm
from .engine.runner import BLOCKS, SYSTEMS, TEMPLATES, GraphError, simple_agent_graph, start_run, template, validate
from .integrations import notify
from .models import (Build, BuildComment, BuildVersion, ChannelLink, CompanyIntegration, Conversation,
                     KBChunk, KBDoc, KnowledgeBase, Message, Person, Run, Schedule, VaultSecret, utcnow)
from .services import governance as G

api = APIRouter(prefix="/api")
apps = APIRouter()
ADMINS = ("owner", "company_admin")


# ------------------------------------------------------------------ permissions
def can_view(pr: Principal, b: Build) -> bool:
    if pr.is_owner or b.visibility == "public":
        return True
    if b.company_id != pr.person.company_id:
        return False
    return (pr.role in ("company_admin", "analyst") or b.owner_id == pr.id or b.visibility == "company"
            or (b.visibility == "team" and b.department_id == pr.person.department_id)
            or (pr.role == "dept_head" and b.department_id == pr.person.department_id))  # heads see all their team's work


def can_edit(pr: Principal, b: Build) -> bool:
    if pr.is_owner or b.owner_id == pr.id:
        return True
    if b.company_id != pr.person.company_id:
        return False
    return pr.role == "company_admin" or (pr.role == "dept_head" and b.department_id == pr.person.department_id)


def _build(db: DB, pr: Principal, bid: int, edit: bool = False) -> Build:
    b = db.get(Build, bid)
    if b is None or not can_view(pr, b):
        raise HTTPException(404, "Build not found")
    if edit and not can_edit(pr, b):
        raise HTTPException(403, "Only the owner, their department head or a company admin can change this build")
    return b


def _company_id(pr: Principal) -> int:
    if pr.person.company_id is None:
        if pr.scope_company:
            return pr.scope_company
        if pr.is_owner:
            raise HTTPException(400, "Pick the company this is for at the bottom of the sidebar, then try again.")
        raise HTTPException(400, "Your account has no company. Ask an administrator to add you to one.")
    return pr.person.company_id


def _slug(name: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "build") + "-" + secrets.token_hex(3)


def _summary(b: Build, names: dict | None = None) -> dict:
    return {"id": b.id, "name": b.name, "kind": b.kind, "slug": b.slug, "description": b.description, "status": b.status,
            "visibility": b.visibility, "owner_id": b.owner_id, "owner": (names or {}).get(b.owner_id, ""),
            "company_id": b.company_id, "version": b.version, "runs": b.run_count, "forked_from_id": b.forked_from_id,
            "deviation_note": b.deviation_note, "updated_at": b.updated_at.isoformat() if b.updated_at else None,
            "last_run_at": b.last_run_at.isoformat() if b.last_run_at else None,
            "blocks": len((b.graph or {}).get("nodes", []))}


def _snapshot(db: DB, b: Build, by: int, note: str = "") -> None:
    db.add(BuildVersion(build_id=b.id, version=b.version, graph=b.graph or {}, app_html=b.app_html or "", note=note[:300],
                        created_by=by))


# ------------------------------------------------------------------ catalog
@api.get("/studio/catalog")
def catalog(pr: Principal = Depends(current)):
    models = [{"model": m.model, "provider": m.provider, "tier": m.tier, "input_per_m": m.input_per_m,
               "output_per_m": m.output_per_m} for m in G.usable_models()]
    from .engine.shelf import SHELF
    templates = {**TEMPLATES, **{k: f"{g}: {n}" for k, g, n, _, _ in SHELF if k not in TEMPLATES}}
    return {"systems": SYSTEMS, "blocks": BLOCKS, "templates": templates, "models": models,
            "default_model": llm.default_model(), "architect_model": llm.architect_model()}


# ------------------------------------------------------------------ builds
@api.get("/builds")
def list_builds(scope: str = "all", kind: str = "", q: str = "", status: str = "", pr: Principal = Depends(current),
                db: DB = Depends(get_db)):
    rows = [b for b in echo.visible(db, pr)] if status != "archived" else [
        b for b in db.scalars(select(Build).where(Build.status == "archived")) if can_view(pr, b)]
    if scope == "mine":
        rows = [b for b in rows if b.owner_id == pr.id]
    elif scope == "team":
        rows = [b for b in rows if b.department_id == pr.person.department_id and b.company_id == pr.person.company_id]
    if kind:
        rows = [b for b in rows if b.kind == kind]
    if q:
        ql = q.lower()
        rows = [b for b in rows if ql in b.name.lower() or ql in b.description.lower()]
    if status and status != "archived":
        rows = [b for b in rows if b.status == status]
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.id.in_({b.owner_id for b in rows if b.owner_id})))}
    return [_summary(b, names) for b in sorted(rows, key=lambda b: b.updated_at or b.created_at, reverse=True)[:500]]


class BuildIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field("agent", pattern="^(agent|workflow|app)$")
    description: str = Field("", max_length=4000)
    template: str = Field("blank", max_length=40)
    model: str = Field("", max_length=120)
    instructions: str = Field("", max_length=20000)
    tools: list[str] = []
    visibility: str = Field("team", pattern="^(private|team|company|public)$")
    deviation_note: str = Field("", max_length=2000)
    confirm_duplicate: bool = False
    app_prompt: str = Field("", max_length=8000)


def _check_dup(db: DB, pr: Principal, text: str, body: BuildIn, exclude: int | None = None):
    dups = echo.similar(db, pr, text, exclude)
    if dups and not (body.confirm_duplicate and body.deviation_note.strip()):
        audit(db, pr, "echo.warned", "build", "", {"idea": text[:200], "matches": [d["id"] for d in dups]})
        db.commit()
        raise HTTPException(409, {"message": echo.hint_text(dups), "duplicates": dups,
                                  "needs": "Reuse or fork one of these, or say how yours differs (deviation note) and confirm."})


async def create_build(db: DB, pr: Principal, body: BuildIn) -> Build:
    cid = _company_id(pr)
    _check_dup(db, pr, f"{body.name} {body.description} {body.instructions}", body)
    model = G.pick_model(body.model or None)
    from .engine import shelf as _shelf
    if body.template != "blank" and (body.template in TEMPLATES or _shelf.get(body.template)):
        graph = template(body.template, model)
        if body.instructions:
            for n in graph["nodes"]:
                if n["type"] == "llm":
                    n["config"]["system"] = body.instructions
                    break
    else:
        tools = [t for t in body.tools if t in BLOCKS and BLOCKS[t].get("attach")]
        graph = simple_agent_graph(model, body.instructions or "You are a helpful assistant.", tools)
    b = Build(company_id=cid, department_id=pr.person.department_id, owner_id=pr.id, kind=body.kind, name=body.name.strip(),
              slug=_slug(body.name), description=body.description.strip(), visibility=body.visibility, graph=graph,
              deviation_note=body.deviation_note.strip())
    db.add(b)
    db.flush()
    if body.kind == "app":
        agent = Build(company_id=cid, department_id=pr.person.department_id, owner_id=pr.id, kind="agent",
                      name=f"{body.name.strip()[:100]} (app brain)", slug=_slug(body.name + " brain"),
                      description=f"The agent behind the {body.name} app.", visibility=body.visibility, graph=graph,
                      deviation_note="Backs an app")
        db.add(agent)
        db.flush()
        b.app_agent_id, b.graph = agent.id, {}
        html, r = await architect.generate_app(pr.person, b.name, body.app_prompt or body.description, llm.architect_model())
        b.app_html = html
    _snapshot(db, b, pr.id, "created")
    audit(db, pr, "build.create", "build", b.id, {"kind": b.kind, "name": b.name, "deviation": bool(body.deviation_note)},
          ip="", company_id=cid)
    db.commit()
    return b


@api.post("/builds")
async def post_build(body: BuildIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "analyst":
        raise HTTPException(403, "Analysts are read-only")
    try:
        b = await create_build(db, pr, body)
    except G.Blocked as e:
        raise HTTPException(e.status, e.message)
    return _summary(b)


@api.get("/builds/{bid}")
def get_build(bid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid)
    owner = db.get(Person, b.owner_id) if b.owner_id else None
    d = _summary(b, {b.owner_id: owner.name if owner else ""})
    d.update({"graph": b.graph or {"nodes": [], "edges": []}, "app_html": b.app_html, "app_agent_id": b.app_agent_id,
              "can_edit": can_edit(pr, b), "errors": validate(b.graph) if (b.graph or {}).get("nodes") else [],
              "comments": db.scalar(select(func.count(BuildComment.id)).where(BuildComment.build_id == b.id)),
              "app_url": f"/apps/{b.slug}" if b.kind == "app" else None})
    if b.forked_from_id:
        f = db.get(Build, b.forked_from_id)
        d["forked_from"] = {"id": f.id, "name": f.name} if f and can_view(pr, f) else None
    return d


class BuildPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    description: str | None = Field(None, max_length=4000)
    graph: dict | None = None
    visibility: str | None = Field(None, pattern="^(private|team|company|public)$")
    status: str | None = Field(None, pattern="^(draft|published|archived)$")
    app_html: str | None = Field(None, max_length=2_000_000)
    app_agent_id: int | None = None
    deviation_note: str | None = Field(None, max_length=2000)
    note: str = Field("", max_length=300)
    base_version: int | None = None  # the version the editor loaded; a newer one means someone else saved first


@api.put("/builds/{bid}")
def put_build(bid: int, body: BuildPatch, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    changed = False
    if body.base_version is not None and (body.graph is not None or body.app_html is not None) and body.base_version < b.version:
        last = db.scalar(select(BuildVersion).where(BuildVersion.build_id == b.id).order_by(BuildVersion.version.desc()))
        who = db.get(Person, last.created_by) if last and last.created_by else None
        raise HTTPException(409, {"message": f"{who.name if who else 'Someone'} saved version {b.version} while you were editing.",
                                  "conflict": True, "version": b.version, "by": who.name if who else "",
                                  "at": last.created_at.isoformat() if last else ""})
    if body.graph is not None:
        if len(json.dumps(body.graph)) > 1_000_000:
            raise HTTPException(413, "Canvas too large")
        for n in body.graph.get("nodes") or []:
            if n.get("type") == "sub_agent":
                for sid in (n.get("config") or {}).get("build_ids") or []:
                    sb = db.get(Build, int(sid))
                    if sb is None or not can_view(pr, sb) or sb.id == b.id:
                        raise HTTPException(400, f"Sub-agent {sid} is not one you can use")
            if n.get("type") == "knowledge":
                for k in (n.get("config") or {}).get("kb_ids") or []:
                    kb = db.get(KnowledgeBase, int(k))
                    if kb is None or kb.company_id != b.company_id:
                        raise HTTPException(400, f"Knowledge base {k} is not in this company")
        b.graph, changed = body.graph, True
    if body.app_html is not None:
        b.app_html, changed = body.app_html, True
    if body.app_agent_id is not None:
        a = db.get(Build, body.app_agent_id)
        if a is None or not can_view(pr, a) or a.kind == "app":
            raise HTTPException(400, "Link an agent or workflow you can use")
        b.app_agent_id = a.id
    for k in ("name", "description", "visibility", "deviation_note"):
        v = getattr(body, k)
        if v is not None:
            setattr(b, k, v.strip() if isinstance(v, str) else v)
    if body.visibility == "public" and pr.role not in ADMINS:
        raise HTTPException(403, "Only admins can make a build public")
    if body.status is not None:
        if body.status == "published" and b.kind != "app":
            errs = validate(b.graph or {})
            if errs:
                raise HTTPException(422, "Fix before publishing: " + "; ".join(errs))
            from .lab_api import publish_checks
            publish_checks(db, b)
        b.status = body.status
    if changed:
        b.version += 1
        _snapshot(db, b, pr.id, body.note)
        from .activity import log_event
        log_event(b.company_id, "build.saved", f"{pr.person.name} saved {b.name} v{b.version}", actor=pr.person.name, link="#studio", db=db)
    b.updated_at = utcnow()
    audit(db, pr, "build.update", "build", b.id, {"fields": [k for k, v in body.model_dump().items() if v not in (None, "")]},
          company_id=b.company_id)
    db.commit()
    return {"ok": True, "version": b.version, "errors": validate(b.graph) if (b.graph or {}).get("nodes") else []}


class ForkIn(BaseModel):
    name: str = Field("", max_length=120)
    deviation_note: str = Field("", max_length=2000)


@api.post("/builds/{bid}/fork")
def fork(bid: int, body: ForkIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    src = _build(db, pr, bid)
    cid = _company_id(pr)
    b = Build(company_id=cid, department_id=pr.person.department_id, owner_id=pr.id, kind=src.kind,
              name=(body.name or f"{src.name} (fork)")[:120], slug=_slug(src.name), description=src.description,
              graph=json.loads(json.dumps(src.graph or {})), app_html=src.app_html, app_agent_id=src.app_agent_id,
              forked_from_id=src.id, deviation_note=body.deviation_note, visibility="team")
    db.add(b)
    db.flush()
    _snapshot(db, b, pr.id, f"forked from {src.name} v{src.version}")
    audit(db, pr, "build.fork", "build", b.id, {"from": src.id}, company_id=cid)
    db.commit()
    return _summary(b)


@api.get("/builds/{bid}/versions")
def versions(bid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _build(db, pr, bid)
    names = {p.id: p.name for p in db.scalars(select(Person))}
    return [{"version": v.version, "note": v.note, "by": names.get(v.created_by, ""), "at": v.created_at.isoformat(),
             "blocks": len((v.graph or {}).get("nodes", []))}
            for v in db.scalars(select(BuildVersion).where(BuildVersion.build_id == bid).order_by(BuildVersion.version.desc()).limit(100))]


class RestoreIn(BaseModel):
    version: int


@api.post("/builds/{bid}/restore")
def restore(bid: int, body: RestoreIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    v = db.scalar(select(BuildVersion).where(BuildVersion.build_id == bid, BuildVersion.version == body.version))
    if v is None:
        raise HTTPException(404, "Version not found")
    b.graph, b.app_html = v.graph, v.app_html
    b.version += 1
    _snapshot(db, b, pr.id, f"restored v{body.version}")
    db.commit()
    return {"ok": True, "version": b.version}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


@api.get("/builds/{bid}/comments")
def comments(bid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _build(db, pr, bid)
    names = {p.id: p.name for p in db.scalars(select(Person))}
    return [{"id": c.id, "by": names.get(c.person_id, ""), "body": c.body, "at": c.created_at.isoformat()}
            for c in db.scalars(select(BuildComment).where(BuildComment.build_id == bid).order_by(BuildComment.id))]


@api.post("/builds/{bid}/comments")
def add_comment(bid: int, body: CommentIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _build(db, pr, bid)
    db.add(BuildComment(build_id=bid, person_id=pr.id, body=body.body.strip()))
    db.commit()
    return {"ok": True}


class ShareIn(BaseModel):
    channel: str = Field("both", pattern="^(slack|teams|both)$")
    note: str = Field("", max_length=1000)


@api.post("/builds/{bid}/share")
async def share(bid: int, body: ShareIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid)
    base = (S.get("public_url") or str(request.base_url)).rstrip("/")
    url = f"{base}/apps/{b.slug}" if b.kind == "app" else f"{base}/#studio?b={b.id}"
    text = f"{pr.person.name} shared the {b.kind} *{b.name}*: {b.description}" + (f"\n\n{body.note}" if body.note else "")
    sent = await notify.post_company(_company_id(pr), text, channels=body.channel, title=f"Shared: {b.name}", url=url)
    if not sent:
        raise HTTPException(400, "No Slack or Teams channel is set up for your company (Integrations page)")
    return {"sent": sent}


# ------------------------------------------------------------------ runs
class RunIn(BaseModel):
    input: str = Field(min_length=1, max_length=50000)


@api.post("/builds/{bid}/run")
async def run(bid: int, body: RunIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid)
    target = b.app_agent_id if b.kind == "app" else b.id
    if target is None:
        raise HTTPException(400, "This app has no agent linked")
    r = start_run(target, db.get(Person, pr.id), body.input, "test")
    return {"id": r.id, "status": r.status}


def _run_row(r: Run, names: dict | None = None, full: bool = False) -> dict:
    d = {"id": r.id, "build_id": r.build_id, "build": (names or {}).get(("b", r.build_id), ""), "by": (names or {}).get(r.person_id, ""),
         "trigger": r.trigger, "status": r.status, "input": r.input[:300 if not full else 20000],
         "output": r.output if full else r.output[:300], "error": r.error, "tokens": r.input_tokens + r.output_tokens,
         "cost": r.cost_usd, "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None}
    if full:
        st = r.state or {}
        d.update({"steps": r.steps, "checkpoints": st.get("checkpoints") or [], "waiting": st.get("waiting"),
                  "forked_from": r.forked_from, "graph": r.graph})
    return d


@api.get("/runs")
def runs(build_id: int | None = None, mine: bool = False, limit: int = 100, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    q = select(Run)
    if build_id:
        _build(db, pr, build_id)
        q = q.where(Run.build_id == build_id)
    if mine or pr.role == "member":
        q = q.where(Run.person_id == pr.id)
    if not pr.is_owner:
        q = q.where(Run.company_id == pr.person.company_id)
    rows = list(db.scalars(q.order_by(Run.id.desc()).limit(min(limit, 500))))
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.id.in_({r.person_id for r in rows if r.person_id})))}
    names.update({("b", b.id): b.name for b in db.scalars(select(Build).where(Build.id.in_({r.build_id for r in rows if r.build_id})))})
    return [_run_row(r, names) for r in rows]


@api.get("/runs/{rid}")
def get_run(rid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    r = db.get(Run, rid)
    if r is None or (not pr.is_owner and r.company_id != pr.person.company_id) or (pr.role == "member" and r.person_id != pr.id):
        raise HTTPException(404, "Run not found")
    return _run_row(r, full=True)


# ------------------------------------------------------------------ engine chat (Architect + Echo + any model)
class ChatIn(BaseModel):
    mode: str = Field("build", pattern="^(build|chat|agent|tutor)$")
    model: str = Field("", max_length=120)
    build_id: int | None = None


@api.get("/chats")
def chats(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return [{"id": c.id, "title": c.title, "mode": c.mode, "model": c.model, "build_id": c.build_id,
             "updated_at": c.updated_at.isoformat()}
            for c in db.scalars(select(Conversation).where(Conversation.person_id == pr.id).order_by(Conversation.updated_at.desc()).limit(100))]


@api.post("/chats")
def new_chat(body: ChatIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if body.build_id:
        _build(db, pr, body.build_id)
    c = Conversation(person_id=pr.id, company_id=pr.person.company_id, mode=body.mode, model=body.model,
                     build_id=body.build_id if body.mode == "agent" else None)
    db.add(c)
    db.commit()
    return {"id": c.id}


def _conv(db: DB, pr: Principal, cid: int) -> Conversation:
    c = db.get(Conversation, cid)
    if c is None or c.person_id != pr.id:
        raise HTTPException(404, "Chat not found")
    return c


@api.get("/chats/{cid}")
def get_chat(cid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    c = _conv(db, pr, cid)
    msgs = list(db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.id)))
    return {"id": c.id, "title": c.title, "mode": c.mode, "model": c.model, "build_id": c.build_id,
            "messages": [{"id": m.id, "role": m.role, "content": m.content, "model": m.model, "meta": m.meta,
                          "cost": m.cost_usd, "tokens": m.input_tokens + m.output_tokens, "at": m.created_at.isoformat()} for m in msgs]}


@api.delete("/chats/{cid}")
def del_chat(cid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    db.delete(_conv(db, pr, cid))
    db.commit()
    return {"ok": True}


class SayIn(BaseModel):
    content: str = Field(min_length=1, max_length=50000)
    model: str = Field("", max_length=120)
    mode: str | None = Field(None, pattern="^(build|chat|agent|tutor)$")
    files: list[int] = Field(default_factory=list, max_length=10)


CHAT_SYSTEM = ("You are Kestrel's AI engine, a helpful assistant for people at work. Be accurate and concise. If someone "
               "describes a job that an agent, workflow or app could do repeatedly, mention they can switch to Build mode.")


TUTOR_SYSTEM = ("You are Kestrel's Tutor, a patient coach helping someone at work learn to use AI well and safely. Teach by "
                "doing: give one concrete next step at a time, use examples from their job, and check understanding with a short "
                "question. Point to the Academy lesson that covers it. Be honest about what AI can't do. Never ask for or repeat "
                "personal data. Keep answers under 180 words.")


def academy_tutor_reply(db: DB, person: Person, question: str) -> str:
    """A tutor answer with no model key: match the question to lessons and point to the learner's next step."""
    from . import academy as A
    words = {w for w in re.findall(r"[a-z]{4,}", question.lower())}
    scored = sorted(((sum(1 for w in words if w in (x.title + x.body).lower()), x) for x in A.L), key=lambda t: -t[0])
    prog = A._progress(db, person.id)
    nxt = next((x for k in A.recommended_tracks(person.role) for x in A.T[k].lessons
                if not (x.id in prog and prog[x.id].status == "passed")), None)
    out = []
    if scored and scored[0][0] > 0:
        x = scored[0][1]
        para = next((p.strip() for p in x.body.strip().split("\n\n") if sum(1 for w in words if w in p.lower())), x.body.strip().split("\n\n")[0])
        out.append(f"**{x.title}** (Academy · {A.T[x.track].title}) covers this:\n\n{para}")
        if x.check_text:
            out.append(f"Try it now: {x.check_text}")
    else:
        out.append("Good question. I don't have a lesson that matches it closely; ask in #ai-ideas or your department channel "
                   "and @Tutor will pick it up there too.")
    if nxt:
        out.append(f"Your next lesson: **{nxt.title}** ({nxt.minutes} min) — open Academy to start it.")
    return "\n\n".join(out)


@api.post("/chats/{cid}/messages")
async def say(cid: int, body: SayIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    c = _conv(db, pr, cid)
    if body.mode:
        c.mode = body.mode
    model = G.pick_model(body.model or c.model or None, "architect_model" if c.mode == "build" else "default_chat_model")
    c.model = model
    from . import files as F
    from .models import FileAsset
    hist = []
    for m in db.scalars(select(Message).where(Message.conversation_id == c.id, Message.role.in_(("user", "assistant"))).order_by(Message.id)):
        note = ""
        for fm in ((m.meta or {}).get("files") or []):
            fa = db.get(FileAsset, fm.get("id"))
            note += "\n[attached earlier] " + (F.describe(fa, rows=5) if fa and F.can_see(pr.person, fa) else fm.get("name", "a file"))
        hist.append({"role": m.role, "content": m.content + note})
    hist = hist[-20:]
    attached = [F.get_visible(db, pr, i) for i in dict.fromkeys(body.files)]
    asked = (F.context(attached) + "\n\n---\n\n" + body.content) if attached else body.content
    db.add(Message(conversation_id=c.id, role="user", content=body.content,
                   meta={"files": [{"id": f.id, "name": f.name, "kind": f.kind} for f in attached]} if attached else None))
    if c.title == "New chat":
        c.title = body.content.strip().split("\n")[0][:80]
    db.commit()
    person = db.get(Person, pr.id)
    meta, text, tin, tout, cost = {}, "", 0, 0, 0.0
    try:
        if c.mode == "agent" and c.build_id:
            b = _build(db, pr, c.build_id)
            ctx = "\n".join(f"{m['role']}: {m['content'][:1500]}" for m in hist[-8:])
            r = start_run(b.app_agent_id if b.kind == "app" else b.id, person,
                          (f"Conversation so far:\n{ctx}\n\nNew message: " if ctx else "") + asked, "chat")
            meta = {"run_id": r.id, "build": b.name}
            text = f"Running {b.name}…"
        elif c.mode == "build":
            text, spec, rep = await architect.propose(person, hist, asked, model)
            dups = echo.similar(db, pr, f"{body.content} {(spec or {}).get('name', '')} {(spec or {}).get('description', '')}")
            if dups:
                meta["duplicates"] = dups
                meta["echo"] = echo.hint_text(dups)
                audit(db, pr, "echo.warned", "chat", c.id, {"matches": [d["id"] for d in dups]})
            if spec:
                meta["spec"] = spec
            if rep:
                tin, tout, cost = rep.input_tokens, rep.output_tokens, rep.cost
        elif c.mode == "tutor":
            from . import academy
            if llm.is_simulated(model):
                text, meta = academy_tutor_reply(db, person, body.content), {"tutor": True}
            else:
                rep = await llm.chat(person, model, TUTOR_SYSTEM + "\n\n" + academy.tutor_context(person, db),
                                     hist + [{"role": "user", "content": asked}], task="chat", platform="academy")
                text, tin, tout, cost, meta = rep.text, rep.input_tokens, rep.output_tokens, rep.cost, {"tutor": True}
        else:
            rep = await llm.chat(person, model, CHAT_SYSTEM, hist + [{"role": "user", "content": asked}], task="chat")
            text, tin, tout, cost = rep.text, rep.input_tokens, rep.output_tokens, rep.cost
    except G.Blocked as e:
        text, meta = f"I can't use {model} right now: {e.message}", {"blocked": e.code}
    except Exception as e:  # noqa: BLE001
        text, meta = f"The model call failed: {type(e).__name__}: {str(e)[:300]}", {"error": True}
    m = Message(conversation_id=c.id, role="assistant", content=text, model=model, meta=meta, input_tokens=tin,
                output_tokens=tout, cost_usd=cost)
    db.add(m)
    c.updated_at = utcnow()
    db.commit()
    return {"id": m.id, "role": "assistant", "content": text, "model": model, "meta": meta, "cost": cost, "tokens": tin + tout}


class FromSpecIn(BaseModel):
    spec: dict
    deviation_note: str = Field("", max_length=2000)
    confirm_duplicate: bool = False
    visibility: str = Field("team", pattern="^(private|team|company|public)$")


@api.post("/builds/from_spec")
async def from_spec(body: FromSpecIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    s = body.spec
    try:
        b = await create_build(db, pr, BuildIn(
            name=str(s.get("name") or "New build")[:120], kind=s.get("kind") if s.get("kind") in ("agent", "workflow", "app") else "agent",
            description=str(s.get("description") or "")[:4000], template=s.get("template") or "blank",
            instructions=str(s.get("instructions") or "")[:20000], tools=[t for t in s.get("tools") or [] if isinstance(t, str)],
            visibility=body.visibility, deviation_note=body.deviation_note, confirm_duplicate=body.confirm_duplicate,
            app_prompt=str(s.get("app_prompt") or s.get("description") or "")[:8000]))
    except G.Blocked as e:
        raise HTTPException(e.status, e.message)
    return _summary(b)


class EchoIn(BaseModel):
    text: str = Field(min_length=2, max_length=8000)
    exclude_id: int | None = None


@api.post("/echo")
def echo_check(body: EchoIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = echo.similar(db, pr, body.text, body.exclude_id)
    ideas = echo.similar_ideas(db, pr.person.company_id, body.text)
    hint = echo.hint_text(d)
    if ideas:
        hint += ("\n" if hint else "") + "On the Sync board already: " + "; ".join(f"#{i['task_id']} {i['title']} ({i['status']})" for i in ideas)
    return {"duplicates": d, "ideas": ideas, "hint": hint}


class GenAppIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=8000)
    model: str = Field("", max_length=120)


@api.post("/builds/{bid}/generate_app")
async def gen_app(bid: int, body: GenAppIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    if b.kind != "app":
        raise HTTPException(400, "Only app builds have a page")
    tok = G.CURRENT_BUILD.set(b.id)
    try:
        html, rep = await architect.generate_app(db.get(Person, pr.id), b.name, body.prompt,
                                                 G.pick_model(body.model or None, "architect_model"), b.app_html)
    except G.Blocked as e:
        raise HTTPException(e.status, e.message)
    except ValueError as e:
        raise HTTPException(422, str(e))
    finally:
        G.CURRENT_BUILD.reset(tok)
    b.app_html = html
    b.version += 1
    _snapshot(db, b, pr.id, f"generated: {body.prompt[:200]}")
    db.commit()
    return {"ok": True, "version": b.version, "cost": rep.cost if rep else 0.0}


# ------------------------------------------------------------------ schedules
class ScheduleIn(BaseModel):
    every_minutes: int = Field(1440, ge=15, le=43200)
    input: str = Field(min_length=1, max_length=20000)
    notify: str = Field("", pattern="^(|slack|teams|both)$")
    enabled: bool = True


@api.get("/builds/{bid}/schedules")
def schedules(bid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _build(db, pr, bid)
    return [{"id": s.id, "every_minutes": s.every_minutes, "input": s.input, "notify": s.notify, "enabled": s.enabled,
             "next_run_at": s.next_run_at.isoformat(), "last_run_id": s.last_run_id}
            for s in db.scalars(select(Schedule).where(Schedule.build_id == bid))]


@api.post("/builds/{bid}/schedules")
def add_schedule(bid: int, body: ScheduleIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    if b.kind == "app":
        raise HTTPException(400, "Schedule the app's agent instead")
    s = Schedule(build_id=b.id, person_id=pr.id, every_minutes=body.every_minutes, input=body.input, notify=body.notify,
                 enabled=body.enabled, next_run_at=utcnow() + timedelta(minutes=body.every_minutes))
    db.add(s)
    db.commit()
    return {"id": s.id}


@api.delete("/schedules/{sid}")
def del_schedule(sid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    s = db.get(Schedule, sid)
    if s is None:
        raise HTTPException(404, "Schedule not found")
    _build(db, pr, s.build_id, edit=True)
    db.delete(s)
    db.commit()
    return {"ok": True}


async def run_due_schedules() -> int:
    from .db import SessionLocal
    n = 0
    with SessionLocal() as db:
        due = list(db.scalars(select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at <= utcnow()).limit(20)))
        for s in due:
            s.next_run_at = utcnow() + timedelta(minutes=s.every_minutes)
        db.commit()
        jobs = [(s.id, s.build_id, s.person_id, s.input, s.notify) for s in due]
    for sid, bid, pid, text, note in jobs:
        from .engine.runner import run_build
        with SessionLocal() as db:
            p = db.get(Person, pid) if pid else None
            if p is None or not p.active:
                continue
            db.expunge(p)
        r = await run_build(bid, p, text, "schedule")
        n += 1
        with SessionLocal() as db:
            s = db.get(Schedule, sid)
            if s:
                s.last_run_id = r.id
                db.commit()
            b = db.get(Build, bid)
        if note and b:
            await notify.post_company(b.company_id, r.output[:3500] if r.status == "ok" else f"Failed: {r.error[:500]}",
                                      channels=note, title=f"Scheduled: {b.name}")
    return n


# ------------------------------------------------------------------ knowledge bases
class KBIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str = Field("", max_length=2000)
    visibility: str = Field("team", pattern="^(private|team|company)$")


def _kb(db: DB, pr: Principal, kid: int, edit=False) -> KnowledgeBase:
    k = db.get(KnowledgeBase, kid)
    if k is None or (not pr.is_owner and k.company_id != pr.person.company_id):
        raise HTTPException(404, "Knowledge base not found")
    if k.visibility == "private" and k.owner_id != pr.id and pr.role not in ADMINS:
        raise HTTPException(404, "Knowledge base not found")
    if k.visibility == "team" and pr.role in ("member", "dept_head") and k.department_id != pr.person.department_id and k.owner_id != pr.id:
        raise HTTPException(404, "Knowledge base not found")
    if edit and not (k.owner_id == pr.id or pr.role in ADMINS or (pr.role == "dept_head" and k.department_id == pr.person.department_id)):
        raise HTTPException(403, "You cannot change this knowledge base")
    return k


@api.get("/kb")
def kbs(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    q = select(KnowledgeBase)
    if not pr.is_owner:
        q = q.where(KnowledgeBase.company_id == pr.person.company_id)
    out = []
    for k in db.scalars(q.order_by(KnowledgeBase.name)):
        try:
            _kb(db, pr, k.id)
        except HTTPException:
            continue
        docs = db.scalar(select(func.count(KBDoc.id)).where(KBDoc.kb_id == k.id))
        chunks = db.scalar(select(func.count(KBChunk.id)).where(KBChunk.kb_id == k.id))
        out.append({"id": k.id, "name": k.name, "description": k.description, "visibility": k.visibility, "docs": docs, "chunks": chunks})
    return out


@api.post("/kb")
def add_kb(body: KBIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "analyst":
        raise HTTPException(403, "Analysts are read-only")
    k = KnowledgeBase(company_id=_company_id(pr), owner_id=pr.id, department_id=pr.person.department_id, name=body.name,
                      description=body.description, visibility=body.visibility)
    db.add(k)
    db.commit()
    return {"id": k.id}


@api.delete("/kb/{kid}")
def del_kb(kid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    db.delete(_kb(db, pr, kid, edit=True))
    db.commit()
    return {"ok": True}


@api.get("/kb/{kid}/docs")
def kb_docs(kid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _kb(db, pr, kid)
    return [{"id": d.id, "filename": d.filename, "chars": d.chars, "chunks": d.chunks, "at": d.created_at.isoformat()}
            for d in db.scalars(select(KBDoc).where(KBDoc.kb_id == kid).order_by(KBDoc.id.desc()))]


@api.post("/kb/{kid}/docs")
async def kb_upload(kid: int, files: list[UploadFile] = File(...), pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _kb(db, pr, kid, edit=True)
    done, errors = [], []
    for f in files[:20]:
        data = await f.read()
        try:
            d = knowledge.add_document(db, kid, f.filename or "document.txt", data, pr.id)
            done.append({"filename": d.filename, "chunks": d.chunks})
        except ValueError as e:
            errors.append(f"{f.filename}: {e}")
    db.commit()
    return {"added": done, "errors": errors}


@api.delete("/kb/{kid}/docs/{did}")
def kb_del_doc(kid: int, did: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _kb(db, pr, kid, edit=True)
    d = db.get(KBDoc, did)
    if d is None or d.kb_id != kid:
        raise HTTPException(404, "Document not found")
    db.delete(d)
    db.commit()
    return {"ok": True}


class KBSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


@api.post("/kb/{kid}/search")
def kb_search(kid: int, body: KBSearchIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _kb(db, pr, kid)
    return knowledge.search(db, [kid], body.query, 8)


# ------------------------------------------------------------------ vault
class VaultIn(BaseModel):
    name: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    value: str = Field(min_length=1, max_length=8000)
    note: str = Field("", max_length=300)


@api.get("/vault")
def vault(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "member":
        raise HTTPException(403, "Ask an admin or your department head")
    return [{"id": v.id, "name": v.name, "note": v.note, "created_at": v.created_at.isoformat()}
            for v in db.scalars(select(VaultSecret).where(VaultSecret.company_id == _company_id(pr)).order_by(VaultSecret.name))]


@api.post("/vault")
def add_vault(body: VaultIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role not in ("owner", "company_admin", "dept_head"):
        raise HTTPException(403, "Only admins and department heads can store credentials")
    cid = _company_id(pr)
    v = db.scalar(select(VaultSecret).where(VaultSecret.company_id == cid, VaultSecret.name == body.name))
    if v is None:
        db.add(VaultSecret(company_id=cid, name=body.name, value=S.seal(body.value), note=body.note, created_by=pr.id))
    else:
        v.value, v.note = S.seal(body.value), body.note
    audit(db, pr, "vault.set", "vault", body.name, ip=client_ip(request), company_id=cid)
    db.commit()
    return {"ok": True}


@api.delete("/vault/{vid}")
def del_vault(vid: int, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    v = db.get(VaultSecret, vid)
    if v is None or v.company_id != pr.person.company_id or pr.role not in ("owner", "company_admin", "dept_head"):
        raise HTTPException(404, "Not found")
    audit(db, pr, "vault.delete", "vault", v.name, ip=client_ip(request), company_id=v.company_id)
    db.delete(v)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ integrations (company)
@api.get("/integrations")
def integrations(request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _company_id(pr)
    ci = db.scalar(select(CompanyIntegration).where(CompanyIntegration.company_id == cid))
    base = (S.get("public_url") or str(request.base_url)).rstrip("/")
    links = db.execute(select(ChannelLink, Build.name).join(Build, Build.id == ChannelLink.build_id)
                       .where(ChannelLink.company_id == cid)).all()
    return {"platform": {"slack": bool(S.get("slack_bot_token") and S.get("slack_signing_secret")),
                         "teams": bool(S.get("teams_app_id") and S.get("teams_app_password"))},
            "urls": {"slack_events": f"{base}/integrations/slack/events", "slack_commands": f"{base}/integrations/slack/commands",
                     "teams_messages": f"{base}/integrations/teams/messages"},
            "company": {"slack_team_id": ci.slack_team_id if ci else "", "teams_tenant_id": ci.teams_tenant_id if ci else "",
                        "slack_webhook_set": bool(ci and ci.slack_webhook), "teams_webhook_set": bool(ci and ci.teams_webhook),
                        "default_build_id": ci.default_build_id if ci else None,
                        "notify_findings": ci.notify_findings if ci else True, "notify_runs": ci.notify_runs if ci else False},
            "channels": [{"id": link.id, "kind": link.kind, "channel_id": link.channel_id, "build": name} for link, name in links]}


class IntegrationIn(BaseModel):
    slack_team_id: str = Field("", max_length=40)
    teams_tenant_id: str = Field("", max_length=64)
    slack_webhook: str | None = Field(None, max_length=500)
    teams_webhook: str | None = Field(None, max_length=1500)
    default_build_id: int | None = None
    notify_findings: bool = True
    notify_runs: bool = False


@api.put("/integrations")
def put_integrations(body: IntegrationIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role not in ADMINS:
        raise HTTPException(403, "Only admins can change integrations")
    cid = _company_id(pr)
    for kind, val, col in (("slack", body.slack_team_id, CompanyIntegration.slack_team_id),
                           ("teams", body.teams_tenant_id, CompanyIntegration.teams_tenant_id)):
        if val and db.scalar(select(CompanyIntegration).where(col == val, CompanyIntegration.company_id != cid)):
            raise HTTPException(409, f"That {kind} id is already linked to another company")
    if body.slack_webhook and not body.slack_webhook.startswith("https://hooks.slack.com/"):
        raise HTTPException(422, "Slack webhooks start with https://hooks.slack.com/")
    if body.teams_webhook and not re.match(r"^https://[\w.-]+\.(logic\.azure\.com|office\.com|webhook\.office\.com|environment\.api\.powerplatform\.com)(:\d+)?/", body.teams_webhook):
        raise HTTPException(422, "Use a Teams Workflows (Power Automate) or Office 365 webhook URL")
    if body.default_build_id:
        b = db.get(Build, body.default_build_id)
        if b is None or b.company_id != cid:
            raise HTTPException(400, "Default agent must belong to your company")
    ci = db.scalar(select(CompanyIntegration).where(CompanyIntegration.company_id == cid))
    if ci is None:
        ci = CompanyIntegration(company_id=cid)
        db.add(ci)
    ci.slack_team_id, ci.teams_tenant_id = body.slack_team_id.strip(), body.teams_tenant_id.strip()
    if body.slack_webhook is not None:
        ci.slack_webhook = S.seal(body.slack_webhook.strip())
    if body.teams_webhook is not None:
        ci.teams_webhook = S.seal(body.teams_webhook.strip())
    ci.default_build_id, ci.notify_findings, ci.notify_runs = body.default_build_id, body.notify_findings, body.notify_runs
    audit(db, pr, "integrations.update", "company", cid, {"slack_team": bool(ci.slack_team_id), "teams_tenant": bool(ci.teams_tenant_id)},
          ip=client_ip(request), company_id=cid)
    db.commit()
    return {"ok": True}


class TestPostIn(BaseModel):
    channel: str = Field("both", pattern="^(slack|teams|both)$")


@api.post("/integrations/test")
async def test_post(body: TestPostIn, pr: Principal = Depends(current)):
    if pr.role not in ADMINS:
        raise HTTPException(403, "Only admins")
    return await notify.post_company(_company_id(pr), f"Test message from Kestrel, sent by {pr.person.name}.", body.channel)


@api.delete("/channel_links/{lid}")
def del_link(lid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    link = db.get(ChannelLink, lid)
    if link is None or link.company_id != pr.person.company_id or pr.role not in ADMINS:
        raise HTTPException(404, "Not found")
    db.delete(link)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ the swarm
@api.get("/swarm")
def swarm(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    from .models import AgentRun, AuditLog, Finding
    cf = pr.company_filter()

    def count(q):
        return db.scalar(q) or 0

    fq = select(func.count(Finding.id))
    eq = select(func.count(AuditLog.id)).where(AuditLog.action == "echo.warned")
    if cf:
        fq, eq = fq.where(Finding.company_id == cf), eq.where(AuditLog.company_id == cf)
    last_scout = db.scalar(select(AgentRun).where(AgentRun.agent == "scout").order_by(AgentRun.id.desc()))
    specs = count(select(func.count(Message.id)).join(Conversation, Conversation.id == Message.conversation_id)
                  .where(Message.role == "assistant", Message.meta.isnot(None), Message.content != "",
                         *([Conversation.company_id == cf] if cf else [])))
    return [
        {"key": "architect", "name": "Architect", "role": "Talks through what to build and drafts the spec; writes generated apps.",
         "where": "AI engine (Build mode), app builder", "stat": f"{specs} replies in Build mode"},
        {"key": "echo", "name": "Echo", "role": "Notices when an idea has already been built and suggests reuse, fork, or a stated deviation.",
         "where": "AI engine, new builds", "stat": f"{count(eq)} duplicate hints"},
        {"key": "scout", "name": "Scout", "role": "Hawk-eye sweep: maturity, newcomers, kick-start plans, budget burn.",
         "where": "Governance", "stat": f"{count(fq)} findings; last run {last_scout.finished_at.strftime('%b %d, %H:%M UTC') if last_scout and last_scout.finished_at else 'never'}"},
        {"key": "bystander", "name": "Bystander", "role": "Stands beside every page; nudges and answers questions from your data.",
         "where": "Every page", "stat": "always on"},
        {"key": "finops", "name": "FinOps", "role": "Routes simple work to economy models when allowed, measures savings, flags spend spikes and idle keys.",
         "where": "Gateway, Studio, Governance", "stat": f"{count(select(func.count(Finding.id)).where(Finding.agent == 'finops', *([Finding.company_id == cf] if cf else [])))} findings"},
        {"key": "compliance", "name": "Compliance", "role": "Scans every prompt for personal data and secrets; logs, redacts or blocks per policy.",
         "where": "Gateway, Studio", "stat": f"{count(select(func.count(Finding.id)).where(Finding.agent == 'compliance', *([Finding.company_id == cf] if cf else [])))} findings"},
        {"key": "lookout", "name": "Lookout", "role": "Finds AI tools used outside the sanctioned ones, from DNS and proxy logs.",
         "where": "Shadow AI", "stat": f"{count(select(func.count(Finding.id)).where(Finding.agent == 'lookout', *([Finding.company_id == cf] if cf else [])))} findings"},
    ]


# ------------------------------------------------------------------ hosted apps (sandboxed origin)
_APP_KEY = hashlib.sha256(("kestrel-apps:" + boot.secret_key).encode()).digest()


def _app_token(build_id: int, person_id: int, exp: int) -> str:
    msg = f"{build_id}.{person_id}.{exp}"
    sig = hmac.new(_APP_KEY, msg.encode(), hashlib.sha256).hexdigest()[:40]
    return f"{msg}.{sig}"


def _check_app_token(tok: str) -> tuple[int, int] | None:
    try:
        bid, pid, exp, sig = tok.split(".")
        if int(exp) < time.time() or not hmac.compare_digest(_app_token(int(bid), int(pid), int(exp)).split(".")[-1], sig):
            return None
        return int(bid), int(pid)
    except (ValueError, AttributeError):
        return None


RUNTIME = """<script>(function(){var T=%s,U=%s;window.kestrel={ask:async function(text){var r=await fetch(U,{method:'POST',
headers:{'content-type':'application/json'},body:JSON.stringify({token:T,text:String(text||'')})});var j=await r.json().catch(function(){return{}});
if(!r.ok)throw new Error(j.detail||('HTTP '+r.status));return j.answer;}};})();</script>"""


@apps.get("/apps/{slug}", include_in_schema=False)
def serve_app(slug: str, request: Request, pr: Principal | None = Depends(optional), db: DB = Depends(get_db)):
    b = db.scalar(select(Build).where(Build.slug == slug, Build.kind == "app"))
    public = b is not None and b.visibility == "public" and S.get("public_apps")
    if b is None or b.status == "archived" or (pr is None and not public) or (pr is not None and not can_view(pr, b) and not public):
        return HTMLResponse("<!doctype html><title>Not found</title><p style='font-family:sans-serif'>This app does not exist, "
                            "or you need to <a href='/'>sign in</a> to open it.</p>", status_code=404)
    person_id = pr.id if pr else (b.owner_id or 0)
    base = (S.get("public_url") or str(request.base_url)).rstrip("/")
    rt = RUNTIME % (json.dumps(_app_token(b.id, person_id, int(time.time()) + 4 * 3600)), json.dumps(f"{base}/apps/{slug}/ask"))
    html = b.app_html or "<!doctype html><p>This app has no page yet.</p>"
    html = re.sub(r"(?i)(<head[^>]*>)", r"\1" + rt.replace("\\", "\\\\"), html, count=1) if re.search(r"(?i)<head[^>]*>", html) else rt + html
    csp = ("sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads; default-src 'none'; "
           "script-src 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
           "font-src https://fonts.gstatic.com https://cdn.jsdelivr.net data:; img-src data: blob: https:; "
           f"connect-src {base}; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
    return HTMLResponse(html, headers={"Content-Security-Policy": csp, "X-Frame-Options": "SAMEORIGIN",
                                       "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


class AppAskIn(BaseModel):
    token: str = Field(max_length=200)
    text: str = Field(min_length=1, max_length=20000)


CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "content-type", "Access-Control-Max-Age": "600"}


@apps.options("/apps/{slug}/ask", include_in_schema=False)
def app_ask_preflight(slug: str):
    return Response(status_code=204, headers=CORS)


@apps.post("/apps/{slug}/ask", include_in_schema=False)
async def app_ask(slug: str, body: AppAskIn, db: DB = Depends(get_db)):
    from .engine.runner import run_build
    ok = _check_app_token(body.token)
    b = db.scalar(select(Build).where(Build.slug == slug, Build.kind == "app"))
    if not ok or b is None or ok[0] != b.id:
        return JSONResponse({"detail": "This page has expired. Reload it."}, status_code=401, headers=CORS)
    if not b.app_agent_id:
        return JSONResponse({"detail": "This app has no agent linked yet"}, status_code=400, headers=CORS)
    p = db.get(Person, ok[1])
    if p is None or not p.active:
        return JSONResponse({"detail": "Account not active"}, status_code=403, headers=CORS)
    db.expunge(p)
    r = await run_build(b.app_agent_id, p, body.text, "app")
    if r.status != "ok":
        return JSONResponse({"detail": r.error[:400] or "The agent failed"}, status_code=502, headers=CORS)
    return JSONResponse({"answer": r.output}, headers=CORS)
