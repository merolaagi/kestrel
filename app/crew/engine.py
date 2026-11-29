"""How a message moves: someone posts (in Kestrel, Slack or Teams) -> mentioned crew or agents answer, or the
Conductor routes it -> answers may hand off with @Name (at most 3 deep) -> tasks land on the Sync board ->
everything is mirrored to the channel's Slack channel and Teams conversation."""
from __future__ import annotations

import asyncio
import json
import logging
import re

import httpx
from sqlalchemy import select

from .. import settings_store as S
from ..activity import log_event
from ..db import SessionLocal
from ..models import Build, Channel, Company, Person, Post, Task, utcnow
from ..services import governance as G
from . import data as D
from .registry import CREW, NAMES, route

log = logging.getLogger("kestrel.crew")
MAX_DEPTH = 3
MENTION = re.compile(r"@\[([^\]]{2,120})\]|@([A-Za-z][\w.-]{1,40})")
_TASKS: set = set()


def crew_person(cid: int) -> Person:
    """Who crew model calls are metered to: the company itself (no person, no department)."""
    return Person(id=None, company_id=cid, department_id=None, name="Kestrel crew", email="crew@kestrel", role="member")


def parse_mentions(db, cid: int, text: str) -> list[str]:
    out = []
    for m in MENTION.finditer(text or ""):
        name = (m.group(1) or m.group(2) or "").strip()
        low = name.lower()
        if low in NAMES:
            out.append("crew:" + NAMES[low])
            continue
        b = db.scalar(select(Build).where(Build.company_id == cid, Build.status != "archived", Build.kind != "app",
                                          (Build.name == name) | (Build.slug == low)))
        if b:
            out.append(f"build:{b.id}")
    return list(dict.fromkeys(out))


def author_label(db, p: Post) -> str:
    if p.author_type == "crew":
        return CREW[p.crew_key].name if p.crew_key in CREW else p.crew_key
    if p.author_type == "build" and p.build_id:
        b = db.get(Build, p.build_id)
        return b.name if b else "Agent"
    if p.person_id:
        per = db.get(Person, p.person_id)
        return per.name if per else "Someone"
    return (p.meta or {}).get("display", "Kestrel")


# ------------------------------------------------------------------ posting
def create_post(db, ch: Channel, text: str, author_type: str, person_id=None, crew_key="", build_id=None, thread_id=None,
                depth=0, source="kestrel", external_id="", meta=None) -> Post:
    p = Post(channel_id=ch.id, thread_id=thread_id, author_type=author_type, person_id=person_id, crew_key=crew_key,
             build_id=build_id, text=text[:20000], mentions=parse_mentions(db, ch.company_id, text), source=source,
             external_id=external_id, meta=meta or {}, depth=depth)
    db.add(p)
    db.flush()
    return p


def spawn(coro):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    t = loop.create_task(coro)
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)
    return t


async def after_post(post_id: int, mirror: bool = True) -> None:
    """Mirror a new post to Slack/Teams, then let the crew and agents respond."""
    try:
        if mirror:
            await mirror_out(post_id)
        await respond_to(post_id)
    except Exception:  # noqa: BLE001
        log.exception("crew processing failed for post %s", post_id)


# ------------------------------------------------------------------ responding
async def respond_to(post_id: int) -> None:
    with SessionLocal() as db:
        p = db.get(Post, post_id)
        ch = db.get(Channel, p.channel_id) if p else None
        if not p or not ch or p.depth >= MAX_DEPTH:
            return
        crew_keys = [m.split(":")[1] for m in p.mentions if m.startswith("crew:")]
        build_ids = [int(m.split(":")[1]) for m in p.mentions if m.startswith("build:")]
        if p.author_type == "crew":
            crew_keys = [k for k in crew_keys if k != p.crew_key]
        routed = False
        if not crew_keys and not build_ids and p.author_type == "person" and ch.auto_route:
            present = ch.crew or list(CREW)
            crew_keys = route(p.text, present)
            routed = bool(crew_keys)
        root = p.thread_id or p.id
        cid, depth, text = ch.company_id, p.depth, p.text
        trigger_person = db.get(Person, p.person_id) if p.person_id else None
        if trigger_person is not None:
            db.expunge(trigger_person)
        if routed and "conductor" in (ch.crew or list(CREW)):
            names = ", ".join("@" + CREW[k].name for k in crew_keys)
            cp = create_post(db, ch, f"Routing to {names}.", "crew", crew_key="conductor", thread_id=root, depth=depth + 1,
                             meta={"routing": crew_keys})
            cp.mentions = []  # routing note informs; the picks are run directly below
            db.commit()
            spawn(mirror_out(cp.id))
        ch_id = ch.id
    for key in crew_keys:
        await crew_reply(key, ch_id, root, text, depth + 1, trigger_person)
    for bid in build_ids:
        await build_reply(bid, ch_id, root, text, depth + 1, trigger_person)


def _thread_context(db, root: int, limit: int = 12) -> str:
    rows = list(db.scalars(select(Post).where((Post.id == root) | (Post.thread_id == root)).order_by(Post.id)))[-limit:]
    return "\n".join(f"{author_label(db, r)}: {r.text[:800]}" for r in rows)


async def crew_reply(key: str, ch_id: int, root: int, text: str, depth: int, person: Person | None) -> int | None:
    c = CREW.get(key)
    if c is None:
        return None
    with SessionLocal() as db:
        ch = db.get(Channel, ch_id)
        cid = ch.company_id
        ctx = _thread_context(db, root)
        model = G.pick_model(None, "architect_model")
        tasks: list = []
        if model.startswith("kestrel-sim"):
            reply, handoffs, tasks = c.sim(db, cid, text, ch)
        else:
            try:
                reply, tasks = await _llm_reply(c, db, cid, ctx, text, model, person)
            except G.Blocked as e:
                reply, tasks = f"I can't answer right now: {e.message}", []
            except Exception as e:  # noqa: BLE001
                log.warning("crew %s model call failed, using data reply: %s", key, e)
                reply, _, tasks = c.sim(db, cid, text, ch)
        made = _apply_tasks(db, cid, ch, key, tasks, person)
        if made:
            reply += "\n" + "\n".join(f"Task #{t.id}: {t.title} → {CREW[t.owner_crew].name if t.owner_crew in CREW else 'team'}" for t in made)
        post = create_post(db, ch, reply, "crew", crew_key=key, thread_id=root, depth=depth)
        log_event(cid, "crew.reply", f"{c.name} answered in #{ch.name}", actor=c.name, actor_type="crew", link="#channels", db=db)
        db.commit()
        pid = post.id
    await after_post(pid)
    return pid


def _apply_tasks(db, cid: int, ch: Channel, key: str, tasks: list, person: Person | None) -> list[Task]:
    made = []
    for t in tasks or []:
        if "_start" in t:
            for tid in t["_start"]:
                row = db.get(Task, tid)
                if row and row.company_id == cid and row.status == "open":
                    row.status = "doing"
            continue
        title = str(t.get("title", ""))[:200]
        if not title or db.scalar(select(Task).where(Task.company_id == cid, Task.title == title, Task.status != "done")):
            continue
        row = Task(company_id=cid, title=title, detail=str(t.get("detail", ""))[:2000], kind=t.get("kind", "task"),
                   owner_crew=t.get("owner", "") if t.get("owner") in CREW else "", department_id=t.get("department_id"),
                   channel_id=ch.id, created_by_crew=key, created_by=person.id if person else None)
        db.add(row)
        db.flush()
        made.append(row)
        log_event(cid, "task.created", f"{CREW[key].name} created task: {title}", actor=CREW[key].name, actor_type="crew", link="#sync", db=db)
    return made


async def _llm_reply(c, db, cid: int, ctx: str, text: str, model: str, person: Person | None) -> tuple[str, list]:
    from ..engine import llm
    co = db.get(Company, cid)
    others = ", ".join(f"@{x.name} ({x.role})" for x in CREW.values() if x.key != c.key)
    system = (f"You are {c.name}, the {c.role} in the Kestrel crew at {co.name if co else 'this company'}. Mission: {c.mission}\n"
              f"You coach a company that is still learning to use AI well. Use get_facts before stating any number. Be concrete, kind "
              f"and brief (under 140 words). Never name individual people; talk about teams. Hand off to a crew member only when they "
              f"should act, by writing their @Name. Crew: {others}. Create tasks for concrete next steps with create_task.")
    tools = [{"name": "get_facts", "description": "Company facts: " + ", ".join(D.SNAPSHOTS),
              "parameters": {"type": "object", "properties": {"kind": {"type": "string", "enum": list(D.SNAPSHOTS)}}, "required": ["kind"]}},
             {"name": "create_task", "description": "Put a next step on the Sync board.",
              "parameters": {"type": "object", "properties": {"title": {"type": "string"}, "detail": {"type": "string"},
                                                              "owner": {"type": "string", "enum": list(CREW)},
                                                              "kind": {"type": "string", "enum": ["task", "idea", "decision", "blocker"]}},
                             "required": ["title"]}}]
    msgs = [{"role": "user", "content": f"Thread so far:\n{ctx}\n\nRespond to the latest message as {c.name}."}]
    tasks: list = []
    who = person or crew_person(cid)
    for _ in range(4):
        r = await llm.chat(who, model, system, msgs, tools, max_tokens=900, task="analysis", platform="crew")
        if not r.tool_calls:
            return r.text.strip() or "(no answer)", tasks
        msgs.append({"role": "assistant", "content": r.text, "tool_calls": r.tool_calls})
        for call in r.tool_calls:
            if call["name"] == "get_facts" and call["arguments"].get("kind") in D.SNAPSHOTS:
                out = json.dumps(D.SNAPSHOTS[call["arguments"]["kind"]](db, cid), default=str)[:6000]
            elif call["name"] == "create_task":
                tasks.append(call["arguments"])
                out = "queued"
            else:
                out = "unknown tool"
            msgs.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": out})
    return "I ran out of steps; see the facts above.", tasks


async def build_reply(bid: int, ch_id: int, root: int, text: str, depth: int, person: Person | None) -> int | None:
    from ..engine.runner import run_build
    with SessionLocal() as db:
        b = db.get(Build, bid)
        ch = db.get(Channel, ch_id)
        if b is None or ch is None or b.company_id != ch.company_id:
            return None
        ctx = _thread_context(db, root)
        cid = ch.company_id
    r = await run_build(bid, person or crew_person(cid), f"Channel conversation:\n{ctx}\n\nAnswer the latest message.", "chat")
    with SessionLocal() as db:
        ch = db.get(Channel, ch_id)
        post = create_post(db, ch, r.output if r.status == "ok" else f"I couldn't finish: {r.error[:300]}", "build", build_id=bid,
                           thread_id=root, depth=depth, meta={"run_id": r.id})
        db.commit()
        pid = post.id
    await after_post(pid)
    return pid


# ------------------------------------------------------------------ the Conductor's daily brief
def brief_text(db, cid: int) -> str:
    a, s, r, t, ac, v = D.adoption(db, cid), D.spend(db, cid), D.risk(db, cid), D.tasks(db, cid), D.academy(db, cid), D.value(db, cid)
    open_ = [x for x in t if x["status"] in ("open", "doing", "blocked")]
    blocked = [x for x in t if x["status"] == "blocked"]
    head = sum(x["headcount"] for x in a) or 1
    active = sum(x["active"] for x in a)
    lines = [f"**Situation brief** · {utcnow():%a %d %b}",
             f"• Adoption: {round(100 * active / head)}% of people used AI in 30 days; lowest: " +
             ", ".join(f"{x['department']} {x['adoption_pct']}%" for x in a[:2]) if a else "• Adoption: no departments yet",
             f"• Learning: {ac['learner_pct']}% have started the Academy, {ac['certificates']} certificates",
             f"• Spend: ${s['total_mtd']:,.0f} this month; ${s['saved_usd']:,.0f} saved by routing, ${s['opportunity_usd']:,.0f} still on the table",
             f"• Value: {v['departments_with_goals']}/{v['departments']} departments have ROI goals; ${v['value_logged_mtd']:,.0f} logged this month",
             f"• Risk: {r['events_7d']} prompts with sensitive data in 7 days (policy {r['pii_mode']}); "
             f"{len([x for x in r['shadow_tools'] if x['status'] != 'sanctioned'])} unapproved AI tools on the network",
             f"• Work: {len(open_)} open items, {len(blocked)} blocked" + (": " + "; ".join(x["title"] for x in blocked[:3]) if blocked else "")]
    if open_:
        lines.append("Top of the list: " + "; ".join(f"#{x['id']} {x['title']}" + (f" ({x['owner']})" if x["owner"] else "") for x in open_[:4]))
    return "\n".join(lines)


def command_channel(db, cid: int) -> Channel:
    ch = db.scalar(select(Channel).where(Channel.company_id == cid, Channel.kind == "command"))
    if ch is None:
        ch = Channel(company_id=cid, name="ai-command", kind="command", topic="Where the crew and leaders coordinate AI across the company",
                     crew=list(CREW))
        db.add(ch)
        db.flush()
    return ch


DEFAULT_ROOMS = [
    ("ai-command", "command", "Where leaders and the crew coordinate AI across the company", None),
    ("ai-rollout", "project", "Getting every team started: lessons, first uses, wins", ["conductor", "tutor", "coach", "adoption", "delivery"]),
    ("ai-ideas", "project", "Every AI idea, in one place. Intake sizes it and checks for duplicates", ["conductor", "intake", "delivery", "assay"]),
    ("ai-risk", "project", "Data protection, unapproved tools and spend", ["conductor", "compliance", "lookout", "finops", "command"]),
]


def ensure_channels(db, cid: int) -> bool:
    """Every company has the four AI rooms and one room per department; the Conductor greets the company once.
    Idempotent: fills in whatever is missing (e.g. #ai-command made earlier by a findings post)."""
    from ..models import Department
    have = {c.name: c for c in db.scalars(select(Channel).where(Channel.company_id == cid))}
    made = False
    for name, kind, topic, crew in DEFAULT_ROOMS:
        if name not in have:
            db.add(Channel(company_id=cid, name=name, kind=kind, topic=topic, crew=crew or list(CREW)))
            made = True
    dept_rooms = {c.department_id for c in have.values() if c.kind == "department"}
    for d in db.scalars(select(Department).where(Department.company_id == cid)):
        slug = re.sub(r"[^a-z0-9]+", "-", d.name.lower()).strip("-")[:70] or f"dept-{d.id}"
        if d.id not in dept_rooms and f"{slug}-ai" not in have:
            db.add(Channel(company_id=cid, name=f"{slug}-ai", kind="department", topic=f"{d.name}: using AI in our work",
                           crew=["conductor", "tutor", "coach", "intake"], department_id=d.id))
            made = True
    db.flush()
    ch = command_channel(db, cid)
    greeted = db.scalar(select(Post.id).where(Post.channel_id == ch.id, Post.crew_key == "conductor", Post.author_type == "crew",
                                              Post.text.like("Welcome.%")))
    has_people = db.scalar(select(Post.id).where(Post.channel_id == ch.id, Post.author_type == "person"))
    if not greeted and not has_people:
        create_post(db, ch, "Welcome. I'm the Conductor. The crew and I watch how your company uses AI and help every team get good at it. "
                            "Ask anything here, mention one of us with @Name (try @Tutor, @Adoption or @FinOps), or post ideas in #ai-ideas.",
                    "crew", crew_key="conductor")
        create_post(db, ch, brief_text(db, cid), "crew", crew_key="conductor", meta={"brief": True})
        log_event(cid, "channel.created", "The crew opened the AI channels", actor="Conductor", actor_type="crew", link="#channels", db=db)
        made = True
    if made:
        db.commit()
    return made


async def post_brief(cid: int) -> int:
    with SessionLocal() as db:
        ch = command_channel(db, cid)
        p = create_post(db, ch, brief_text(db, cid), "crew", crew_key="conductor", meta={"brief": True})
        log_event(cid, "crew.brief", "Conductor posted the situation brief", actor="Conductor", actor_type="crew", link="#sync", db=db)
        db.commit()
        pid = p.id
    await mirror_out(pid)
    return pid


async def briefs_due() -> int:
    from datetime import timedelta
    n = 0
    with SessionLocal() as db:
        cids = [c.id for c in db.scalars(select(Company).where(Company.status == "active"))]
        due = []
        for cid in cids:
            ch = db.scalar(select(Channel).where(Channel.company_id == cid, Channel.kind == "command"))
            if ch is None:
                continue
            last = db.scalar(select(Post).where(Post.channel_id == ch.id, Post.crew_key == "conductor").order_by(Post.id.desc()))
            if last is None or not (last.meta or {}).get("brief") or last.created_at < utcnow() - timedelta(hours=20):
                due.append(cid)
    for cid in due:
        await post_brief(cid)
        n += 1
    return n


# ------------------------------------------------------------------ bridges: Kestrel -> Slack / Teams
async def mirror_out(post_id: int) -> None:
    with SessionLocal() as db:
        p = db.get(Post, post_id)
        if p is None:
            return
        ch = db.get(Channel, p.channel_id)
        label = author_label(db, p)
        src = p.source  # a message that came from Slack is copied to Teams (and back), never echoed to its own side
        root = db.get(Post, p.thread_id) if p.thread_id else None
        slack_ch, teams = ch.slack_channel_id, dict(ch.teams_ref or {})
        thread_ts = (root.meta or {}).get("slack_ts") if root else None
        text = p.text
    if slack_ch and src != "slack" and S.get("slack_bot_token"):
        try:
            from ..integrations.routes import _slack_api
            j = await _slack_api("chat.postMessage", channel=slack_ch, text=text[:3900], username=f"{label} · Kestrel"[:80],
                                 **({"thread_ts": thread_ts} if thread_ts else {}))
            if j.get("ok"):
                with SessionLocal() as db:
                    row = db.get(Post, post_id)
                    row.meta = {**(row.meta or {}), "slack_ts": j.get("ts")}
                    db.commit()
        except Exception as e:  # noqa: BLE001
            log.warning("slack mirror failed: %s", e)
    if teams.get("service_url") and teams.get("conversation_id") and src != "teams" and S.get("teams_app_id"):
        try:
            from ..integrations.routes import _bot_auth
            async with httpx.AsyncClient(timeout=20) as c:
                await c.post(f"{teams['service_url'].rstrip('/')}/v3/conversations/{teams['conversation_id']}/activities",
                             headers={"Authorization": f"Bearer {await _bot_auth()}"},
                             json={"type": "message", "textFormat": "markdown", "text": f"**{label}**  \n{text}"[:20000]})
        except Exception as e:  # noqa: BLE001
            log.warning("teams mirror failed: %s", e)


def inbound(kind: str, external_channel: str, person: Person | None, text: str, external_id: str, thread_external: str = "",
            display: str = "") -> int | None:
    """A Slack/Teams message in a bridged channel becomes a Kestrel post (then the crew may answer). Returns post id."""
    with SessionLocal() as db:
        if kind == "slack":
            ch = db.scalar(select(Channel).where(Channel.slack_channel_id == external_channel, Channel.archived.is_(False)))
        else:
            ch = next((c for c in db.scalars(select(Channel).where(Channel.archived.is_(False)))
                       if (c.teams_ref or {}).get("conversation_id") == external_channel), None)
        if ch is None:
            return None
        root = None
        if thread_external:
            for cand in db.scalars(select(Post).where(Post.channel_id == ch.id).order_by(Post.id.desc()).limit(400)):
                if (cand.meta or {}).get("slack_ts") == thread_external or cand.external_id == thread_external:
                    root = cand.thread_id or cand.id
                    break
        p = create_post(db, ch, text, "person", person_id=person.id if person else None, thread_id=root, source=kind,
                        external_id=external_id, meta={"display": display or f"{kind.title()} user", "slack_ts": external_id if kind == "slack" else None})
        db.commit()
        return p.id


# ------------------------------------------------------------------ synchronous, data-only replies (seeding, tests)
def respond_sync(db, p: Post) -> list[Post]:
    """The same routing and hand-offs as respond_to, using the crew's data-backed replies, inside one session.
    Used to seed a realistic conversation; nothing is mirrored."""
    ch = db.get(Channel, p.channel_id)
    if p.depth >= MAX_DEPTH:
        return []
    keys = [m.split(":")[1] for m in p.mentions if m.startswith("crew:")]
    if p.author_type == "crew":
        keys = [k for k in keys if k != p.crew_key]
    root = p.thread_id or p.id
    out = []
    if not keys and p.author_type == "person" and ch.auto_route:
        keys = route(p.text, ch.crew or list(CREW))
        if keys and "conductor" in (ch.crew or list(CREW)):
            note = create_post(db, ch, "Routing to " + ", ".join("@" + CREW[k].name for k in keys) + ".", "crew",
                               crew_key="conductor", thread_id=root, depth=p.depth + 1, meta={"routing": keys})
            note.mentions = []
            out.append(note)
    person = db.get(Person, p.person_id) if p.person_id else None
    for k in keys:
        reply, _, tasks = CREW[k].sim(db, ch.company_id, p.text, ch)
        made = _apply_tasks(db, ch.company_id, ch, k, tasks, person)
        if made:
            reply += "\n" + "\n".join(f"Task #{t.id}: {t.title} → {CREW[t.owner_crew].name if t.owner_crew in CREW else 'team'}" for t in made)
        r = create_post(db, ch, reply, "crew", crew_key=k, thread_id=root, depth=p.depth + 1)
        log_event(ch.company_id, "crew.reply", f"{CREW[k].name} answered in #{ch.name}", actor=CREW[k].name, actor_type="crew",
                  link="#channels", db=db)
        out.append(r)
        out += respond_sync(db, r)
    return out
