"""Slack (Events API + /kestrel slash command) and Microsoft Teams (Bot Framework) endpoints.

Every inbound request is authenticated before anything else happens:
  Slack  HMAC-SHA256 of the raw body with the signing secret, timestamp within 5 minutes.
  Teams  Bot Framework JWT: RS256 against Microsoft's published keys, audience = our app id, serviceUrl claim matches.
Replies run in the background so Slack's 3-second and Teams' 15-second limits are always met."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import logging
import re
import struct
import time
import zipfile
import zlib
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from sqlalchemy import select

from .. import settings_store as S
from ..db import SessionLocal
from ..auth import Principal, require
from . import chatops

log = logging.getLogger("kestrel.integrations")
router = APIRouter(tags=["integrations"])


# ================================================================== Slack
def _slack_verified(request: Request, raw: bytes) -> bool:
    secret = S.get("slack_signing_secret")
    ts = request.headers.get("x-slack-request-timestamp", "")
    sig = request.headers.get("x-slack-signature", "")
    if not secret or not ts.isdigit() or abs(time.time() - int(ts)) > 300:
        return False
    mine = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mine, sig)


async def _slack_api(method: str, **data) -> dict:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"https://slack.com/api/{method}", json=data,
                         headers={"Authorization": f"Bearer {S.get('slack_bot_token')}"})
    try:
        j = r.json()
    except ValueError:
        j = {"ok": False, "error": r.text[:200]}
    if not j.get("ok"):
        log.warning("slack %s failed: %s", method, j.get("error"))
    return j


async def _slack_email(user_id: str) -> str:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get("https://slack.com/api/users.info", params={"user": user_id},
                        headers={"Authorization": f"Bearer {S.get('slack_bot_token')}"})
    j = r.json() if r.status_code == 200 else {}
    return ((j.get("user") or {}).get("profile") or {}).get("email", "")


async def _slack_message(team_id: str, user_id: str, channel: str, text: str, thread_ts: str) -> None:
    try:
        cid = chatops.company_for("slack", team_id)
        if cid is None:
            reply = chatops.unknown_company_text("slack")
        else:
            person = chatops.person_for(cid, await _slack_email(user_id))
            reply = chatops.unknown_person_text("slack") if person is None else await chatops.handle("slack", cid, person, channel, text)
    except Exception as e:  # noqa: BLE001
        log.exception("slack message failed")
        reply = f"Sorry, something went wrong ({type(e).__name__})."
    await _slack_api("chat.postMessage", channel=channel, text=reply, thread_ts=thread_ts)


def _bridged_slack(channel: str) -> bool:
    from ..models import Channel
    if not channel:
        return False
    with SessionLocal() as db:
        return db.scalar(select(Channel.id).where(Channel.slack_channel_id == channel, Channel.archived.is_(False))) is not None


async def _slack_bridge(team_id: str, user_id: str, channel: str, text: str, ts: str, thread_ts: str) -> None:
    """A message in a Slack channel bridged to a Kestrel channel: copy it in, then let the crew answer (mirrored back)."""
    from ..crew import engine as CE
    try:
        if text.strip().lower().startswith(("link ", "unlink")):
            return await _slack_message(team_id, user_id, channel, text, thread_ts or ts)
        cid = chatops.company_for("slack", team_id)
        person = chatops.person_for(cid, await _slack_email(user_id)) if cid else None
        text = re.sub(r"<@[^>]+>", "", text or "").strip()
        pid = CE.inbound("slack", channel, person, text, ts, thread_ts, display="Slack user")
        if pid:
            await CE.after_post(pid)
    except Exception:  # noqa: BLE001
        log.exception("slack bridge failed")


@router.post("/integrations/slack/events")
async def slack_events(request: Request, bg: BackgroundTasks):
    raw = await request.body()
    if not _slack_verified(request, raw):
        raise HTTPException(401, "Bad Slack signature")
    body = json.loads(raw or b"{}")
    if body.get("type") == "url_verification":
        return {"challenge": body.get("challenge", "")}
    if body.get("type") != "event_callback" or chatops.seen("slack:" + str(body.get("event_id"))):
        return {"ok": True}
    ev = body.get("event") or {}
    if ev.get("bot_id") or ev.get("subtype"):
        return {"ok": True}
    if ev.get("type") == "message" and ev.get("channel_type") in ("channel", "group") and _bridged_slack(ev.get("channel", "")):
        bg.add_task(_slack_bridge, body.get("team_id", ""), ev.get("user", ""), ev.get("channel", ""), ev.get("text", ""),
                    ev.get("ts", ""), ev.get("thread_ts", ""))
        return {"ok": True}
    if ev.get("type") == "app_mention" and _bridged_slack(ev.get("channel", "")):
        return {"ok": True}  # the bridged message event carries it
    if ev.get("type") == "app_mention" or (ev.get("type") == "message" and ev.get("channel_type") == "im"):
        bg.add_task(_slack_message, body.get("team_id", ""), ev.get("user", ""), ev.get("channel", ""), ev.get("text", ""),
                    ev.get("thread_ts") or ev.get("ts"))
    return {"ok": True}


async def _slack_command(team_id: str, user_id: str, channel: str, text: str, response_url: str) -> None:
    try:
        cid = chatops.company_for("slack", team_id)
        if cid is None:
            reply = chatops.unknown_company_text("slack")
        else:
            person = chatops.person_for(cid, await _slack_email(user_id))
            reply = chatops.unknown_person_text("slack") if person is None else await chatops.handle("slack", cid, person, channel, text)
    except Exception as e:  # noqa: BLE001
        log.exception("slack command failed")
        reply = f"Sorry, something went wrong ({type(e).__name__})."
    async with httpx.AsyncClient(timeout=20) as c:
        await c.post(response_url, json={"response_type": "in_channel", "text": reply})


@router.post("/integrations/slack/commands")
async def slack_commands(request: Request, bg: BackgroundTasks):
    raw = await request.body()
    if not _slack_verified(request, raw):
        raise HTTPException(401, "Bad Slack signature")
    f = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
    if not f.get("response_url", "").startswith("https://hooks.slack.com/"):
        raise HTTPException(400, "Bad response_url")
    bg.add_task(_slack_command, f.get("team_id", ""), f.get("user_id", ""), f.get("channel_id", ""), f.get("text", ""),
                f["response_url"])
    return {"response_type": "ephemeral", "text": "On it…"}


# ================================================================== Teams
_jwks = {"client": None, "at": 0.0}
_bot_token = {"token": "", "exp": 0.0}
OPENID = "https://login.botframework.com/v1/.well-known/openidconfiguration"


async def _jwk_client():
    import jwt
    if _jwks["client"] is None or time.time() - _jwks["at"] > 86400:
        async with httpx.AsyncClient(timeout=20) as c:
            uri = (await c.get(OPENID)).json()["jwks_uri"]
        _jwks["client"], _jwks["at"] = jwt.PyJWKClient(uri, cache_keys=True), time.time()
    return _jwks["client"]


async def _teams_verified(request: Request, activity: dict) -> bool:
    import jwt
    app_id = S.get("teams_app_id")
    auth = request.headers.get("authorization", "")
    if not app_id or not auth.lower().startswith("bearer "):
        return False
    token = auth[7:]
    try:
        client = await _jwk_client()
        key = await asyncio.to_thread(client.get_signing_key_from_jwt, token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=app_id, issuer="https://api.botframework.com",
                            leeway=300)
    except Exception as e:  # noqa: BLE001
        log.warning("teams token rejected: %s", e)
        return False
    return (claims.get("serviceurl") or claims.get("serviceUrl") or "").rstrip("/") == (activity.get("serviceUrl") or "").rstrip("/")


async def _bot_auth() -> str:
    if _bot_token["token"] and _bot_token["exp"] > time.time() + 60:
        return _bot_token["token"]
    tenant = S.get("teams_tenant_id") or "botframework.com"
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data={
            "grant_type": "client_credentials", "client_id": S.get("teams_app_id"),
            "client_secret": S.get("teams_app_password"), "scope": "https://api.botframework.com/.default"})
    j = r.json()
    if "access_token" not in j:
        raise RuntimeError(f"Teams bot sign-in failed: {j.get('error_description', j)}"[:300])
    _bot_token.update(token=j["access_token"], exp=time.time() + int(j.get("expires_in", 3000)))
    return _bot_token["token"]


async def _teams_reply(activity: dict, text: str) -> None:
    su, conv = activity["serviceUrl"].rstrip("/"), activity["conversation"]["id"]
    async with httpx.AsyncClient(timeout=20) as c:
        await c.post(f"{su}/v3/conversations/{conv}/activities/{activity.get('id', '')}",
                     headers={"Authorization": f"Bearer {await _bot_auth()}"},
                     json={"type": "message", "text": text, "textFormat": "markdown", "replyToId": activity.get("id")})


async def _teams_email(activity: dict) -> str:
    su, conv, uid = activity["serviceUrl"].rstrip("/"), activity["conversation"]["id"], (activity.get("from") or {}).get("id", "")
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{su}/v3/conversations/{conv}/members/{uid}", headers={"Authorization": f"Bearer {await _bot_auth()}"})
    j = r.json() if r.status_code == 200 else {}
    return j.get("email") or j.get("userPrincipalName") or ""


async def _teams_message(activity: dict) -> None:
    try:
        tenant = ((activity.get("channelData") or {}).get("tenant") or {}).get("id") or (activity.get("conversation") or {}).get("tenantId", "")
        cid = chatops.company_for("teams", tenant)
        if activity.get("type") == "conversationUpdate":
            if any(m.get("id") == (activity.get("recipient") or {}).get("id") for m in activity.get("membersAdded") or []):
                await _teams_reply(activity, chatops.HELP)
            return
        if cid is None:
            reply = chatops.unknown_company_text("teams")
        else:
            person = chatops.person_for(cid, await _teams_email(activity))
            conv = activity["conversation"]["id"]
            txt = re.sub(r"<at>[^<]*</at>", "", activity.get("text", "") or "").strip()
            if _bridged_teams(conv) and not txt.lower().startswith(("link ", "unlink")):
                from ..crew import engine as CE
                pid = CE.inbound("teams", conv, person, txt, str(activity.get("id", "")), str(activity.get("replyToId") or ""),
                                 display=(activity.get("from") or {}).get("name", "Teams user"))
                if pid:
                    await CE.after_post(pid)
                return
            if txt.lower().startswith("link ") and person is not None:
                from ..crew import engine as CE
                await _teams_reply(activity, chatops.link_channel(cid, person, "teams", conv, txt[5:], activity.get("serviceUrl", "")))
                return
            reply = chatops.unknown_person_text("teams") if person is None else await chatops.handle(
                "teams", cid, person, activity["conversation"]["id"], activity.get("text", ""))
        await _teams_reply(activity, reply)
    except Exception:  # noqa: BLE001
        log.exception("teams message failed")


def _bridged_teams(conv: str) -> bool:
    from ..models import Channel
    with SessionLocal() as db:
        return any((c.teams_ref or {}).get("conversation_id") == conv
                   for c in db.scalars(select(Channel).where(Channel.archived.is_(False), Channel.teams_ref.is_not(None))))


@router.post("/integrations/teams/messages")
async def teams_messages(request: Request, bg: BackgroundTasks):
    try:
        activity = await request.json()
    except ValueError:
        raise HTTPException(400, "Bad JSON")
    if not await _teams_verified(request, activity):
        raise HTTPException(401, "Bad Bot Framework token")
    if activity.get("type") in ("message", "conversationUpdate") and not chatops.seen("teams:" + str(activity.get("id"))):
        bg.add_task(_teams_message, activity)
    return JSONResponse({}, status_code=200)


# ================================================================== setup helpers (owner)
def _png(size: int, fg=(176, 122, 30), bg=(255, 255, 255), outline=False) -> bytes:
    """A tiny kestrel-wing glyph as PNG, no imaging library needed."""
    w = h = size
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            u, v = (x - w / 2) / (w / 2), (y - h / 2) / (h / 2)
            on = abs(v - 0.35 * abs(u) ** 1.6 + 0.1) < 0.16 and abs(u) < 0.85 or (u * u + (v + 0.05) ** 2 < 0.02)
            if outline:
                row += bytes((255, 255, 255, 255 if on else 0))
            else:
                row += bytes(fg if on else bg) + b"\xff"
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def _base(request: Request) -> str:
    return (S.get("public_url") or str(request.base_url)).rstrip("/")


@router.get("/api/integrations/slack/manifest")
def slack_manifest(request: Request, pr: Principal = Depends(require("owner"))):
    base = _base(request)
    return {"display_information": {"name": "Kestrel", "description": "Your company's AI agents, governed and metered",
                                    "background_color": "#262626"},
            "features": {"bot_user": {"display_name": "Kestrel", "always_online": True},
                         "app_home": {"messages_tab_enabled": True, "messages_tab_read_only_enabled": False},
                         "slash_commands": [{"command": "/kestrel", "url": f"{base}/integrations/slack/commands",
                                             "description": "Ask Kestrel or one of your agents", "usage_hint": "[agent:] question | list | use <agent>"}]},
            "oauth_config": {"scopes": {"bot": ["app_mentions:read", "chat:write", "commands", "im:history", "im:read",
                                                "im:write", "users:read", "users:read.email", "chat:write.customize",
                                                "channels:history", "groups:history"]}},
            "settings": {"event_subscriptions": {"request_url": f"{base}/integrations/slack/events",
                                                 "bot_events": ["app_mention", "message.im", "message.channels", "message.groups"]},
                         "org_deploy_enabled": False, "socket_mode_enabled": False}}


@router.get("/api/integrations/teams/manifest.zip")
def teams_manifest(request: Request, pr: Principal = Depends(require("owner"))):
    app_id = S.get("teams_app_id")
    if not app_id:
        raise HTTPException(400, "Set the Teams bot app ID in Settings first")
    from urllib.parse import urlparse
    from ..main import __version__
    host = urlparse(_base(request)).hostname or "kestrel.local"
    ver = ".".join((__version__.split(".") + ["0", "0"])[:3])
    manifest = {
        "$schema": "https://developer.microsoft.com/en-us/json-schemas/teams/v1.17/MicrosoftTeams.schema.json",
        "manifestVersion": "1.17", "version": ver, "id": app_id,
        "developer": {"name": "Kestrel", "websiteUrl": _base(request), "privacyUrl": _base(request), "termsOfUseUrl": _base(request)},
        "name": {"short": "Kestrel", "full": "Kestrel AI agents"},
        "description": {"short": "Your company's AI agents in Teams", "full": "Talk to the agents your company built in Kestrel. Usage is governed and metered."},
        "icons": {"color": "color.png", "outline": "outline.png"}, "accentColor": "#B07A1E",
        "bots": [{"botId": app_id, "scopes": ["personal", "team", "groupChat"], "supportsFiles": False, "isNotificationOnly": False,
                  "commandLists": [{"scopes": ["personal", "team", "groupChat"], "commands": [
                      {"title": "help", "description": "What Kestrel can do"}, {"title": "list", "description": "Agents you can use"},
                      {"title": "use", "description": "use <agent>: pin this chat to an agent"}]}]}],
        "permissions": ["identity", "messageTeamMembers"], "validDomains": [host]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
        z.writestr("color.png", _png(192))
        z.writestr("outline.png", _png(32, outline=True))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="kestrel-teams-app.zip"'})
