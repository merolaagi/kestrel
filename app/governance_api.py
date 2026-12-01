"""v2.1 governance API: vendor connectors, shadow AI, compliance, FinOps, two-factor sign-in."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from . import connectors as CN
from . import finops, sentinels, shadow, totp
from . import settings_store as S
from .auth import Principal, audit, client_ip, current
from .db import get_db
from .models import (ComplianceEvent, Connector, Department, IngestToken, Person, Policy, SanctionedTool, ShadowHit,
                     UsageEvent, utcnow)
from .security import new_api_key, token_hash, verify_password

api = APIRouter(prefix="/api")
public = APIRouter()
ADMINS = ("owner", "company_admin")


def _admin_company(pr: Principal, company_id: int | None = None) -> int:
    if pr.role not in ADMINS:
        raise HTTPException(403, "Company admins only")
    cid = (company_id or pr.scope_company) if pr.is_owner else pr.person.company_id
    if not cid:
        raise HTTPException(400, "Pick a company in the company menu at the top first")
    return cid


# ------------------------------------------------------------------ connectors
class ConnectorIn(BaseModel):
    vendor: str = Field(pattern="^(openai|anthropic)$")
    name: str = Field("", max_length=120)
    admin_key: str = Field(min_length=10, max_length=500)
    company_id: int | None = None


@api.get("/connectors")
def list_connectors(company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr, company_id)
    return [{"id": c.id, "vendor": c.vendor, "name": c.name or CN.VENDORS[c.vendor], "enabled": c.enabled,
             "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None, "last_status": c.last_status,
             "key_map": c.key_map or {}, "discovered": c.discovered or {}, "rows": CN.total_rows(db, c)}
            for c in db.scalars(select(Connector).where(Connector.company_id == cid).order_by(Connector.id))]


@api.post("/connectors")
async def add_connector(body: ConnectorIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr, body.company_id)
    c = Connector(company_id=cid, vendor=body.vendor, name=body.name, admin_key=S.seal(body.admin_key.strip()), created_by=pr.id)
    db.add(c)
    db.flush()
    audit(db, pr, "connector.add", "connector", c.id, {"vendor": c.vendor}, ip=client_ip(request), company_id=cid)
    db.commit()
    status = await CN.sync(db, c)
    return {"id": c.id, "status": status}


class ConnectorPatch(BaseModel):
    key_map: dict | None = None
    enabled: bool | None = None
    admin_key: str | None = Field(None, max_length=500)


def _connector(db: DB, pr: Principal, cid_: int) -> Connector:
    c = db.get(Connector, cid_)
    if c is None or (not pr.is_owner and c.company_id != pr.person.company_id) or pr.role not in ADMINS:
        raise HTTPException(404, "Connector not found")
    return c


@api.put("/connectors/{xid}")
def patch_connector(xid: int, body: ConnectorPatch, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    c = _connector(db, pr, xid)
    if body.key_map is not None:
        depts = {d.id for d in db.scalars(select(Department).where(Department.company_id == c.company_id))}
        clean = {}
        for k, v in body.key_map.items():
            if v in (None, "", 0):
                continue
            if int(v) not in depts:
                raise HTTPException(400, "Map ids to departments of this company")
            clean[str(k)[:120]] = int(v)
        c.key_map = clean
    if body.enabled is not None:
        c.enabled = body.enabled
    if body.admin_key:
        c.admin_key = S.seal(body.admin_key.strip())
    db.commit()
    return {"ok": True}


@api.post("/connectors/{xid}/sync")
async def sync_connector(xid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    return {"status": await CN.sync(db, _connector(db, pr, xid))}


@api.delete("/connectors/{xid}")
def del_connector(xid: int, request: Request, keep_usage: bool = True, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    c = _connector(db, pr, xid)
    if not keep_usage:
        db.execute(UsageEvent.__table__.delete().where(UsageEvent.request_id.like(f"connector:{c.id}:%")))
    audit(db, pr, "connector.delete", "connector", c.id, {"keep_usage": keep_usage}, ip=client_ip(request), company_id=c.company_id)
    db.delete(c)
    db.commit()
    return {"ok": True}


async def sync_all_due() -> int:
    from .db import SessionLocal
    n = 0
    with SessionLocal() as db:
        due = [c.id for c in db.scalars(select(Connector).where(Connector.enabled.is_(True)))
               if not c.last_synced_at or c.last_synced_at < utcnow() - timedelta(hours=20)]
    for cid in due:
        with SessionLocal() as db:
            c = db.get(Connector, cid)
            await CN.sync(db, c, days=3 if c.last_synced_at else 31)
            n += 1
    return n


# ------------------------------------------------------------------ shadow AI
@api.get("/shadow")
def shadow_view(days: int = 30, company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr, company_id)
    since = (utcnow() - timedelta(days=max(1, min(days, 365)))).strftime("%Y-%m-%d")
    tools = shadow.summary(db, cid, since)
    status = {t.tool: t.status for t in db.scalars(select(SanctionedTool).where(SanctionedTool.company_id == cid))}
    for t in tools:
        t["status"] = status.get(t["tool"], "unreviewed")
        top = db.execute(select(ShadowHit.client, func.sum(ShadowHit.hits)).where(
            ShadowHit.company_id == cid, ShadowHit.tool == t["tool"], ShadowHit.day >= since)
            .group_by(ShadowHit.client).order_by(func.sum(ShadowHit.hits).desc()).limit(5)).all()
        t["top_clients"] = [{"client": c, "hits": int(h)} for c, h in top]
    per = {}
    for d, tool, h in db.execute(select(ShadowHit.day, ShadowHit.tool, func.sum(ShadowHit.hits)).where(
            ShadowHit.company_id == cid, ShadowHit.day >= since).group_by(ShadowHit.day, ShadowHit.tool)):
        x = per.setdefault(d, {"day": d, "hits": 0, "tools": {}})
        x["hits"] += int(h)
        x["tools"][tool] = int(h)
    daily = [per[d] for d in sorted(per)]
    return {"tools": sorted(tools, key=lambda t: -t["hits"]), "daily": daily, "known_tools": len(set(shadow.AI_DOMAINS.values()))}


@api.post("/shadow/upload")
async def shadow_upload(request: Request, company_id: int | None = None, file: UploadFile = File(...), pr: Principal = Depends(current),
                        db: DB = Depends(get_db)):
    cid = _admin_company(pr, company_id)
    raw = await file.read()
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(413, "Log larger than 50 MB; split it or use the push endpoint")
    r = shadow.ingest(db, cid, raw.decode("utf-8", errors="replace"), "upload", utcnow())
    audit(db, pr, "shadow.upload", "company", cid, {"file": file.filename, **r}, ip=client_ip(request), company_id=cid)
    db.commit()
    return r


class SanctionIn(BaseModel):
    tool: str = Field(min_length=1, max_length=80)
    status: str = Field(pattern="^(sanctioned|blocked|unreviewed)$")
    note: str = Field("", max_length=300)


@api.post("/shadow/sanction")
def sanction(body: SanctionIn, request: Request, company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr, company_id)
    t = db.scalar(select(SanctionedTool).where(SanctionedTool.company_id == cid, SanctionedTool.tool == body.tool))
    if body.status == "unreviewed":
        if t:
            db.delete(t)
    elif t is None:
        db.add(SanctionedTool(company_id=cid, tool=body.tool, status=body.status, note=body.note))
    else:
        t.status, t.note = body.status, body.note
    audit(db, pr, "shadow.sanction", "tool", body.tool, {"status": body.status}, ip=client_ip(request), company_id=cid)
    db.commit()
    return {"ok": True}


@api.get("/shadow/tokens")
def ingest_tokens(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr)
    return [{"id": t.id, "prefix": t.prefix, "created_at": t.created_at.isoformat(), "revoked": t.revoked_at is not None,
             "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None}
            for t in db.scalars(select(IngestToken).where(IngestToken.company_id == cid).order_by(IngestToken.id.desc()))]


@api.post("/shadow/tokens")
def new_ingest_token(request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr)
    full, prefix, h = new_api_key()
    full = "ksi_" + full[4:]
    db.add(IngestToken(company_id=cid, token_hash=token_hash(full), prefix=full[:11]))
    audit(db, pr, "shadow.token_create", "company", cid, ip=client_ip(request), company_id=cid)
    db.commit()
    return {"token": full}


@api.delete("/shadow/tokens/{tid}")
def revoke_ingest_token(tid: int, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    cid = _admin_company(pr)
    t = db.get(IngestToken, tid)
    if t is None or t.company_id != cid:
        raise HTTPException(404, "Not found")
    t.revoked_at = utcnow()
    db.commit()
    return {"ok": True}


@public.post("/ingest/shadow", include_in_schema=False)
async def ingest_push(request: Request, db: DB = Depends(get_db)):
    from .ratelimit import backend
    tok = request.headers.get("x-kestrel-ingest-token", "")
    t = db.scalar(select(IngestToken).where(IngestToken.token_hash == token_hash(tok))) if tok.startswith("ksi_") else None
    if t is None or t.revoked_at is not None:
        raise HTTPException(401, "Bad ingest token")
    ok, retry = backend.hit(f"ingest:{t.id}", 120, 60)
    if not ok:
        raise HTTPException(429, "Slow down")
    raw = await request.body()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(413, "Send at most 10 MB per request")
    t.last_used_at = utcnow()
    r = shadow.ingest(db, t.company_id, raw.decode("utf-8", errors="replace"), "push", utcnow())
    return r


# ------------------------------------------------------------------ compliance
@api.get("/compliance")
def compliance_view(days: int = 30, company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role not in ("owner", "company_admin", "analyst"):
        raise HTTPException(403, "Admins and analysts only")
    cid = (company_id or pr.scope_company) if pr.is_owner else pr.person.company_id
    since = utcnow() - timedelta(days=max(1, min(days, 365)))
    q = select(ComplianceEvent).where(ComplianceEvent.ts >= since)
    if cid:
        q = q.where(ComplianceEvent.company_id == cid)
    rows = list(db.scalars(q.order_by(ComplianceEvent.id.desc()).limit(5000)))
    depts = {d.id: d.name for d in db.scalars(select(Department))}
    kinds, by_dept, by_action = {}, {}, {}
    for e in rows:
        for k, v in (e.kinds or {}).items():
            kinds[k] = kinds.get(k, 0) + v
        dn = depts.get(e.department_id, "No department")
        by_dept[dn] = by_dept.get(dn, 0) + 1
        by_action[e.action] = by_action.get(e.action, 0) + 1
    pol = db.scalar(select(Policy).where(Policy.company_id == cid)) if cid else None
    return {"mode": pol.pii_mode if pol else "log", "total": len(rows), "kinds": kinds, "by_department": by_dept, "by_action": by_action,
            "recent": [{"ts": e.ts.isoformat(), "department": depts.get(e.department_id, ""), "department_id": e.department_id, "platform": e.platform, "model": e.model,
                        "kinds": e.kinds, "action": e.action} for e in rows[:100]]}


# ------------------------------------------------------------------ FinOps
@api.get("/finops")
def finops_view(days: int = 30, company_id: int | None = None, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role == "member":
        raise HTTPException(403, "Members see their own usage only")
    cid = company_id if (company_id and pr.can_see_company(company_id)) else pr.company_filter()
    since = utcnow() - timedelta(days=max(1, min(days, 365)))
    q = select(UsageEvent.routed_from, UsageEvent.model, func.count(UsageEvent.id)).where(
        UsageEvent.ts >= since, UsageEvent.routed_from != "").group_by(UsageEvent.routed_from, UsageEvent.model)
    if cid:
        q = q.where(UsageEvent.company_id == cid)
    pol = db.scalar(select(Policy).where(Policy.company_id == cid)) if cid else None
    return {**finops.savings(db, cid, days), "auto_route": bool(pol and pol.auto_route),
            "routes": [{"from": f, "to": t, "calls": n} for f, t, n in db.execute(q)]}


@api.post("/agents/sweep")
async def sweep(request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    """Run the governance swarm now: Scout, FinOps, Compliance, Lookout."""
    if pr.role not in ADMINS:
        raise HTTPException(403, "Admins only")
    from .agents import scout
    from .main import post_new_findings
    start = utcnow()
    out = {a.agent: a.summary for a in (scout.run(db, pr.id), finops.run(db, pr.id), sentinels.run_compliance(db, pr.id),
                                        sentinels.run_lookout(db, pr.id))}
    await post_new_findings(start)
    return out


# ------------------------------------------------------------------ two-factor sign-in
class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


@api.post("/me/2fa/setup")
def tfa_setup(pr: Principal = Depends(current), db: DB = Depends(get_db)):
    p = db.get(Person, pr.id)
    if p.totp_enabled:
        raise HTTPException(409, "Two-factor sign-in is already on")
    secret = totp.new_secret()
    p.totp_secret = S.seal(secret)
    db.commit()
    return {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": totp.otpauth_uri(secret, p.email)}


@api.post("/me/2fa/enable")
def tfa_enable(body: CodeIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    p = db.get(Person, pr.id)
    step = totp.verify(S.unseal(p.totp_secret), body.code)
    if step is None:
        raise HTTPException(400, "That code didn't match. Check the time on your phone and try the next code.")
    codes, hashes = totp.recovery_codes()
    p.totp_enabled, p.totp_last_step, p.recovery_codes = True, step, hashes
    audit(db, pr, "auth.2fa_enabled", "person", p.id, ip=client_ip(request))
    db.commit()
    return {"ok": True, "recovery_codes": codes}


class DisableIn(BaseModel):
    password: str = Field(max_length=200)
    code: str = Field(min_length=6, max_length=20)


@api.post("/me/2fa/disable")
def tfa_disable(body: DisableIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    p = db.get(Person, pr.id)
    if not p.totp_enabled:
        return {"ok": True}
    if not verify_password(body.password, p.password_hash) or not totp.check_login(p, body.code):
        raise HTTPException(400, "Password or code is wrong")
    p.totp_enabled, p.totp_secret, p.recovery_codes = False, "", []
    audit(db, pr, "auth.2fa_disabled", "person", p.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}
