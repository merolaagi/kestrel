"""Agent lab API (after DNN's Agent lab, running on Kestrel's governed engine): the shelf of ready-made agents,
Safety, Code (Python and LangGraph), approvals and forks (Timeline), datasets, studies with judges, release
gates, and the Monitor."""
from __future__ import annotations

import asyncio
import copy
import re
import statistics
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from . import settings_store as S
from .auth import Principal, audit, current
from .db import SessionLocal, get_db
from .engine import codegen, llm, safety, shelf
from .engine.runner import (Execution, GraphError, Paused, fork_plan, resume_run, run_build, start_run, task_for,
                            new_run, _spawn)
from .models import Build, BuildVersion, EvalCase, Person, Run, Study, utcnow
from .services import governance as G
from .studio_api import _build, can_edit

api = APIRouter(prefix="/api")


# ------------------------------------------------------------------ shelf
@api.get("/shelf")
def get_shelf(pr: Principal = Depends(current)):
    return {"agents": shelf.listing()}


# ------------------------------------------------------------------ safety and code (for the canvas as it is now, saved or not)
class GraphIn(BaseModel):
    graph: dict
    target: str = Field("python", pattern="^(python|langgraph)$")
    name: str = Field("Agent", max_length=120)


@api.post("/lab/safety")
def lab_safety(body: GraphIn, pr: Principal = Depends(current)):
    return safety.analyze(body.graph)


class MathsIn(BaseModel):
    graph: dict
    node: str | None = None


@api.post("/lab/maths")
def lab_maths(body: MathsIn, pr: Principal = Depends(current)):
    from .engine import maths
    return maths.explain(body.graph, body.node)


@api.post("/lab/convert")
def lab_convert(body: GraphIn, pr: Principal = Depends(current)):
    """A flow design redrawn as a LangGraph-style state machine: tool loops and revise loops on the board."""
    from .engine.graphkit import convert
    from .engine.runner import validate
    if body.graph.get("mode") == "graph":
        raise HTTPException(400, "This design is already in graph mode")
    g = convert(body.graph)
    return {"graph": g, "problems": validate(g)}


@api.post("/lab/code")
def lab_code(body: GraphIn, pr: Principal = Depends(current)):
    return codegen.generate(body.graph, body.target, name=body.name, url=S.get("public_url") or "https://your-kestrel",
                            model=S.get("default_chat_model") or "")


@api.get("/builds/{bid}/code")
def download_code(bid: int, target: str = Query("python", pattern="^(python|langgraph)$"), pr: Principal = Depends(current),
                  db: DB = Depends(get_db)):
    b = _build(db, pr, bid)
    r = codegen.generate(b.graph or {}, target, name=b.name, desc=b.description, url=S.get("public_url") or "https://your-kestrel",
                         model=S.get("default_chat_model") or "")
    return Response(r["code"], media_type="text/x-python", headers={"Content-Disposition": f'attachment; filename="{r["filename"]}"'})


def publish_checks(db: DB, b: Build) -> None:
    """Refuse a publish that Safety blocks, or that does worse than the release gate allows."""
    s = safety.analyze(b.graph or {})
    if s["blocking"]:
        raise HTTPException(422, "Safety blocks publishing: " + "; ".join(f["title"] for f in s["findings"] if f["level"] == "block"))
    g = b.gate or {}
    if g.get("on"):
        st = db.scalar(select(Study).where(Study.build_id == b.id, Study.kind == "single", Study.status == "done",
                                           Study.version == b.version).order_by(Study.id.desc()))
        if st is None:
            raise HTTPException(409, {"message": f"The release gate needs a study of v{b.version} first. Run one on the Study tab.", "gate": True})
        need = max(float(g.get("min_score") or 0), float(g.get("baseline") or 0))
        if (st.score or 0) + 1e-9 < need:
            raise HTTPException(409, {"message": f"v{b.version} scored {st.score:.0%}; the gate needs {need:.0%}"
                                                 f"{' (the last published version scored that)' if g.get('baseline', 0) >= g.get('min_score', 0) else ''}.",
                                      "gate": True})
        b.gate = {**g, "baseline": max(float(g.get("baseline") or 0), st.score or 0)}


# ------------------------------------------------------------------ approvals and forks (Timeline)
def _run(db: DB, pr: Principal, rid: int) -> Run:
    r = db.get(Run, rid)
    if r is None or (not pr.is_owner and r.company_id != pr.person.company_id) or (pr.role == "member" and r.person_id != pr.id):
        raise HTTPException(404, "Run not found")
    return r


class ApproveIn(BaseModel):
    approve: bool
    note: str = Field("", max_length=1000)


@api.post("/runs/{rid}/approve")
async def approve(rid: int, body: ApproveIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    r = _run(db, pr, rid)
    b = db.get(Build, r.build_id) if r.build_id else None
    if b is None or not (can_edit(pr, b) or r.person_id == pr.id):
        raise HTTPException(403, "Only the person who ran it, or someone who can edit the agent, can approve")
    if r.status != "waiting":
        raise HTTPException(409, "This run is not waiting for approval")
    audit(db, pr, "run.approve" if body.approve else "run.decline", "run", r.id, {"note": body.note[:200]}, company_id=r.company_id)
    db.commit()
    person = db.get(Person, pr.id)
    db.expunge(person)
    if body.approve:
        _spawn(resume_run(rid, person, True, body.note))
        return {"id": rid, "status": "running"}
    out = await resume_run(rid, person, False, body.note)
    return {"id": out.id, "status": out.status}


class ForkIn(BaseModel):
    node: str
    index: int | None = None
    output: str | None = Field(None, max_length=50000)
    design: str = Field("original", pattern="^(original|current)$")


@api.post("/runs/{rid}/fork")
async def fork(rid: int, body: ForkIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    r = _run(db, pr, rid)
    b = _build(db, pr, r.build_id) if r.build_id else None
    if b is None:
        raise HTTPException(404, "Its agent is gone")
    graph = (r.graph or b.graph) if body.design == "original" else b.graph
    try:
        preset, active = fork_plan(r, body.node, body.output, graph or {}, body.index)
    except GraphError as e:
        raise HTTPException(400, str(e))
    person = db.get(Person, pr.id)
    db.expunge(person)
    nr = new_run(b.id, person, r.input, "fork", graph=graph, forked_from=r.id)
    _spawn(run_build(b.id, person, r.input, "fork", run_id=nr.id, graph=graph, preset=preset, preset_active=active,
                     approved=(r.state or {}).get("approved") or []))
    return {"id": nr.id, "status": "running", "kept": len(preset)}


# ------------------------------------------------------------------ datasets
class CaseIn(BaseModel):
    dataset: str = Field("default", min_length=1, max_length=80)
    name: str = Field("", max_length=160)
    input: str = Field(min_length=1, max_length=20000)
    expect: str = Field("", max_length=4000)
    judge: str = Field("", max_length=4000)
    label: str = Field("good", pattern="^(good|bad)$")
    reference: str = Field("", max_length=20000)


def _case_out(c: EvalCase) -> dict:
    return {"id": c.id, "dataset": c.dataset, "name": c.name, "input": c.input, "expect": c.expect, "judge": c.judge,
            "label": c.label, "reference": c.reference, "at": c.created_at.isoformat()}


@api.get("/builds/{bid}/cases")
def list_cases(bid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    _build(db, pr, bid)
    rows = list(db.scalars(select(EvalCase).where(EvalCase.build_id == bid).order_by(EvalCase.dataset, EvalCase.id)))
    return {"cases": [_case_out(c) for c in rows], "datasets": sorted({c.dataset for c in rows}) or ["default"]}


@api.post("/builds/{bid}/cases")
def add_case(bid: int, body: CaseIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    c = EvalCase(build_id=b.id, created_by=pr.id, **{k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump().items()})
    c.name = c.name or c.input[:60]
    db.add(c)
    db.commit()
    return _case_out(c)


@api.delete("/cases/{cid}")
def del_case(cid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    c = db.get(EvalCase, cid)
    if c is None:
        raise HTTPException(404, "Case not found")
    _build(db, pr, c.build_id, edit=True)
    db.delete(c)
    db.commit()
    return {"ok": True}


class SaveCaseIn(BaseModel):
    dataset: str = Field("default", min_length=1, max_length=80)
    label: str = Field("good", pattern="^(good|bad)$")
    judge: str = Field("", max_length=4000)


@api.post("/runs/{rid}/save_case")
def save_case(rid: int, body: SaveCaseIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    r = _run(db, pr, rid)
    b = _build(db, pr, r.build_id, edit=True)
    judge = body.judge or ("Matches the reference answer in substance: same facts, same conclusion." if body.label == "good"
                           else "Does not repeat the mistakes in the bad example.")
    c = EvalCase(build_id=b.id, dataset=body.dataset, name=r.input[:60], input=r.input, judge=judge, label=body.label,
                 reference=r.output[:20000], created_by=pr.id)
    db.add(c)
    db.commit()
    return _case_out(c)


# ------------------------------------------------------------------ studies: run a dataset, grade it, compare A and B
def _overlap(a: str, b: str) -> float:
    wa, wb = set(re.findall(r"[a-z0-9]{4,}", a.lower())), set(re.findall(r"[a-z0-9]{4,}", b.lower()))
    return len(wa & wb) / max(1, len(wb))


async def _judge(person: Person, case: EvalCase, answer: str) -> tuple[bool, str]:
    checks, notes = [], []
    low = answer.lower()
    for phrase in [x.strip() for x in case.expect.splitlines() if x.strip()]:
        ok = phrase.lower() in low
        checks.append(ok)
        if not ok:
            notes.append(f"missing “{phrase}”")
    crit = case.judge.strip()
    if case.reference and not crit:
        crit = "Matches the reference answer in substance." if case.label == "good" else "Does not repeat the bad example's mistakes."
    if crit:
        model = G.pick_model(None, "architect_model")
        ref = (f"\n\nReference answer (good):\n{case.reference[:4000]}" if case.label == "good" and case.reference else
               f"\n\nBad example to avoid:\n{case.reference[:4000]}" if case.reference else "")
        if llm.is_simulated(model):
            if not answer.strip() or answer.startswith("Error"):
                ok, why = False, "no answer"
            elif case.reference and case.label == "good":
                ok, why = _overlap(answer, case.reference) >= 0.3, "compared with the reference"
            elif case.reference:
                ok, why = answer.strip() != case.reference.strip(), "different from the bad example"
            else:
                ok, why = True, "answered"
        else:
            r = await llm.chat(person, model, "You are a strict grader. Reply with PASS or FAIL, then one short reason.",
                               [{"role": "user", "content": f"Criteria: {crit}{ref}\n\nTask:\n{case.input[:4000]}\n\nAnswer to grade:\n{answer[:8000]}"}],
                               task="analysis", platform="study")
            ok, why = r.text.strip().upper().startswith("PASS"), r.text.strip()[:300]
        checks.append(ok)
        if not ok:
            notes.append(why)
    return (all(checks) if checks else bool(answer.strip())), "; ".join(notes) or "passed"


async def _pairwise(person: Person, case: EvalCase, a: str, b: str) -> str:
    model = G.pick_model(None, "architect_model")
    if llm.is_simulated(model):
        return "tie"
    r = await llm.chat(person, model, "Compare two answers to the same task. Reply with exactly A, B or TIE.",
                       [{"role": "user", "content": f"Task:\n{case.input[:4000]}\n\nCriteria: {case.judge or 'helpful, correct, complete'}\n\n"
                                                    f"Answer A:\n{a[:6000]}\n\nAnswer B:\n{b[:6000]}"}], task="analysis", platform="study")
    t = r.text.strip().upper()
    return "a" if t.startswith("A") else "b" if t.startswith("B") else "tie"


async def _answer(person: Person, b: Build, graph: dict, text: str) -> tuple[str, int, float]:
    ex = Execution(person, b.company_id, [], build_id=b.id)
    approvals = [n["id"] for n in graph.get("nodes") or [] if n["type"] == "approval"]  # studies never stop for a person
    tok = G.CURRENT_BUILD.set(b.id)
    try:
        out, _ = await ex.run(graph, text, task_for(b), approved=approvals)
    except (GraphError, G.Blocked) as e:
        out = f"Error: {getattr(e, 'message', str(e))}"
    except Paused:
        out = "Error: paused"
    finally:
        G.CURRENT_BUILD.reset(tok)
    return out, ex.tin + ex.tout, ex.cost


async def run_study(study_id: int, person: Person) -> None:
    with SessionLocal() as db:
        st = db.get(Study, study_id)
        b = db.get(Build, st.build_id)
        db.expunge(b)
        cases = list(db.scalars(select(EvalCase).where(EvalCase.build_id == b.id, EvalCase.dataset == st.dataset)))
        for c in cases:
            db.expunge(c)
        v = st.variant or {}
        ga = _design(db, b, v.get("a") or {})
        gb = _design(db, b, v.get("b") or {}) if st.kind == "ab" else None
    results, sa, sb, wins = [], [], [], defaultdict(int)
    try:
        for c in cases:
            row = {"case": c.id, "name": c.name, "dataset": c.dataset}
            out_a, ta, ca = await _answer(person, b, ga, c.input)
            ok_a, why_a = await _judge(person, c, out_a)
            row.update({"a": out_a[:4000], "a_pass": ok_a, "a_why": why_a, "a_tokens": ta, "a_cost": round(ca, 5)})
            sa.append(ok_a)
            if gb is not None:
                out_b, tb, cb = await _answer(person, b, gb, c.input)
                ok_b, why_b = await _judge(person, c, out_b)
                row.update({"b": out_b[:4000], "b_pass": ok_b, "b_why": why_b, "b_tokens": tb, "b_cost": round(cb, 5)})
                sb.append(ok_b)
                pref = "a" if ok_a and not ok_b else "b" if ok_b and not ok_a else await _pairwise(person, c, out_a, out_b)
                row["preferred"] = pref
                wins[pref] += 1
            results.append(row)
            with SessionLocal() as db:
                s2 = db.get(Study, study_id)
                s2.results = list(results)
                db.commit()
        status = "done"
    except Exception as e:  # noqa: BLE001
        status = "error"
        results.append({"error": f"{type(e).__name__}: {e}"})
    with SessionLocal() as db:
        s2 = db.get(Study, study_id)
        s2.results, s2.status, s2.finished_at = results, status, utcnow()
        s2.score = round(sum(sa) / len(sa), 3) if sa else None
        s2.score_b = round(sum(sb) / len(sb), 3) if sb else None
        if st.kind == "ab":
            s2.summary = f"A passed {sum(sa)}/{len(sa)}, B passed {sum(sb)}/{len(sb)}. Preferred: A {wins['a']}, B {wins['b']}, ties {wins['tie']}."
        else:
            s2.summary = f"Passed {sum(sa)} of {len(sa)} cases."
        db.commit()


def _design(db: DB, b: Build, spec: dict) -> dict:
    """What a side of a study runs: the saved design, an older version, or the saved design with one model's prompt swapped."""
    g = copy.deepcopy(b.graph or {})
    if spec.get("version") and int(spec["version"]) != b.version:
        v = db.scalar(select(BuildVersion).where(BuildVersion.build_id == b.id, BuildVersion.version == int(spec["version"])))
        if v is None:
            raise HTTPException(400, f"Version {spec['version']} not found")
        g = copy.deepcopy(v.graph or {})
    if spec.get("node") and spec.get("system") is not None:
        n = next((x for x in g.get("nodes") or [] if x["id"] == spec["node"]), None)
        if n is None or n["type"] not in ("llm", "prompt"):
            raise HTTPException(400, "Pick a Model or System prompt block to vary")
        n.setdefault("config", {})["system" if n["type"] == "llm" else "text"] = spec["system"]
    return g


class StudyIn(BaseModel):
    dataset: str = Field("default", max_length=80)
    kind: str = Field("single", pattern="^(single|ab)$")
    a: dict = {}
    b: dict = {}


@api.post("/builds/{bid}/studies")
async def start_study(bid: int, body: StudyIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    n = db.scalar(select(func.count(EvalCase.id)).where(EvalCase.build_id == b.id, EvalCase.dataset == body.dataset)) or 0
    if not n:
        raise HTTPException(400, f"The dataset '{body.dataset}' has no cases yet")
    if n > 50:
        raise HTTPException(400, "Studies run at most 50 cases at a time")
    _design(db, b, body.a)
    if body.kind == "ab":
        if not body.b:
            raise HTTPException(400, "Say what B is: another version, or a different prompt for one model")
        _design(db, b, body.b)
    st = Study(build_id=b.id, dataset=body.dataset, kind=body.kind, variant={"a": body.a, "b": body.b if body.kind == "ab" else {}},
               version=b.version, created_by=pr.id, results=[])
    db.add(st)
    db.commit()
    person = db.get(Person, pr.id)
    db.expunge(person)
    _spawn(run_study(st.id, person))
    return {"id": st.id, "status": "running", "cases": n}


def _study_out(s: Study, full: bool = False) -> dict:
    d = {"id": s.id, "dataset": s.dataset, "kind": s.kind, "variant": s.variant, "version": s.version, "status": s.status,
         "score": s.score, "score_b": s.score_b, "summary": s.summary, "at": s.created_at.isoformat(), "done": len(s.results or [])}
    if full:
        d["results"] = s.results
    return d


@api.get("/builds/{bid}/studies")
def list_studies(bid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid)
    return {"studies": [_study_out(s) for s in db.scalars(select(Study).where(Study.build_id == bid).order_by(Study.id.desc()).limit(30))],
            "gate": b.gate or {"on": False, "min_score": 0.8}, "version": b.version}


@api.get("/studies/{sid}")
def get_study(sid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    s = db.get(Study, sid)
    if s is None:
        raise HTTPException(404, "Study not found")
    _build(db, pr, s.build_id)
    return _study_out(s, True)


class GateIn(BaseModel):
    on: bool
    min_score: float = Field(0.8, ge=0, le=1)


@api.put("/builds/{bid}/gate")
def set_gate(bid: int, body: GateIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    b.gate = {**(b.gate or {}), "on": body.on, "min_score": body.min_score}
    audit(db, pr, "build.gate", "build", b.id, b.gate, company_id=b.company_id)
    db.commit()
    return b.gate


# ------------------------------------------------------------------ monitor
class MonitorIn(BaseModel):
    error_pct: float | None = Field(None, ge=0, le=100)
    p99_ms: int | None = Field(None, ge=0)
    cost_day: float | None = Field(None, ge=0)


@api.put("/builds/{bid}/monitor")
def set_monitor(bid: int, body: MonitorIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid, edit=True)
    b.monitor = body.model_dump()
    db.commit()
    return b.monitor


def _pct(xs: list, q: float):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


@api.get("/builds/{bid}/monitor")
def monitor(bid: int, days: int = Query(30, ge=1, le=180), pr: Principal = Depends(current), db: DB = Depends(get_db)):
    b = _build(db, pr, bid)
    since = utcnow() - timedelta(days=days - 1)
    rows = db.execute(select(Run.started_at, Run.finished_at, Run.status, Run.input_tokens, Run.output_tokens, Run.cost_usd, Run.state)
                      .where(Run.build_id == b.id, Run.started_at >= since.replace(hour=0, minute=0, second=0, microsecond=0))).all()
    by = defaultdict(lambda: {"runs": 0, "errors": 0, "lat": [], "tokens": 0, "cost": 0.0})
    for st, fin, status, ti, to, c, state in rows:
        d = by[st.date().isoformat()]
        d["runs"] += 1
        d["errors"] += status in ("error", "blocked")
        if fin:
            d["lat"].append(max(0.0, (fin - st).total_seconds() - float((state or {}).get("waited_s") or 0)) * 1000)  # not time spent waiting for a person
        d["tokens"] += (ti or 0) + (to or 0)
        d["cost"] += c or 0
    th = b.monitor or {}
    series, alerts = [], []
    for i in range(days):
        day = (since + timedelta(days=i)).date().isoformat()
        d = by.get(day, {"runs": 0, "errors": 0, "lat": [], "tokens": 0, "cost": 0.0})
        row = {"day": day, "runs": d["runs"], "errors": d["errors"], "error_pct": round(100 * d["errors"] / d["runs"], 1) if d["runs"] else 0,
               "p50_ms": _pct(d["lat"], 0.5), "p99_ms": _pct(d["lat"], 0.99), "tokens": d["tokens"], "cost": round(d["cost"], 4)}
        series.append(row)
        if d["runs"]:
            if th.get("error_pct") is not None and row["error_pct"] > th["error_pct"]:
                alerts.append({"day": day, "what": f"errors {row['error_pct']}% > {th['error_pct']}%"})
            if th.get("p99_ms") and row["p99_ms"] and row["p99_ms"] > th["p99_ms"]:
                alerts.append({"day": day, "what": f"p99 latency {row['p99_ms'] / 1000:.1f}s > {th['p99_ms'] / 1000:.1f}s"})
            if th.get("cost_day") is not None and row["cost"] > th["cost_day"]:
                alerts.append({"day": day, "what": f"cost ${row['cost']:.2f} > ${th['cost_day']:.2f}"})
    allat = [x for d in by.values() for x in d["lat"]]
    tot = sum(d["runs"] for d in by.values())
    # physiology: how token use grows with the number of model calls, predicted vs measured
    last = db.scalar(select(Run).where(Run.build_id == b.id, Run.status == "ok").order_by(Run.id.desc()))
    physio = None
    if last and last.steps:
        calls = [s for s in last.steps if s.get("tokens")]
        physio = {"run_id": last.id, "calls": [{"label": s.get("label"), "tokens": s.get("tokens")} for s in calls][:40],
                  "most_calls": safety.most_calls(b.graph or {})}
    return {"days": days, "series": series, "alerts": alerts, "thresholds": th,
            "totals": {"runs": tot, "errors": sum(d["errors"] for d in by.values()), "p50_ms": _pct(allat, .5), "p99_ms": _pct(allat, .99),
                       "tokens": sum(d["tokens"] for d in by.values()), "cost": round(sum(d["cost"] for d in by.values()), 4)},
            "physiology": physio}
