"""What Slack and Teams messages do once verified: find the person, pick the agent, run it, reply.

In a message:  "help", "list", "use <agent>" (pin this channel to an agent), or "<agent>: question".
Anything else goes to the channel's pinned agent, else the company's default agent, else the AI engine chat."""
from __future__ import annotations

import re

from sqlalchemy import func, select

from ..db import SessionLocal
from ..engine import llm
from ..engine.runner import run_build
from ..models import Build, ChannelLink, CompanyIntegration, Person, SeenEvent, utcnow
from ..services import governance as G

HELP = ("I'm Kestrel. Ask me anything, or talk to one of your company's agents:\n"
        "• `list` shows the agents you can use\n"
        "• `<agent name>: your question` asks that agent\n"
        "• `use <agent name>` makes it the default agent in this channel\n"
        "• `use engine` goes back to the general AI engine\n"
        "• `link <kestrel channel>` bridges this channel with a Kestrel channel, both ways (`unlink` to stop)\n"
        "Usage is metered to you, under your department's budget and your company's model policy.")


def seen(event_id: str) -> bool:
    """True if this delivery was already handled (and records it if not)."""
    if not event_id:
        return False
    with SessionLocal() as db:
        if db.get(SeenEvent, event_id[:120]):
            return True
        db.add(SeenEvent(id=event_id[:120]))
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - a concurrent duplicate
            db.rollback()
            return True
    return False


def company_for(kind: str, external_id: str) -> int | None:
    if not external_id:
        return None
    col = CompanyIntegration.slack_team_id if kind == "slack" else CompanyIntegration.teams_tenant_id
    with SessionLocal() as db:
        ci = db.scalar(select(CompanyIntegration).where(col == external_id))
        return ci.company_id if ci else None


def person_for(company_id: int, email: str) -> Person | None:
    if not email:
        return None
    with SessionLocal() as db:
        p = db.scalar(select(Person).where(func.lower(Person.email) == email.lower(), Person.active.is_(True)))
        if p is None or (p.company_id != company_id and p.role != "owner"):
            return None
        db.expunge(p)
        return p


def _visible_builds(db, p: Person) -> list[Build]:
    q = select(Build).where(Build.company_id == p.company_id, Build.status != "archived", Build.kind != "app")
    rows = list(db.scalars(q.order_by(Build.name)))
    return [b for b in rows if b.visibility in ("company", "public") or b.owner_id == p.id or
            (b.visibility == "team" and b.department_id == p.department_id)]


def _find(db, p: Person, name: str) -> Build | None:
    name = name.strip().lower()
    builds = _visible_builds(db, p)
    return next((b for b in builds if b.name.lower() == name or b.slug == name), None) or next(
        (b for b in builds if b.name.lower().startswith(name)), None)


async def handle(kind: str, company_id: int, person: Person, channel_id: str, text: str) -> str:
    text = re.sub(r"<@[^>]+>", "", text or "").strip()
    low = text.lower()
    if not text or low in ("help", "?"):
        return HELP
    with SessionLocal() as db:
        if low == "list":
            bs = _visible_builds(db, person)
            return "Agents you can use:\n" + "\n".join(f"• {b.name} — {b.description[:90]}" for b in bs[:40]) if bs else \
                "No agents yet. Build one in Kestrel Studio."
        m = re.match(r"(?i)^link\s+#?([\w-]{1,80})$", text)
        if m:
            return link_channel(company_id, person, kind, channel_id, m.group(1))
        if low == "unlink":
            return unlink_channel(company_id, person, kind, channel_id)
        m = re.match(r"(?i)^use\s+(.+)$", text)
        if m:
            target = m.group(1).strip()
            link = db.scalar(select(ChannelLink).where(ChannelLink.kind == kind, ChannelLink.channel_id == channel_id))
            if target.lower() in ("engine", "kestrel", "none"):
                if link:
                    db.delete(link)
                    db.commit()
                return "This channel now talks to the general AI engine."
            b = _find(db, person, target)
            if b is None:
                return f"I couldn't find an agent called '{target}'. Try `list`."
            if link is None:
                db.add(ChannelLink(company_id=company_id, kind=kind, channel_id=channel_id, build_id=b.id, created_by=person.id))
            else:
                link.build_id = b.id
            db.commit()
            return f"This channel now talks to *{b.name}*. Everyone's usage is metered to them."
        target = None
        m = re.match(r"^([^:\n]{2,80}):\s*(.+)$", text, re.S)
        if m:
            target = _find(db, person, m.group(1))
            if target:
                text = m.group(2)
        if target is None:
            link = db.scalar(select(ChannelLink).where(ChannelLink.kind == kind, ChannelLink.channel_id == channel_id))
            if link:
                target = db.get(Build, link.build_id)
        if target is None:
            ci = db.scalar(select(CompanyIntegration).where(CompanyIntegration.company_id == company_id))
            if ci and ci.default_build_id:
                target = db.get(Build, ci.default_build_id)
        bid = target.id if target else None
        bname = target.name if target else None
    if bid:
        r = await run_build(bid, person, text, trigger=kind)
        if r.status != "ok":
            return f"{bname} could not finish: {r.error[:400]}"
        return r.output[:3800] or "(no answer)"
    try:
        rep = await llm.chat(person, llm.default_model(), "You are Kestrel, a helpful assistant inside the user's team chat. "
                             "Be concise.", [{"role": "user", "content": text}], task="chat", platform=kind)
        return rep.text[:3800]
    except G.Blocked as e:
        return f"Sorry: {e.message}"


def unknown_person_text(kind: str) -> str:
    return (f"I couldn't match your {kind.title()} account to a Kestrel account. Ask your Kestrel admin to add you with "
            f"the same email you use in {kind.title()}.")


def unknown_company_text(kind: str) -> str:
    w = "Slack workspace" if kind == "slack" else "Microsoft 365 tenant"
    return f"This {w} isn't linked to a Kestrel company yet. A Kestrel admin can link it on the Integrations page."


def now():
    return utcnow()


def link_channel(company_id: int, person: Person, kind: str, external: str, name: str, service_url: str = "") -> str:
    """Bridge a Slack channel / Teams conversation with a Kestrel channel. Admins and department heads only."""
    from ..models import Channel
    name = name.strip().lstrip("#").lower()
    if person.role not in ("owner", "company_admin", "dept_head"):
        return "Only admins and department heads can bridge channels."
    with SessionLocal() as db:
        ch = db.scalar(select(Channel).where(Channel.company_id == company_id, Channel.name == name, Channel.archived.is_(False)))
        if ch is None:
            return f"There's no Kestrel channel called #{name}."
        if kind == "slack":
            ch.slack_channel_id = external
        else:
            ch.teams_ref = {"service_url": service_url, "conversation_id": external}
        db.commit()
    return (f"Bridged with Kestrel #{name}. Messages here appear in Kestrel and the crew answers here too. "
            "Mention a crew member with @Name, e.g. @Coach or @Conductor.")


def unlink_channel(company_id: int, person: Person, kind: str, external: str) -> str:
    from ..models import Channel
    if person.role not in ("owner", "company_admin", "dept_head"):
        return "Only admins and department heads can unbridge channels."
    with SessionLocal() as db:
        n = 0
        for ch in db.scalars(select(Channel).where(Channel.company_id == company_id)):
            if kind == "slack" and ch.slack_channel_id == external:
                ch.slack_channel_id, n = "", n + 1
            elif kind == "teams" and (ch.teams_ref or {}).get("conversation_id") == external:
                ch.teams_ref, n = {}, n + 1
        db.commit()
    return "Unbridged." if n else "This channel wasn't bridged."
