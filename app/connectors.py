"""Vendor usage connectors: pull daily usage from OpenAI's and Anthropic's admin APIs into Kestrel, so spend that
never touched the gateway still shows up per company, department and model.

OpenAI     GET /v1/organization/usage/completions  (Admin key, sk-admin-…), grouped by model, project, user, api key
Anthropic  GET /v1/organizations/usage_report/messages  (Admin key, sk-ant-admin…), grouped by model and api key

Each sync replaces the connector's rows for the days it covers, so re-syncing never double counts. Vendor ids
(project, user, api key) can be mapped to departments; OpenAI users are matched to people by email."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as DB

from . import settings_store as S
from .models import Connector, ModelPrice, Person, UsageEvent, utcnow
from .pricing import cost

log = logging.getLogger("kestrel.connectors")
VENDORS = {"openai": "OpenAI (Admin API key)", "anthropic": "Anthropic (Admin API key)"}


async def _get(url: str, headers: dict, params) -> dict:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.get(url, headers=headers, params=params)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


async def _openai_rows(key: str, start: datetime) -> tuple[list[dict], dict]:
    h = {"Authorization": f"Bearer {key}"}
    users, page = {}, None
    for _ in range(20):
        params = {"limit": 100, **({"after": page} if page else {})}
        j = await _get("https://api.openai.com/v1/organization/users", h, params)
        for u in j.get("data") or []:
            users[u.get("id")] = (u.get("email") or "").lower()
        if not j.get("has_more"):
            break
        page = j.get("last_id")
    rows, page = [], None
    for _ in range(50):
        params = [("start_time", int(start.timestamp())), ("bucket_width", "1d"), ("limit", 31),
                  *[("group_by", g) for g in ("model", "project_id", "user_id", "api_key_id")]]
        if page:
            params.append(("page", page))
        j = await _get("https://api.openai.com/v1/organization/usage/completions", h, params)
        for b in j.get("data") or []:
            day = datetime.fromtimestamp(int(b["start_time"]), tz=timezone.utc).replace(tzinfo=None)
            for r in b.get("results") or []:
                rows.append({"day": day, "model": r.get("model") or "unknown", "input": int(r.get("input_tokens") or 0),
                             "output": int(r.get("output_tokens") or 0), "requests": int(r.get("num_model_requests") or 0),
                             "ids": [x for x in (r.get("project_id"), r.get("user_id"), r.get("api_key_id")) if x],
                             "email": users.get(r.get("user_id"), "")})
        if not j.get("has_more"):
            break
        page = j.get("next_page")
    return rows, {"users": {k: v for k, v in users.items() if v}}


async def _anthropic_rows(key: str, start: datetime) -> tuple[list[dict], dict]:
    h = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    rows, page = [], None
    for _ in range(50):
        params = [("starting_at", start.strftime("%Y-%m-%dT00:00:00Z")), ("bucket_width", "1d"), ("limit", 31),
                  ("group_by[]", "model"), ("group_by[]", "api_key_id"), ("group_by[]", "workspace_id")]
        if page:
            params.append(("page", page))
        j = await _get("https://api.anthropic.com/v1/organizations/usage_report/messages", h, params)
        for b in j.get("data") or []:
            day = datetime.fromisoformat(b["starting_at"].replace("Z", "+00:00")).replace(tzinfo=None)
            for r in b.get("results") or []:
                cache = r.get("cache_creation") or {}
                tin = int(r.get("uncached_input_tokens") or 0) + int(r.get("cache_read_input_tokens") or 0) + \
                    sum(int(v or 0) for v in cache.values() if isinstance(v, (int, float)))
                rows.append({"day": day, "model": r.get("model") or "unknown", "input": tin, "output": int(r.get("output_tokens") or 0),
                             "requests": 0, "ids": [x for x in (r.get("workspace_id"), r.get("api_key_id")) if x], "email": ""})
        if not j.get("has_more"):
            break
        page = j.get("next_page")
    return rows, {}


FETCH = {"openai": _openai_rows, "anthropic": _anthropic_rows}


def _price(prices: dict, vendor_model: str):
    if vendor_model in prices:
        return prices[vendor_model]
    best = None
    for m, p in prices.items():  # dated model names ("claude-sonnet-5-5-20260301") map to the catalog entry
        if vendor_model.startswith(m) and (best is None or len(m) > len(best.model)):
            best = p
    return best


async def sync(db: DB, c: Connector, days: int = 31) -> str:
    start = (utcnow() - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        rows, extra = await FETCH[c.vendor](S.unseal(c.admin_key), start)
    except Exception as e:  # noqa: BLE001
        c.last_status = f"error: {e}"[:300]
        c.last_synced_at = utcnow()
        db.commit()
        return c.last_status
    prices = {m.model: m for m in db.scalars(select(ModelPrice))}
    people = {p.email.lower(): p for p in db.scalars(select(Person).where(Person.company_id == c.company_id))}
    tag = f"connector:{c.id}"
    db.execute(delete(UsageEvent).where(UsageEvent.company_id == c.company_id, UsageEvent.request_id.like(tag + ":%"),
                                        UsageEvent.ts >= start))
    seen_ids: dict = {}
    n = 0
    for r in rows:
        if not (r["input"] or r["output"]):
            continue
        person = people.get(r["email"]) if r["email"] else None
        dept = person.department_id if person else None
        for vid in r["ids"]:
            seen_ids[vid] = seen_ids.get(vid, 0) + r["input"] + r["output"]
            if dept is None and str(vid) in (c.key_map or {}):
                dept = int(c.key_map[str(vid)])
        mp = _price(prices, r["model"])
        db.add(UsageEvent(ts=r["day"] + timedelta(hours=12), company_id=c.company_id, department_id=dept,
                          person_id=person.id if person else None, platform=f"{c.vendor}_api", provider=c.vendor,
                          model=mp.model if mp else r["model"], task_type="other", input_tokens=r["input"], output_tokens=r["output"],
                          cost_usd=cost(mp, r["input"], r["output"]), status="ok", source="connector",
                          request_id=f"{tag}:{r['day'].date()}:{n}"))
        n += 1
    c.discovered = {"ids": dict(sorted(seen_ids.items(), key=lambda kv: -kv[1])[:200]), **extra}
    c.last_synced_at = utcnow()
    c.last_status = f"ok: {n} usage rows over {days} days"
    db.commit()
    return c.last_status


def total_rows(db: DB, c: Connector) -> int:
    return int(db.scalar(select(func.count(UsageEvent.id)).where(UsageEvent.request_id.like(f"connector:{c.id}:%"))) or 0)
