"""OpenAI-compatible gateway: /v1/chat/completions and /v1/models.
Every call is authenticated by a personal key, checked against company policy, rate limit and the department's
hard budget cap, forwarded upstream, and metered (tokens, cost, latency, bytes) to the person's department."""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select

from .. import settings_store as S
from ..db import SessionLocal
from ..models import TASK_TYPES, ApiKey, Budget, ModelPrice, Person, Policy, UsageEvent, utcnow
from ..pricing import cost
from ..security import token_hash
from ..services.analytics import month_key, mtd_spend_for_dept
from ..services.governance import policy_block as _policy_block
from . import providers as P

log = logging.getLogger("kestrel.gateway")
router = APIRouter(prefix="/v1", tags=["gateway"])
MAX_BODY = 4 * 1024 * 1024


def err(status: int, message: str, code: str, typ: str = "invalid_request_error") -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": typ, "code": code}}, status_code=status)


class RateLimiter:
    """Sliding one-minute window per key. In-process: run one worker, or move this to Redis to scale out."""

    def __init__(self):
        self._hits: dict[int, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key_id: int, rpm: int) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key_id, deque())
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= rpm:
                return False, int(60 - (now - q[0])) + 1
            q.append(now)
            return True, 0


limiter = RateLimiter()


def _auth(request: Request):
    h = request.headers.get("authorization", "")
    tok = h[7:].strip() if h.lower().startswith("bearer ") else request.headers.get("x-api-key", "").strip()
    if not tok.startswith("kst_"):
        return None, None, err(401, "Missing or malformed Kestrel API key", "invalid_api_key", "authentication_error")
    db = SessionLocal()
    try:
        k = db.scalar(select(ApiKey).where(ApiKey.key_hash == token_hash(tok)))
        if not k or k.revoked_at is not None:
            return None, None, err(401, "Invalid or revoked API key", "invalid_api_key", "authentication_error")
        p = db.get(Person, k.person_id)
        if not p or not p.active or p.company_id is None:
            return None, None, err(403, "Key owner is inactive or has no company", "inactive_owner", "permission_error")
        k.last_used_at = utcnow()
        db.commit()
        db.expunge(k)
        db.expunge(p)
        return k, p, None
    finally:
        db.close()


def _record(p: Person, k: ApiKey, model: str, provider: str, task: str, tin: int, tout: int, ms: int,
            bytes_in: int, bytes_out: int, status: str, rid: str, error: str = "", routed_from: str = "") -> None:
    db = SessionLocal()
    try:
        mp = db.scalar(select(ModelPrice).where(ModelPrice.model == model))
        db.add(UsageEvent(company_id=p.company_id, department_id=p.department_id, person_id=p.id, api_key_id=k.id,
                          platform="gateway", provider=provider, model=model, task_type=task, input_tokens=tin,
                          output_tokens=tout, cost_usd=cost(mp, tin, tout) if status == "ok" else 0.0, latency_ms=ms,
                          bytes_in=bytes_in, bytes_out=bytes_out, status=status, request_id=rid, error=error[:300],
                          source="gateway", routed_from=routed_from))
        db.commit()
    except Exception:  # metering must never crash the response path, but it must be loud
        log.exception("failed to record usage event %s", rid)
        db.rollback()
    finally:
        db.close()


@router.get("/models")
async def list_models(request: Request):
    k, p, e = _auth(request)
    if e:
        return e
    db = SessionLocal()
    try:
        pol = db.scalar(select(Policy).where(Policy.company_id == p.company_id))
        out = []
        for m in db.scalars(select(ModelPrice).where(ModelPrice.enabled.is_(True)).order_by(ModelPrice.model)):
            if _policy_block(pol, m) is None and P.configured(m.provider):
                out.append({"id": m.model, "object": "model", "owned_by": m.provider,
                            "kestrel": {"tier": m.tier, "input_per_m": m.input_per_m, "output_per_m": m.output_per_m}})
        return {"object": "list", "data": out}
    finally:
        db.close()


@router.post("/chat/completions")
async def chat(request: Request):
    rid = "kst-" + uuid.uuid4().hex[:16]
    k, p, e = _auth(request)
    if e:
        return e
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return err(413, "Request body too large", "body_too_large")
    try:
        body = json.loads(raw or b"{}")
        assert isinstance(body, dict)
    except (ValueError, AssertionError):
        return err(400, "Body must be a JSON object", "invalid_json")
    model = str(body.get("model") or "")
    if not isinstance(body.get("messages"), list) or not body["messages"]:
        return err(400, "messages must be a non-empty list", "invalid_messages")

    task = (request.headers.get("x-kestrel-task") or (body.get("metadata") or {}).get("task") or "").strip().lower()
    body.pop("metadata", None)

    db = SessionLocal()
    try:
        mp = db.scalar(select(ModelPrice).where(ModelPrice.model == model, ModelPrice.enabled.is_(True)))
        if mp is None:
            return err(404, f"Unknown or disabled model '{model}'. GET /v1/models lists what you can use.", "model_not_found")
        db.expunge(mp)
        pol = db.scalar(select(Policy).where(Policy.company_id == p.company_id))
        why = _policy_block(pol, mp)
        if why:
            _record(p, k, model, mp.provider, task or "other", 0, 0, 0, len(raw), 0, "blocked", rid, why)
            return err(403, why, "policy_blocked", "permission_error")
        if pol and pol.require_task_tag and task not in TASK_TYPES:
            return err(400, f"Your company requires a task tag. Send header X-Kestrel-Task: one of {', '.join(TASK_TYPES)}",
                       "task_tag_required")
        if task not in TASK_TYPES:
            task = "other"
        from ..ratelimit import backend
        ok, retry = backend.hit(f"key:{k.id}", k.rpm_limit or int(S.get("gateway_rpm")), 60)
        if not ok:
            return JSONResponse({"error": {"message": "Rate limit reached for this key", "type": "rate_limit_error",
                                           "code": "rate_limited"}}, status_code=429, headers={"Retry-After": str(retry)})
        if p.department_id:
            b = db.scalar(select(Budget).where(Budget.department_id == p.department_id, Budget.month == month_key()))
            if b and b.hard_cap and mtd_spend_for_dept(db, p.department_id) >= b.limit_usd:
                msg = f"Your department's AI budget for {b.month} (${b.limit_usd:,.2f}) is used up. Ask your department head to raise it."
                _record(p, k, model, mp.provider, task, 0, 0, 0, len(raw), 0, "blocked", rid, "budget hard cap")
                return err(402, msg, "budget_exhausted", "insufficient_quota")
    finally:
        db.close()

    from .. import compliance, finops
    routed_model, routed_from = finops.route(p.company_id, model, task)
    if routed_from:
        db = SessionLocal()
        try:
            alt = db.scalar(select(ModelPrice).where(ModelPrice.model == routed_model))
            if alt is not None:
                db.expunge(alt)
                mp, model = alt, routed_model
            else:
                routed_from = ""
        finally:
            db.close()
    try:
        body["messages"] = compliance.screen(p, p.company_id, body["messages"], "gateway", model)
    except compliance.ComplianceBlocked as cb:
        _record(p, k, model, mp.provider, task, 0, 0, 0, len(raw), 0, "blocked", rid, "compliance: " + ",".join(cb.kinds))
        return err(400, cb.message, "compliance_blocked")

    if not P.configured(mp.provider):
        return err(503, f"Provider '{mp.provider}' is not configured on this Kestrel server", "provider_unavailable", "server_error")

    t0 = time.monotonic()
    hdrs = {"X-Kestrel-Request-Id": rid}
    if routed_from:
        hdrs["X-Kestrel-Routed-From"] = routed_from

    if body.get("stream"):
        st = P.StreamState()
        if mp.provider == "anthropic":
            gen = P.anthropic_stream(model, mp.upstream_model or model, body, st)
        elif mp.provider == "simulated":
            gen = P.sim_stream(model, body, st)
        else:
            gen = P.openai_stream(mp.provider, mp.upstream_model or model, body, st)

        async def wrapped():
            try:
                async for chunk in gen:
                    yield chunk
            except Exception as ex:  # noqa: BLE001 - report upstream failure inside the stream
                st.status, st.error = 502, f"{type(ex).__name__}: {ex}"
                yield f"data: {json.dumps({'error': {'message': 'Upstream stream failed', 'code': 502}})}\n\n".encode()
            finally:
                tout = st.output_tokens or (P.est_tokens("x" * st.chars) if st.chars else 0)
                tin = st.input_tokens or P.est_tokens(P.prompt_text(body["messages"]))
                _record(p, k, model, mp.provider, task, tin, tout, int((time.monotonic() - t0) * 1000), len(raw),
                        st.bytes_out, "ok" if st.status < 400 else "error", rid, st.error, routed_from)

        return StreamingResponse(wrapped(), media_type="text/event-stream",
                                 headers={**hdrs, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    try:
        if mp.provider == "anthropic":
            res = await P.anthropic_call(model, mp.upstream_model or model, body)
        elif mp.provider == "simulated":
            res = await P.sim_call(model, body)
        else:
            res = await P.openai_call(mp.provider, mp.upstream_model or model, body)
    except Exception as ex:  # noqa: BLE001
        ms = int((time.monotonic() - t0) * 1000)
        _record(p, k, model, mp.provider, task, 0, 0, ms, len(raw), 0, "error", rid, f"{type(ex).__name__}: {ex}")
        log.warning("upstream failure %s %s: %s", rid, model, ex)
        return err(502, "Upstream provider failed or timed out", "upstream_error", "server_error")
    ms = int((time.monotonic() - t0) * 1000)
    tin = res.input_tokens or (P.est_tokens(P.prompt_text(body["messages"])) if res.status < 400 else 0)
    _record(p, k, model, mp.provider, task, tin, res.output_tokens, ms, len(raw), res.bytes_out,
            "ok" if res.status < 400 else "error", rid, res.error, routed_from)
    if res.status < 400 and isinstance(res.body, dict):
        res.body["model"] = model
    return JSONResponse(res.body or {}, status_code=res.status, headers=hdrs)
