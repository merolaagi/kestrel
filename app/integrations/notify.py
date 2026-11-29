"""Outbound posts to a company's Slack and Teams channels (incoming webhooks), best-effort."""
from __future__ import annotations

import logging

import httpx
from sqlalchemy import select

from .. import settings_store as S
from ..db import SessionLocal
from ..models import CompanyIntegration

log = logging.getLogger("kestrel.notify")


def _hooks(company_id: int) -> tuple[str, str, CompanyIntegration | None]:
    with SessionLocal() as db:
        ci = db.scalar(select(CompanyIntegration).where(CompanyIntegration.company_id == company_id))
        if ci is None:
            return "", "", None
        db.expunge(ci)
    return S.unseal(ci.slack_webhook), S.unseal(ci.teams_webhook), ci


def teams_card(text: str, title: str = "Kestrel", url: str = "") -> dict:
    body = [{"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True},
            {"type": "TextBlock", "text": text[:3500], "wrap": True}]
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4", "body": body}
    if url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open in Kestrel", "url": url}]
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]}


async def post_company(company_id: int, text: str, channels: str = "both", title: str = "Kestrel", url: str = "") -> dict:
    slack, teams, _ = _hooks(company_id)
    sent = {}
    async with httpx.AsyncClient(timeout=15) as c:
        if slack and channels in ("slack", "both"):
            try:
                r = await c.post(slack, json={"text": (f"*{title}*\n" if title != "Kestrel" else "") + text[:3900] + (f"\n<{url}|Open in Kestrel>" if url else "")})
                sent["slack"] = r.status_code < 300
            except httpx.HTTPError as e:
                log.warning("slack webhook failed: %s", e)
                sent["slack"] = False
        if teams and channels in ("teams", "both"):
            try:
                r = await c.post(teams, json=teams_card(text, title, url))
                sent["teams"] = r.status_code < 300
            except httpx.HTTPError as e:
                log.warning("teams webhook failed: %s", e)
                sent["teams"] = False
    return sent


async def finding(company_id: int, title: str, body: str) -> None:
    _, _, ci = _hooks(company_id)
    if ci and ci.notify_findings:
        await post_company(company_id, body, title=f"Scout: {title}", url=_base() + "/#findings")


async def run_failed(build, run) -> None:
    _, _, ci = _hooks(build.company_id)
    if ci and ci.notify_runs:
        await post_company(build.company_id, f"Run {run.id} of {build.name} ended {run.status}: {run.error[:500]}",
                           title="Kestrel run problem", url=_base() + "/#runs")


def _base() -> str:
    return (S.get("public_url") or "").rstrip("/")
