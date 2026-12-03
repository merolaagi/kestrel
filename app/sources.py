"""Where files can come from besides an upload: a link, Google Drive, OneDrive and SharePoint, Dropbox and Box.

Links work with no setup: public web files, and share links from Google Drive, Google Sheets/Docs/Slides, Dropbox,
OneDrive and Box, which are rewritten to their direct-download form. Private and local network addresses are refused.

The four services need an OAuth app once per Kestrel server (an owner pastes its client ID and secret under
Settings › File sources; the redirect address to register is shown there). Then each person connects their own
account from the Files page, browses it and imports files. Kestrel asks for read-only access, keeps tokens sealed,
and imports a copy: it never writes to the source."""
from __future__ import annotations

import re
import secrets
import time
import urllib.parse
from datetime import timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from . import settings_store as cfg
from .settings_store import seal, unseal
from .auth import Principal, audit, current
from .db import get_db
from .models import SourceToken, utcnow

api = APIRouter(prefix="/api/sources")
MAX = 50 * 1024 * 1024

GOOGLE_EXPORT = {"application/vnd.google-apps.spreadsheet": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                 "application/vnd.google-apps.document": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                 "application/vnd.google-apps.presentation": ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation")}

PROVIDERS = {
    "gdrive": {"name": "Google Drive", "auth": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token",
               "scope": "https://www.googleapis.com/auth/drive.readonly openid email", "extra": {"access_type": "offline", "prompt": "consent"},
               "setup": "console.cloud.google.com › APIs & Services › Credentials › OAuth client ID (Web application); enable the Google Drive API"},
    "onedrive": {"name": "OneDrive and SharePoint", "auth": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                 "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token", "scope": "offline_access Files.Read.All Sites.Read.All User.Read",
                 "extra": {}, "setup": "portal.azure.com › Microsoft Entra ID › App registrations › New registration (Web), then add a client secret"},
    "dropbox": {"name": "Dropbox", "auth": "https://www.dropbox.com/oauth2/authorize", "token": "https://api.dropboxapi.com/oauth2/token",
                "scope": "files.content.read files.metadata.read account_info.read", "extra": {"token_access_type": "offline"},
                "setup": "dropbox.com/developers/apps › Create app (Scoped access), add the permissions files.content.read and files.metadata.read"},
    "box": {"name": "Box", "auth": "https://account.box.com/api/oauth2/authorize", "token": "https://api.box.com/oauth2/token", "scope": "",
            "extra": {}, "setup": "app.box.com/developers/console › Create Platform App › User Authentication (OAuth 2.0), read access"},
}


# ---------------------------------------------------------------- links
def direct_link(url: str) -> str:
    """Rewrite share links to their direct-download form."""
    u = url.strip()
    m = re.search(r"docs\.google\.com/spreadsheets/d/([\w-]+)", u)
    if m:
        return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=xlsx"
    m = re.search(r"docs\.google\.com/document/d/([\w-]+)", u)
    if m:
        return f"https://docs.google.com/document/d/{m.group(1)}/export?format=docx"
    m = re.search(r"docs\.google\.com/presentation/d/([\w-]+)", u)
    if m:
        return f"https://docs.google.com/presentation/d/{m.group(1)}/export/pptx"
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?id=)([\w-]+)", u)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    if "dropbox.com" in u:
        return re.sub(r"([?&])dl=0", r"\1dl=1", u) if "dl=0" in u else u + ("&" if "?" in u else "?") + "dl=1"
    if re.search(r"1drv\.ms|onedrive\.live\.com|sharepoint\.com", u) and "download=1" not in u:
        return u + ("&" if "?" in u else "?") + "download=1"
    return u


async def fetch_link(url: str) -> tuple[str, bytes, str]:
    from .engine.tools import Refused, _check_host
    import asyncio
    target = direct_link(url)
    async with httpx.AsyncClient(timeout=60, follow_redirects=False) as c:
        for _ in range(6):
            try:
                await asyncio.to_thread(_check_host, target)
            except Refused as e:
                raise ValueError(str(e))
            async with c.stream("GET", target, headers={"user-agent": "Kestrel/2 (+file import)"}) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    target = urllib.parse.urljoin(target, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise ValueError(f"The link answered {r.status_code}. Is it shared with anyone who has the link?")
                data = b""
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > MAX:
                        raise ValueError("Files can be up to 50 MB")
                mime = r.headers.get("content-type", "").split(";")[0]
                cd = r.headers.get("content-disposition", "")
                m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
                name = urllib.parse.unquote(m.group(1)) if m else urllib.parse.unquote(urllib.parse.urlparse(target).path.rsplit("/", 1)[-1]) or "download"
                if mime == "text/html" and b"<html" in data[:2000].lower() and not name.lower().endswith((".html", ".htm")):
                    raise ValueError("The link opened a web page, not a file. Share it as 'anyone with the link', or download it and upload it.")
                if "." not in name:
                    ext = {"text/csv": ".csv", "application/pdf": ".pdf", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx", "text/plain": ".txt",
                           "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx", "application/json": ".json"}.get(mime, "")
                    name += ext
                return name[:200], data, mime
    raise ValueError("Too many redirects")


# ---------------------------------------------------------------- OAuth sources
def _creds(p: str) -> tuple[str, str]:
    return cfg.get(f"{p}_client_id") or "", cfg.get(f"{p}_client_secret") or ""


def _base(request: Request) -> str:
    return f"{request.headers.get('x-forwarded-proto', request.url.scheme)}://{request.headers.get('x-forwarded-host', request.url.netloc)}"


_STATES: dict[str, tuple[int, str, float]] = {}


@api.get("")
def providers(request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    mine = {t.provider: t for t in db.scalars(select(SourceToken).where(SourceToken.person_id == pr.id))}
    return [{"id": k, "name": v["name"], "configured": all(_creds(k)), "connected": k in mine, "account": mine[k].account if k in mine else None,
             "setup": v["setup"], "redirect_uri": _base(request) + f"/api/sources/{k}/callback"} for k, v in PROVIDERS.items()]


@api.get("/{p}/connect")
def connect(p: str, request: Request, pr: Principal = Depends(current)):
    if p not in PROVIDERS:
        raise HTTPException(404)
    cid, _ = _creds(p)
    if not cid:
        raise HTTPException(400, f"{PROVIDERS[p]['name']} is not set up on this server yet: an owner adds its client ID under Settings › File sources")
    st = secrets.token_urlsafe(24)
    _STATES[st] = (pr.id, p, time.time())
    q = {"client_id": cid, "redirect_uri": _base(request) + f"/api/sources/{p}/callback", "response_type": "code", "state": st, **PROVIDERS[p]["extra"]}
    if PROVIDERS[p]["scope"]:
        q["scope"] = PROVIDERS[p]["scope"]
    return RedirectResponse(PROVIDERS[p]["auth"] + "?" + urllib.parse.urlencode(q))


async def _token(p: str, data: dict) -> dict:
    cid, sec = _creds(p)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(PROVIDERS[p]["token"], data={**data, "client_id": cid, "client_secret": sec})
    if r.status_code >= 400:
        raise HTTPException(502, f"{PROVIDERS[p]['name']} refused: {r.text[:200]}")
    return r.json()


@api.get("/{p}/callback")
async def callback(p: str, request: Request, code: str = "", state: str = "", error: str = "", db: DB = Depends(get_db)):
    item = _STATES.pop(state, None)
    if p not in PROVIDERS or not item or item[1] != p or time.time() - item[2] > 900:
        return RedirectResponse("/?source=expired#files")
    if error or not code:
        return RedirectResponse(f"/?source={p}&error=declined#files")
    tok = await _token(p, {"grant_type": "authorization_code", "code": code, "redirect_uri": _base(request) + f"/api/sources/{p}/callback"})
    account = await _account(p, tok["access_token"])
    t = db.scalar(select(SourceToken).where(SourceToken.person_id == item[0], SourceToken.provider == p)) or SourceToken(person_id=item[0], provider=p)
    t.access, t.refresh = seal(tok["access_token"]), seal(tok.get("refresh_token") or "")
    t.account = account[:200]
    t.expires_at = utcnow() + timedelta(seconds=int(tok.get("expires_in") or 3600))
    db.add(t)
    db.commit()
    return RedirectResponse(f"/?source={p}&connected=1#files")


async def _account(p: str, access: str) -> str:
    url = {"gdrive": "https://www.googleapis.com/oauth2/v3/userinfo", "onedrive": "https://graph.microsoft.com/v1.0/me",
           "box": "https://api.box.com/2.0/users/me"}.get(p)
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            if p == "dropbox":
                r = await c.post("https://api.dropboxapi.com/2/users/get_current_account", headers={"Authorization": f"Bearer {access}"})
                return r.json().get("email", "")
            r = await c.get(url, headers={"Authorization": f"Bearer {access}"})
            j = r.json()
            return j.get("email") or j.get("userPrincipalName") or j.get("login") or ""
    except Exception:  # noqa: BLE001
        return ""


async def _access(db: DB, pr: Principal, p: str) -> str:
    t = db.scalar(select(SourceToken).where(SourceToken.person_id == pr.id, SourceToken.provider == p))
    if not t:
        raise HTTPException(400, f"Connect {PROVIDERS[p]['name']} first")
    if t.expires_at and t.expires_at < utcnow() + timedelta(seconds=60) and t.refresh:
        tok = await _token(p, {"grant_type": "refresh_token", "refresh_token": unseal(t.refresh)})
        t.access = seal(tok["access_token"])
        if tok.get("refresh_token"):
            t.refresh = seal(tok["refresh_token"])
        t.expires_at = utcnow() + timedelta(seconds=int(tok.get("expires_in") or 3600))
        db.commit()
    return unseal(t.access)


@api.delete("/{p}")
def disconnect(p: str, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    t = db.scalar(select(SourceToken).where(SourceToken.person_id == pr.id, SourceToken.provider == p))
    if t:
        db.delete(t)
        db.commit()
    return {"ok": True}


@api.get("/{p}/list")
async def browse(p: str, folder: str = "", q: str = "", pr: Principal = Depends(current), db: DB = Depends(get_db)):
    """Items in a folder (or matching a search): [{id, name, folder, size, modified}]."""
    if p not in PROVIDERS:
        raise HTTPException(404)
    tok = await _access(db, pr, p)
    H = {"Authorization": f"Bearer {tok}"}
    out = []
    async with httpx.AsyncClient(timeout=30) as c:
        if p == "gdrive":
            cond = f"name contains '{q.replace(chr(39), '')}' and trashed=false" if q else f"'{folder or 'root'}' in parents and trashed=false"
            r = await c.get("https://www.googleapis.com/drive/v3/files", headers=H, params={"q": cond, "pageSize": 100,
                            "fields": "files(id,name,mimeType,size,modifiedTime)", "orderBy": "folder,name", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
            for f in r.json().get("files", []):
                out.append({"id": f["id"], "name": f["name"], "folder": f["mimeType"] == "application/vnd.google-apps.folder",
                            "size": int(f.get("size") or 0), "modified": f.get("modifiedTime"), "mime": f["mimeType"]})
        elif p == "onedrive":
            url = (f"https://graph.microsoft.com/v1.0/me/drive/root/search(q='{urllib.parse.quote(q)}')" if q else
                   f"https://graph.microsoft.com/v1.0/me/drive/items/{folder}/children" if folder else "https://graph.microsoft.com/v1.0/me/drive/root/children")
            r = await c.get(url, headers=H, params={"$top": 100})
            for f in r.json().get("value", []):
                out.append({"id": f["id"], "name": f["name"], "folder": "folder" in f, "size": f.get("size", 0), "modified": f.get("lastModifiedDateTime")})
        elif p == "dropbox":
            if q:
                r = await c.post("https://api.dropboxapi.com/2/files/search_v2", headers=H, json={"query": q, "options": {"max_results": 100}})
                ents = [m["metadata"]["metadata"] for m in r.json().get("matches", [])]
            else:
                r = await c.post("https://api.dropboxapi.com/2/files/list_folder", headers=H, json={"path": folder or "", "limit": 200})
                ents = r.json().get("entries", [])
            for f in ents:
                out.append({"id": f.get("path_lower") or f.get("id"), "name": f["name"], "folder": f.get(".tag") == "folder",
                            "size": f.get("size", 0), "modified": f.get("server_modified")})
        elif p == "box":
            if q:
                r = await c.get("https://api.box.com/2.0/search", headers=H, params={"query": q, "limit": 100})
                ents = r.json().get("entries", [])
            else:
                r = await c.get(f"https://api.box.com/2.0/folders/{folder or '0'}/items", headers=H, params={"limit": 200, "fields": "name,size,modified_at,type"})
                ents = r.json().get("entries", [])
            for f in ents:
                out.append({"id": f["id"], "name": f["name"], "folder": f["type"] == "folder", "size": f.get("size", 0), "modified": f.get("modified_at")})
    if r.status_code >= 400:
        raise HTTPException(502, f"{PROVIDERS[p]['name']} answered {r.status_code}")
    return {"items": out}


class ImportIn(BaseModel):
    id: str = Field(min_length=1, max_length=1000)
    name: str = Field(min_length=1, max_length=255)
    mime: str = Field("", max_length=200)
    visibility: str = Field("team", pattern="^(private|team|company)$")


@api.post("/{p}/import")
async def import_file(p: str, body: ImportIn, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    from . import files
    if p not in PROVIDERS:
        raise HTTPException(404)
    tok = await _access(db, pr, p)
    H = {"Authorization": f"Bearer {tok}"}
    name = body.name
    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
        if p == "gdrive":
            if body.mime in GOOGLE_EXPORT:
                ext, mt = GOOGLE_EXPORT[body.mime]
                r = await c.get(f"https://www.googleapis.com/drive/v3/files/{body.id}/export", headers=H, params={"mimeType": mt})
                name = re.sub(r"\.\w+$", "", name) + "." + ext
            else:
                r = await c.get(f"https://www.googleapis.com/drive/v3/files/{body.id}", headers=H, params={"alt": "media", "supportsAllDrives": "true"})
        elif p == "onedrive":
            r = await c.get(f"https://graph.microsoft.com/v1.0/me/drive/items/{body.id}/content", headers=H)
        elif p == "dropbox":
            r = await c.post("https://content.dropboxapi.com/2/files/download", headers={**H, "Dropbox-API-Arg": '{"path": "%s"}' % body.id.replace('"', '')})
        else:
            r = await c.get(f"https://api.box.com/2.0/files/{body.id}/content", headers=H)
    if r.status_code >= 400:
        raise HTTPException(502, f"{PROVIDERS[p]['name']} answered {r.status_code}")
    if len(r.content) > MAX:
        raise HTTPException(413, "Files can be up to 50 MB")
    try:
        f = files.store(db, pr, name, r.content, p, body.id, body.visibility, r.headers.get("content-type", ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(db, pr, "file.imported", "file", f.id, {"provider": p, "name": f.name}, company_id=f.company_id)
    db.commit()
    return files.row(f, pr.person.name)
