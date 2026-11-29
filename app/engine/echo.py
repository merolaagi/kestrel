"""Echo: the swarm agent that notices when an idea has already been built.

TF-IDF (words + word pairs) cosine similarity between the new idea and every build the person can see.
Above the threshold in Settings, Echo hints at the matches; the person can reuse one, fork it, or say how theirs
deviates, and the deviation is stored on the new build so the next person sees why both exist."""
from __future__ import annotations

import math
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from .. import settings_store as S
from ..auth import Principal
from ..models import Build, Person

WORD = re.compile(r"[a-z0-9]+")
STOP = set("a an and are as at be build by can create for from get give has have help i in into is it its make me "
           "my new of on or our please so some that the their them then this to tool up us use want we which will "
           "with would you your app agent workflow".split())


def _stem(x: str) -> str:
    """Light stemming so 'drafts', 'drafter' and 'drafting' meet ('replies' -> 'reply')."""
    if len(x) > 5 and x.endswith("ies"):
        return x[:-3] + "y"
    for suf in ("ing", "ers", "er", "es", "s", "ed"):
        if x.endswith(suf) and len(x) - len(suf) >= 4:
            return x[: -len(suf)]
    return x


def _terms(text: str) -> list[str]:
    w = [x for x in WORD.findall((text or "").lower()) if x not in STOP and len(x) > 2]
    w = [_stem(x) for x in w]
    return w + [f"{a}_{b}" for a, b in zip(w, w[1:])]


def build_text(b: Build) -> str:
    prompts = " ".join(((n.get("config") or {}).get("system") or "") for n in (b.graph or {}).get("nodes", [])
                       if n.get("type") == "llm")
    return f"{b.name} {b.name} {b.description} {b.deviation_note} {prompts[:2000]}"


def visible(db: DB, pr: Principal) -> list[Build]:
    q = select(Build).where(Build.status != "archived")
    if not pr.is_owner:
        q = q.where((Build.company_id == pr.person.company_id) | (Build.visibility == "public"))
    rows = list(db.scalars(q))
    p: Person = pr.person
    if pr.role in ("owner", "company_admin", "analyst"):
        return rows
    return [b for b in rows if b.owner_id == p.id or b.visibility in ("company", "public") or
            (b.visibility == "team" and b.department_id == p.department_id) or
            (pr.role == "dept_head" and b.department_id == p.department_id)]


def similar(db: DB, pr: Principal, text: str, exclude_id: int | None = None, k: int = 3) -> list[dict]:
    pool = [b for b in visible(db, pr) if b.id != exclude_id]
    if not pool or not text.strip():
        return []
    docs = [Counter(_terms(build_text(b))) for b in pool]
    q = Counter(_terms(text))
    if not q:
        return []
    n = len(docs) + 1
    df = Counter(t for d in docs + [q] for t in d)
    idf = {t: math.log((n + 1) / (df[t] + 0.5)) + 1 for t in df}

    def vec(c):
        v = {t: (1 + math.log(f)) * idf[t] for t, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        return {t: x / norm for t, x in v.items()}

    qv = vec(q)
    thr = float(S.get("echo_threshold"))
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.id.in_({b.owner_id for b in pool if b.owner_id})))}
    out = []
    for b, d in zip(pool, docs):
        dv = vec(d)
        score = sum(x * dv.get(t, 0) for t, x in qv.items())
        if score >= thr:
            shared = sorted((t for t in qv if t in dv and "_" not in t), key=lambda t: -(qv[t] * dv[t]))[:5]
            out.append({"id": b.id, "name": b.name, "kind": b.kind, "slug": b.slug, "owner": names.get(b.owner_id, ""),
                        "visibility": b.visibility, "status": b.status, "runs": b.run_count, "score": round(score, 2),
                        "shared": shared, "description": b.description[:240], "deviation_note": b.deviation_note[:240]})
    return sorted(out, key=lambda o: -o["score"])[:k]


def hint_text(dups: list[dict]) -> str:
    if not dups:
        return ""
    top = dups[0]
    more = f" and {len(dups) - 1} more" if len(dups) > 1 else ""
    return (f"Echo: this looks like **{top['name']}** ({top['kind']} by {top['owner'] or 'someone'}, "
            f"{int(top['score'] * 100)}% similar){more}. Reuse or fork it, or tell me how yours is different "
            f"and I'll build it as a deliberate variant.")


def similar_ideas(db: DB, company_id: int | None, text: str, k: int = 3) -> list[dict]:
    """Open idea tasks on the Sync board that look like this one (somebody may already be on it)."""
    from ..models import Task
    if company_id is None or not text.strip():
        return []
    pool = list(db.scalars(select(Task).where(Task.company_id == company_id, Task.status != "done", Task.kind.in_(("idea", "task")))))
    if not pool:
        return []
    docs = [Counter(_terms(f"{t.title} {t.detail}")) for t in pool]
    q = Counter(_terms(text))
    if not q:
        return []
    n = len(docs) + 1
    df = Counter(t for d in docs + [q] for t in d)
    idf = {t: math.log((n + 1) / (df[t] + 0.5)) + 1 for t in df}

    def vec(c):
        v = {t: (1 + math.log(f)) * idf[t] for t, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        return {t: x / norm for t, x in v.items()}

    qv, thr, out = vec(q), float(S.get("echo_threshold")), []
    for t, d in zip(pool, docs):
        dv = vec(d)
        score = sum(x * dv.get(w, 0) for w, x in qv.items())
        if score >= thr:
            out.append({"task_id": t.id, "title": t.title, "status": t.status, "kind": t.kind, "score": round(score, 2)})
    return sorted(out, key=lambda o: -o["score"])[:k]
