"""Department insight: a stock-style usage chart (a box and whiskers per day for how much each active person used,
volume bars for the day's total) and, for any day, what the tokens went to and whether anything came of it.

Privacy: individuals are never named unless the viewer may name individuals in that department. Projects are
named and linked only when the viewer may open them; admins (and the department's head) can open everything."""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session as DB

from .auth import Principal, current
from .db import get_db
from .models import (Budget, Build, BuildVersion, Certificate, Channel, Department, LessonProgress, Outcome, Person, RoiGoal,
                     Run, Task, UsageEvent as U, utcnow)
from .services.analytics import month_key, month_start

api = APIRouter(prefix="/api/departments")


def _dept(db: DB, pr: Principal, did: int) -> Department:
    if pr.role == "member":
        raise HTTPException(403, "Members see their own usage only")
    d = db.get(Department, did)
    if d is None or not pr.can_see_dept(d):
        raise HTTPException(404, "Department not found")
    return d


def _can_open(pr: Principal, b: Build) -> bool:
    from .studio_api import can_view
    return can_view(pr, b)


def _project(pr: Principal, b: Build | None, names: dict) -> dict:
    if b is None:
        return {"id": None, "name": "Deleted project", "open": False}
    if _can_open(pr, b):
        return {"id": b.id, "name": b.name, "kind": b.kind, "status": b.status, "visibility": b.visibility,
                "owner": names.get(b.owner_id, ""), "open": True}
    return {"id": None, "name": f"A private {b.kind}", "kind": b.kind, "visibility": b.visibility, "open": False}


def _q(xs: list[float]) -> list[float]:
    """min, lower quartile, median, upper quartile, max."""
    xs = sorted(xs)
    if len(xs) == 1:
        return [xs[0]] * 5
    q = statistics.quantiles(xs, n=4, method="inclusive")
    return [xs[0], q[0], q[1], q[2], xs[-1]]


def _tok(ti, to) -> int:
    return int(ti or 0) + int(to or 0)


@api.get("/{did}/insight")
def insight(did: int, days: int = Query(60, ge=7, le=180), pr: Principal = Depends(current), db: DB = Depends(get_db)):
    d = _dept(db, pr, did)
    now = utcnow()
    start = datetime(now.year, now.month, now.day) - timedelta(days=days - 1)
    day = func.date(U.ts)
    per_person = defaultdict(dict)
    totals = {}
    for dy, pid, ti, to, c, n in db.execute(select(day, U.person_id, func.sum(U.input_tokens), func.sum(U.output_tokens), func.sum(U.cost_usd),
                                                  func.count(U.id)).where(U.department_id == d.id, U.ts >= start).group_by(day, U.person_id)):
        dy = str(dy)
        per_person[dy][pid] = _tok(ti, to)
        t = totals.setdefault(dy, [0, 0.0, 0])
        t[0] += _tok(ti, to)
        t[1] += float(c or 0)
        t[2] += n
    projects = defaultdict(int)
    for dy, n in db.execute(select(day, func.count(func.distinct(U.build_id))).where(U.department_id == d.id, U.ts >= start,
                                                                                   U.build_id.is_not(None)).group_by(day)):
        projects[str(dy)] = n
    value = defaultdict(float)
    for dy, v in db.execute(select(func.date(Outcome.ts), func.sum(Outcome.value_usd)).where(Outcome.department_id == d.id,
                                                                                            Outcome.ts >= start).group_by(func.date(Outcome.ts))):
        value[str(dy)] = float(v or 0)
    series = []
    for i in range(days):
        dy = (start + timedelta(days=i)).date().isoformat()
        vals = list(per_person.get(dy, {}).values())
        t = totals.get(dy, [0, 0.0, 0])
        series.append({"day": dy, "tokens": t[0], "cost": round(t[1], 4), "calls": t[2], "people": len(vals),
                       "box": _q(vals) if vals else None, "projects": projects.get(dy, 0), "value": round(value.get(dy, 0), 2)})
    active = [s["tokens"] for s in series if s["tokens"]]
    mean = statistics.mean(active) if active else 0
    sd = statistics.pstdev(active) if len(active) > 1 else 0
    for s in series:
        s["peak"] = bool(s["tokens"] and sd and s["tokens"] > mean + 1.5 * sd)
    return {"department": {"id": d.id, "name": d.name, "kind": d.kind}, "days": days, "series": series,
            "mean_tokens": round(mean), "profile": profile(db, pr, d)}


def profile(db: DB, pr: Principal, d: Department) -> dict:
    now = utcnow()
    since = now - timedelta(days=30)
    ms, mk = month_start(), month_key()
    people = list(db.scalars(select(Person).where(Person.department_id == d.id, Person.active.is_(True))))
    ids = [p.id for p in people]
    head = next((p for p in people if p.role == "dept_head"), None)
    act = db.scalar(select(func.count(func.distinct(U.person_id))).where(U.department_id == d.id, U.ts >= since)) or 0
    ti, to, cost, calls = db.execute(select(func.sum(U.input_tokens), func.sum(U.output_tokens), func.sum(U.cost_usd), func.count(U.id))
                                     .where(U.department_id == d.id, U.ts >= since)).one()
    mtd = float(db.scalar(select(func.sum(U.cost_usd)).where(U.department_id == d.id, U.ts >= ms)) or 0)
    models = [{"model": m, "tokens": _tok(a, b)} for m, a, b in db.execute(
        select(U.model, func.sum(U.input_tokens), func.sum(U.output_tokens)).where(U.department_id == d.id, U.ts >= since)
        .group_by(U.model).order_by(func.sum(U.input_tokens + U.output_tokens).desc()).limit(4))]
    work = [{"task": t, "tokens": _tok(a, b)} for t, a, b in db.execute(
        select(U.task_type, func.sum(U.input_tokens), func.sum(U.output_tokens)).where(U.department_id == d.id, U.ts >= since)
        .group_by(U.task_type).order_by(func.sum(U.input_tokens + U.output_tokens).desc()).limit(5))]
    budget = db.scalar(select(Budget).where(Budget.department_id == d.id, Budget.month == mk))
    goal = db.scalar(select(RoiGoal).where(RoiGoal.department_id == d.id, RoiGoal.active.is_(True)).order_by(RoiGoal.id.desc()))
    value = float(db.scalar(select(func.sum(Outcome.value_usd)).where(Outcome.department_id == d.id, Outcome.ts >= ms)) or 0)
    builds = list(db.scalars(select(Build).where(Build.department_id == d.id, Build.status != "archived")))
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.id.in_({b.owner_id for b in builds if b.owner_id})))}
    b_tok = {bid: (_tok(a, b), float(c or 0)) for bid, a, b, c in db.execute(
        select(U.build_id, func.sum(U.input_tokens), func.sum(U.output_tokens), func.sum(U.cost_usd))
        .where(U.build_id.in_([b.id for b in builds]), U.ts >= since).group_by(U.build_id))} if builds else {}
    b_runs = {bid: (n, f) for bid, n, f in db.execute(
        select(Run.build_id, func.count(Run.id), func.sum(case((Run.status != "ok", 1), else_=0)))
        .where(Run.build_id.in_([b.id for b in builds]), Run.started_at >= since).group_by(Run.build_id))} if builds else {}
    plist = []
    for b in sorted(builds, key=lambda b: -(b_tok.get(b.id, (0, 0))[0])):
        p = _project(pr, b, names)
        n, f = b_runs.get(b.id, (0, 0))
        p.update({"tokens_30d": b_tok.get(b.id, (0, 0))[0], "cost_30d": round(b_tok.get(b.id, (0, 0))[1], 2), "runs_30d": n or 0,
                  "failed_30d": int(f or 0), "visibility": b.visibility, "kind": b.kind})
        plist.append(p)
    learners = db.scalar(select(func.count(func.distinct(LessonProgress.person_id))).where(LessonProgress.person_id.in_(ids))) if ids else 0
    certs = db.scalar(select(func.count(Certificate.id)).where(Certificate.person_id.in_(ids))) if ids else 0
    tasks_open = db.scalar(select(func.count(Task.id)).where(Task.department_id == d.id, Task.status != "done")) or 0
    ch = db.scalar(select(Channel).where(Channel.department_id == d.id, Channel.kind == "department", Channel.archived.is_(False)))
    tokens = _tok(ti, to)
    return {"head": head.name if head else "", "headcount": len(people), "active_30d": act,
            "adoption_pct": round(100 * act / len(people)) if people else 0,
            "learning_pct": round(100 * (learners or 0) / len(people)) if people else 0, "certificates": certs or 0,
            "tokens_30d": tokens, "cost_30d": round(float(cost or 0), 2), "calls_30d": calls or 0, "spend_mtd": round(mtd, 2),
            "tokens_per_active": round(tokens / act) if act else 0,
            "budget": {"limit": budget.limit_usd, "pct": round(100 * mtd / budget.limit_usd) if budget.limit_usd else None,
                       "hard_cap": budget.hard_cap} if budget else None,
            "goal": {"name": goal.name, "target": goal.target, "metric": goal.metric} if goal else None,
            "value_mtd": round(value, 2), "value_per_dollar": round(value / mtd, 1) if mtd else None,
            "models": models, "work": work, "projects": plist,
            "projects_private_hidden": sum(1 for p in plist if not p["open"]), "open_tasks": tasks_open,
            "channel_id": ch.id if ch else None, "channel": ch.name if ch else ""}


@api.get("/{did}/day/{dy}")
def day_detail(did: int, dy: date, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    """What a day's tokens went to, hour by hour and by project, and what came of it."""
    d = _dept(db, pr, did)
    t0 = datetime(dy.year, dy.month, dy.day)
    t1 = t0 + timedelta(days=1)
    w = (U.department_id == d.id, U.ts >= t0, U.ts < t1)
    rows = db.execute(select(U.ts, U.person_id, U.build_id, U.task_type, U.model, U.platform, U.input_tokens, U.output_tokens,
                             U.cost_usd, U.status).where(*w)).all()
    hours = [[0, 0.0] for _ in range(24)]
    by = {"task": defaultdict(lambda: [0, 0.0]), "model": defaultdict(lambda: [0, 0.0]), "platform": defaultdict(lambda: [0, 0.0]),
          "build": defaultdict(lambda: [0, 0.0, 0]), "person": defaultdict(int)}
    errors = 0
    for ts, pid, bid, task, model, plat, ti, to, c, st in rows:
        t = _tok(ti, to)
        hours[ts.hour][0] += t
        hours[ts.hour][1] += float(c or 0)
        for k, v in (("task", task), ("model", model), ("platform", plat)):
            by[k][v][0] += t
            by[k][v][1] += float(c or 0)
        by["build"][bid][0] += t
        by["build"][bid][1] += float(c or 0)
        by["build"][bid][2] += 1
        by["person"][pid] += t
        errors += st != "ok"
    total = sum(h[0] for h in hours)
    cost = sum(h[1] for h in hours)

    def top(k, n=6):
        return [{"name": key or "other", "tokens": v[0], "cost": round(v[1], 4), "share": round(100 * v[0] / total) if total else 0}
                for key, v in sorted(by[k].items(), key=lambda kv: -kv[1][0])[:n]]

    # projects: usage attributed to a project, plus that day's runs, versions and publishes
    bids = {b for b in by["build"] if b}
    runs = db.execute(select(Run.build_id, Run.status, Run.started_at, Run.person_id).join(Person, Person.id == Run.person_id)
                      .where(Person.department_id == d.id, Run.started_at >= t0, Run.started_at < t1)).all()
    versions = db.execute(select(BuildVersion.build_id, BuildVersion.version, BuildVersion.note, BuildVersion.created_at)
                          .join(Build, Build.id == BuildVersion.build_id).where(Build.department_id == d.id, BuildVersion.created_at >= t0,
                                                                                BuildVersion.created_at < t1)).all()
    bids |= {r[0] for r in runs} | {v[0] for v in versions}
    builds = {b.id: b for b in db.scalars(select(Build).where(Build.id.in_(bids)))} if bids else {}
    names = {p.id: p.name for p in db.scalars(select(Person).where(Person.id.in_({b.owner_id for b in builds.values() if b.owner_id})))}
    projects = []
    for bid in bids:
        p = _project(pr, builds.get(bid), names)
        u = by["build"].get(bid, [0, 0.0, 0])
        r = [x for x in runs if x[0] == bid]
        p.update({"tokens": u[0], "cost": round(u[1], 4), "share": round(100 * u[0] / total) if total else 0, "runs": len(r),
                  "runs_ok": sum(1 for x in r if x[1] == "ok"), "versions": [{"version": v[1], "note": v[2][:160], "at": v[3].isoformat()}
                                                                         for v in versions if v[0] == bid] if p["open"] else []})
        projects.append(p)
    projects.sort(key=lambda p: -p["tokens"])
    direct = by["build"].get(None, [0, 0.0, 0])

    # what came of it: outcomes that day, and the two days after (results often land later)
    outs = list(db.scalars(select(Outcome).where(Outcome.department_id == d.id, Outcome.ts >= t0 - timedelta(days=1),
                                                Outcome.ts < t1 + timedelta(days=2)).order_by(Outcome.ts)))
    value_day = sum(o.value_usd for o in outs if t0 <= o.ts < t1)
    value_window = sum(o.value_usd for o in outs)
    can_name = pr.can_name_individuals(d)
    pnames = {p.id: p.name for p in db.scalars(select(Person).where(Person.id.in_([k for k in by["person"] if k])))} if can_name else {}
    people = [{"name": pnames.get(pid, "Someone") if can_name else f"Person {i + 1}", "tokens": t,
               "share": round(100 * t / total) if total else 0}
              for i, (pid, t) in enumerate(sorted(by["person"].items(), key=lambda kv: -kv[1])[:5])]
    avg = db.scalar(select(func.sum(U.input_tokens + U.output_tokens)).where(U.department_id == d.id, U.ts >= t0 - timedelta(days=30), U.ts < t0))
    avg = (avg or 0) / 30
    ok_runs = sum(1 for r in runs if r[1] == "ok")
    signals = []
    if value_day:
        signals.append(f"${value_day:,.0f} of value logged that day")
    elif value_window:
        signals.append(f"${value_window:,.0f} of value logged within a day or two")
    if ok_runs:
        signals.append(f"{ok_runs} successful project run{'s' if ok_runs != 1 else ''}")
    if versions:
        signals.append(f"{len(versions)} project version{'s' if len(versions) != 1 else ''} saved")
    worry = []
    if errors:
        worry.append(f"{errors} failed call{'s' if errors != 1 else ''}")
    if runs and ok_runs < len(runs):
        worry.append(f"{len(runs) - ok_runs} failed run{'s' if len(runs) - ok_runs != 1 else ''}")
    if direct[0] and total and direct[0] / total > 0.8 and not value_window:
        worry.append("most tokens were direct chat or API calls with no project or logged result")
    verdict = ("productive" if signals and (value_window >= cost or ok_runs or versions) else
               "unclear" if not signals and total else "quiet" if not total else "mixed")
    return {"day": dy.isoformat(), "department": d.name, "tokens": total, "cost": round(cost, 4), "calls": len(rows),
            "vs_avg": round(total / avg, 1) if avg else None, "hours": [{"hour": h, "tokens": v[0]} for h, v in enumerate(hours)],
            "run_hours": sorted({r[2].hour for r in runs}), "by_task": top("task"), "by_model": top("model", 5), "by_platform": top("platform", 5),
            "projects": projects[:12], "direct": {"tokens": direct[0], "cost": round(direct[1], 4),
                                                  "share": round(100 * direct[0] / total) if total else 0},
            "outcomes": [{"at": o.ts.isoformat(), "kind": o.kind, "quantity": o.quantity, "value": o.value_usd, "source": o.source,
                          "note": o.note[:160], "same_day": t0 <= o.ts < t1} for o in outs],
            "value_day": round(value_day, 2), "value_window": round(value_window, 2), "people": people, "named": can_name,
            "verdict": verdict, "signals": signals, "worries": worry}
