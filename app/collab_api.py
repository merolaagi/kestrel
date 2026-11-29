"""Working together: channels (bridged to Slack and Teams), the crew, the Sync board, presence and the activity feed."""
from __future__ import annotations

import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from .activity import log_event
from .auth import Principal, audit, current
from .crew import data as D
from .crew import engine as CE
from .crew.registry import CREW
from .db import get_db
from .models import Activity, Build, Channel, Company, Department, Person, Post, Presence, Task, utcnow

api = APIRouter(prefix="/api")
ADMINS = ("owner", "company_admin")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,78}$")


def cid_for(db: DB, pr: Principal, company_id: int | None = None) -> int:
    if pr.is_owner:
        cid = company_id or db.scalar(select(Company.id).where(Company.status == "active").order_by(Company.id))
        if cid is None:
            raise HTTPException(404, "No company yet")
        return cid
    if company_id and company_id != pr.person.company_id:
        raise HTTPException(403, "Not your company")
    if pr.person.company_id is None:
        raise HTTPException(404, "You are not in a company")
    return pr.person.company_id


def _channel(db: DB, pr: Principal, ch_id: int) -> Channel:
    ch = db.get(Channel, ch_id)
    if ch is None or not pr.can_see_company(ch.company_id):
        raise HTTPException(404, "Channel not found")
    return ch


def _can_manage(pr: Principal, ch: Channel) -> bool:
    return pr.role in ADMINS or ch.created_by == pr.id or (pr.role == "dept_head" and ch.department_id == pr.person.department_id)


def post_out(db: DB, p: Post, replies: int = 0) -> dict:
    c = CREW.get(p.crew_key)
    return {"id": p.id, "thread_id": p.thread_id, "author_type": p.author_type, "author": CE.author_label(db, p),
            "crew_key": p.crew_key, "crew_role": c.role if c else "", "build_id": p.build_id, "person_id": p.person_id,
            "text": p.text, "mentions": p.mentions, "source": p.source, "depth": p.depth, "replies": replies,
            "brief": bool((p.meta or {}).get("brief")), "routing": (p.meta or {}).get("routing"), "at": p.created_at.isoformat()}


# ------------------------------------------------------------------ channels
@api.get("/channels")
def list_channels(company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = cid_for(db, pr, company_id)
    CE.ensure_channels(db, cid)
    rows = list(db.scalars(select(Channel).where(Channel.company_id == cid, Channel.archived.is_(False)).order_by(Channel.kind, Channel.name)))
    stats = dict(db.execute(select(Post.channel_id, func.max(Post.id)).where(Post.channel_id.in_([c.id for c in rows])).group_by(Post.channel_id)).all())
    counts = dict(db.execute(select(Post.channel_id, func.count(Post.id)).where(Post.channel_id.in_([c.id for c in rows])).group_by(Post.channel_id)).all())
    depts = {d.id: d.name for d in db.scalars(select(Department).where(Department.company_id == cid))}
    return {"company_id": cid, "channels": [
        {"id": c.id, "name": c.name, "kind": c.kind, "topic": c.topic, "department": depts.get(c.department_id, ""),
         "department_id": c.department_id, "crew": c.crew or [], "auto_route": c.auto_route, "posts": counts.get(c.id, 0),
         "last_post_id": stats.get(c.id, 0), "slack": bool(c.slack_channel_id), "teams": bool((c.teams_ref or {}).get("conversation_id")),
         "slack_channel_id": c.slack_channel_id, "teams_conversation_id": (c.teams_ref or {}).get("conversation_id", ""),
         "can_manage": _can_manage(pr, c)} for c in rows]}


class ChannelIn(BaseModel):
    name: str = Field(min_length=2, max_length=79)
    topic: str = Field("", max_length=300)
    kind: str = Field("project", pattern="^(project|department|crew|command)$")
    department_id: int | None = None
    crew: list[str] = ["conductor", "tutor", "intake"]
    company_id: int | None = None


@api.post("/channels")
def create_channel(body: ChannelIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = cid_for(db, pr, body.company_id)
    name = body.name.strip().lstrip("#").lower().replace(" ", "-")
    if not NAME.match(name):
        raise HTTPException(400, "Use lowercase letters, digits and dashes")
    if db.scalar(select(Channel).where(Channel.company_id == cid, Channel.name == name)):
        raise HTTPException(409, f"#{name} already exists")
    if body.kind == "command" and pr.role not in ADMINS:
        raise HTTPException(403, "Only admins can create a command channel")
    if body.department_id:
        d = db.get(Department, body.department_id)
        if d is None or d.company_id != cid:
            raise HTTPException(400, "Department not in this company")
    ch = Channel(company_id=cid, name=name, topic=body.topic, kind=body.kind, department_id=body.department_id,
                 crew=[k for k in body.crew if k in CREW], created_by=pr.id)
    db.add(ch)
    db.flush()
    audit(db, pr, "channel.create", "channel", ch.id, {"name": name}, company_id=cid)
    log_event(cid, "channel.created", f"{pr.person.name} opened #{name}", actor=pr.person.name, link="#channels", db=db)
    db.commit()
    return {"id": ch.id, "name": name}


class ChannelPatch(BaseModel):
    topic: str | None = Field(None, max_length=300)
    crew: list[str] | None = None
    auto_route: bool | None = None
    slack_channel_id: str | None = Field(None, max_length=40)
    teams_service_url: str | None = Field(None, max_length=300)
    teams_conversation_id: str | None = Field(None, max_length=300)
    archived: bool | None = None


@api.patch("/channels/{ch_id}")
def patch_channel(ch_id: int, body: ChannelPatch, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    ch = _channel(db, pr, ch_id)
    if not _can_manage(pr, ch):
        raise HTTPException(403, "Only admins, the department head or the channel's creator can change it")
    if body.topic is not None:
        ch.topic = body.topic.strip()
    if body.crew is not None:
        ch.crew = [k for k in dict.fromkeys(body.crew) if k in CREW]
    if body.auto_route is not None:
        ch.auto_route = body.auto_route
    if body.slack_channel_id is not None:
        sid = body.slack_channel_id.strip()
        if sid and not re.match(r"^[CG][A-Z0-9]{6,}$", sid):
            raise HTTPException(400, "A Slack channel id looks like C0123ABCD (channel details → bottom of the About tab)")
        ch.slack_channel_id = sid
    if body.teams_conversation_id is not None:
        conv = body.teams_conversation_id.strip()
        su = (body.teams_service_url or (ch.teams_ref or {}).get("service_url") or "https://smba.trafficmanager.net/teams/").strip()
        if su and not su.startswith("https://"):
            raise HTTPException(400, "The Teams service URL must be https")
        ch.teams_ref = {"service_url": su, "conversation_id": conv} if conv else {}
    if body.archived is not None:
        if ch.kind == "command" and body.archived:
            raise HTTPException(400, "The command channel can't be archived")
        ch.archived = body.archived
    audit(db, pr, "channel.update", "channel", ch.id, {k: v for k, v in body.model_dump().items() if v is not None}, company_id=ch.company_id)
    db.commit()
    return {"ok": True}


@api.get("/channels/{ch_id}/posts")
def list_posts(ch_id: int, thread: int | None = None, after: int = 0, limit: int = Query(80, le=200),
               pr: Principal = Depends(current), db: DB = Depends(get_db)):
    ch = _channel(db, pr, ch_id)
    q = select(Post).where(Post.channel_id == ch.id, Post.id > after)
    q = q.where((Post.id == thread) | (Post.thread_id == thread)) if thread else q.where(Post.thread_id.is_(None))
    rows = list(db.scalars(q.order_by(Post.id.desc()).limit(limit)))[::-1]
    reps = dict(db.execute(select(Post.thread_id, func.count(Post.id)).where(Post.thread_id.in_([r.id for r in rows])).group_by(Post.thread_id)).all())
    latest = db.scalar(select(func.max(Post.id)).where(Post.channel_id == ch.id)) or 0
    return {"channel": {"id": ch.id, "name": ch.name}, "posts": [post_out(db, r, reps.get(r.id, 0)) for r in rows], "latest": latest}


class PostIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    thread_id: int | None = None


@api.post("/channels/{ch_id}/posts")
async def create_post(ch_id: int, body: PostIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    ch = _channel(db, pr, ch_id)
    if ch.archived:
        raise HTTPException(400, "This channel is archived")
    root = None
    if body.thread_id:
        r = db.get(Post, body.thread_id)
        if r is None or r.channel_id != ch.id:
            raise HTTPException(404, "Thread not found")
        root = r.thread_id or r.id
    p = CE.create_post(db, ch, body.text.strip(), "person", person_id=pr.id, thread_id=root)
    db.commit()
    pid = p.id
    out = post_out(db, p)
    CE.spawn(CE.after_post(pid))
    return out


# ------------------------------------------------------------------ crew roster and mentions
@api.get("/crew")
def crew_roster(company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = cid_for(db, pr, company_id)
    chans = [c.id for c in db.scalars(select(Channel).where(Channel.company_id == cid))]
    since = utcnow() - timedelta(days=7)
    posts = dict(db.execute(select(Post.crew_key, func.count(Post.id)).where(Post.channel_id.in_(chans), Post.author_type == "crew",
                                                                           Post.created_at >= since).group_by(Post.crew_key)).all())
    owned = dict(db.execute(select(Task.owner_crew, func.count(Task.id)).where(Task.company_id == cid, Task.status != "done")
                            .group_by(Task.owner_crew)).all())
    return {"crew": [{"key": c.key, "name": c.name, "group": c.group, "role": c.role, "mission": c.mission, "reads": c.reads,
                      "posts_7d": posts.get(c.key, 0), "open_tasks": owned.get(c.key, 0)} for c in CREW.values()]}


@api.get("/channels/{ch_id}/mentionable")
def mentionable(ch_id: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    ch = _channel(db, pr, ch_id)
    crew = [{"label": c.name, "insert": "@" + c.name, "hint": c.role, "kind": "crew"} for c in CREW.values()]
    agents = [{"label": b.name, "insert": f"@[{b.name}]", "hint": b.kind, "kind": "agent"}
              for b in db.scalars(select(Build).where(Build.company_id == ch.company_id, Build.kind != "app",
                                                      Build.status != "archived").order_by(Build.name).limit(100))]
    return {"items": crew + agents}


# ------------------------------------------------------------------ the Sync board (tasks)
def task_out(t: Task, names: dict, depts: dict) -> dict:
    return {"id": t.id, "title": t.title, "detail": t.detail, "kind": t.kind, "status": t.status,
            "owner": CREW[t.owner_crew].name if t.owner_crew in CREW else names.get(t.owner_person_id, ""),
            "owner_crew": t.owner_crew, "owner_person_id": t.owner_person_id, "department": depts.get(t.department_id, ""),
            "department_id": t.department_id, "channel_id": t.channel_id, "created_by_crew": CREW[t.created_by_crew].name if t.created_by_crew in CREW else "",
            "created_by": names.get(t.created_by, ""), "due": t.due, "updated_at": t.updated_at.isoformat(), "created_at": t.created_at.isoformat()}


def _maps(db: DB, cid: int):
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.company_id == cid))}
    depts = {d.id: d.name for d in db.scalars(select(Department).where(Department.company_id == cid))}
    return names, depts


@api.get("/tasks")
def list_tasks(company_id: int | None = None, status: str | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = cid_for(db, pr, company_id)
    q = select(Task).where(Task.company_id == cid)
    if status:
        q = q.where(Task.status == status)
    names, depts = _maps(db, cid)
    return {"tasks": [task_out(t, names, depts) for t in db.scalars(q.order_by(Task.updated_at.desc()).limit(300))]}


class TaskIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    detail: str = Field("", max_length=4000)
    kind: str = Field("task", pattern="^(task|idea|decision|blocker)$")
    owner_crew: str = ""
    owner_person_id: int | None = None
    department_id: int | None = None
    due: str = Field("", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    company_id: int | None = None


@api.post("/tasks")
def create_task(body: TaskIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    from .engine import echo
    cid = cid_for(db, pr, body.company_id)
    if body.owner_person_id:
        o = db.get(Person, body.owner_person_id)
        if o is None or o.company_id != cid:
            raise HTTPException(400, "Owner not in this company")
    similar = echo.similar_ideas(db, cid, f"{body.title} {body.detail}")
    t = Task(company_id=cid, title=body.title.strip(), detail=body.detail, kind=body.kind,
             owner_crew=body.owner_crew if body.owner_crew in CREW else "", owner_person_id=body.owner_person_id,
             department_id=body.department_id, due=body.due, created_by=pr.id)
    db.add(t)
    db.flush()
    log_event(cid, "task.created", f"{pr.person.name} added: {t.title}", actor=pr.person.name, link="#sync", db=db)
    db.commit()
    return {"id": t.id, "similar": similar}


class TaskPatch(BaseModel):
    title: str | None = Field(None, min_length=3, max_length=200)
    detail: str | None = Field(None, max_length=4000)
    status: str | None = Field(None, pattern="^(open|doing|blocked|done)$")
    owner_crew: str | None = None
    owner_person_id: int | None = None
    due: str | None = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")


@api.patch("/tasks/{tid}")
def patch_task(tid: int, body: TaskPatch, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    t = db.get(Task, tid)
    if t is None or not pr.can_see_company(t.company_id):
        raise HTTPException(404, "Task not found")
    if pr.role == "member" and t.created_by != pr.id and t.owner_person_id != pr.id:
        raise HTTPException(403, "Members can change tasks they created or own")
    before = t.status
    for k in ("title", "detail", "status", "due"):
        v = getattr(body, k)
        if v is not None:
            setattr(t, k, v)
    if body.owner_crew is not None:
        t.owner_crew = body.owner_crew if body.owner_crew in CREW else ""
    if body.owner_person_id is not None:
        t.owner_person_id = body.owner_person_id or None
    if body.status and body.status != before:
        verb = {"done": "finished", "doing": "started", "blocked": "flagged as blocked", "open": "reopened"}[body.status]
        log_event(t.company_id, "task." + body.status, f"{pr.person.name} {verb}: {t.title}", actor=pr.person.name, link="#sync", db=db)
        if body.status == "blocked":
            ch = CE.command_channel(db, t.company_id)
            p = CE.create_post(db, ch, f"Blocked: #{t.id} {t.title} (flagged by {pr.person.name}). @Command can you take this?",
                               "system", meta={"display": "Kestrel"})
            db.commit()
            CE.spawn(CE.after_post(p.id))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ presence and the activity feed
class PresenceIn(BaseModel):
    page: str = Field("", max_length=40)
    build_id: int | None = None
    editing: bool = False


ONLINE = timedelta(seconds=75)


@api.post("/presence")
def heartbeat(body: PresenceIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    row = db.get(Presence, pr.id)
    if row is None:
        row = Presence(person_id=pr.id)
        db.add(row)
    row.company_id, row.page, row.build_id, row.editing, row.last_seen = pr.person.company_id, body.page, body.build_id, body.editing, utcnow()
    db.commit()
    others = []
    if body.build_id:
        for r, p in db.execute(select(Presence, Person).join(Person, Person.id == Presence.person_id).where(
                Presence.build_id == body.build_id, Presence.person_id != pr.id, Presence.last_seen >= utcnow() - ONLINE)):
            others.append({"name": p.name, "editing": r.editing})
    return {"here": others}


def online(db: DB, cid: int) -> list[dict]:
    rows = db.execute(select(Presence, Person).join(Person, Person.id == Presence.person_id).where(
        Presence.company_id == cid, Presence.last_seen >= utcnow() - ONLINE)).all()
    out = []
    for r, p in rows:
        b = db.get(Build, r.build_id) if r.build_id else None
        out.append({"name": p.name, "page": r.page, "build": b.name if b else "", "editing": r.editing})
    return out


def activity(db: DB, cid: int, after: int = 0, limit: int = 60) -> list[dict]:
    q = select(Activity).where(Activity.company_id == cid, Activity.id > after).order_by(Activity.id.desc()).limit(limit)
    return [{"id": a.id, "at": a.ts.isoformat(), "actor": a.actor, "actor_type": a.actor_type, "kind": a.kind, "text": a.text,
             "link": a.link} for a in db.scalars(q)]


@api.get("/activity")
def activity_feed(company_id: int | None = None, after: int = 0, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return {"items": activity(db, cid_for(db, pr, company_id), after)}


@api.get("/sync")
def sync_view(company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = cid_for(db, pr, company_id)
    CE.ensure_channels(db, cid)
    names, depts = _maps(db, cid)
    tasks = [task_out(t, names, depts) for t in db.scalars(select(Task).where(Task.company_id == cid).order_by(Task.updated_at.desc()).limit(200))]
    cmd = db.scalar(select(Channel).where(Channel.company_id == cid, Channel.kind == "command"))
    last = None
    if cmd:
        for p in db.scalars(select(Post).where(Post.channel_id == cmd.id, Post.crew_key == "conductor").order_by(Post.id.desc()).limit(20)):
            if (p.meta or {}).get("brief"):
                last = {"text": p.text, "at": p.created_at.isoformat(), "post_id": p.id}
                break
    co = db.get(Company, cid)
    return {"company": co.name if co else "", "company_id": cid, "brief": last, "brief_now": CE.brief_text(db, cid),
            "tasks": tasks, "online": online(db, cid), "activity": activity(db, cid), "academy": D.academy(db, cid),
            "command_channel_id": cmd.id if cmd else None}


@api.post("/crew/brief")
async def brief_now(company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role not in ADMINS + ("dept_head",):
        raise HTTPException(403, "Admins and department heads can ask for a brief")
    cid = cid_for(db, pr, company_id)
    pid = await CE.post_brief(cid)
    return {"post_id": pid}
