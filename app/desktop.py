"""The desktop link: Kestrel Desktop on a person's computer runs the steps that need their machine.

The desktop app keeps a long-poll open to the server (`GET /api/desktop/next`), signed in with the person's normal
session. When an agent run by that person reaches a step that needs the desktop, such as the test browser, the engine
calls `call()`. That queues a job for the person's desktop and waits for the answer it posts back
(`POST /api/desktop/result`). The same queue carries notifications, for example "a run is waiting for your approval".

Long-polling rather than WebSockets works through the Cloudflare tunnel and proxies unchanged. One server process
holds the registry, as Kestrel runs (serve.sh starts a single uvicorn worker)."""
from __future__ import annotations

import asyncio
import base64
import re
import time
import uuid
from dataclasses import dataclass, field

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import Principal, current
from .config import ROOT

api = APIRouter(prefix="/api/desktop")
SHOTS = ROOT / "data" / "shots"
DOWNLOADS = ROOT / "data" / "downloads"   # filled by scripts/publish-desktop.sh, never by the web
ONLINE_S = 40          # a desktop that polled this recently counts as connected
POLL_S = 25            # how long one poll waits for work
JOB_TIMEOUT_S = 90


class NoDesktop(Exception):
    pass


@dataclass
class Device:
    person_id: int
    company_id: int | None
    name: str = "Kestrel Desktop"
    version: str = ""
    platform: str = ""
    seen: float = 0.0
    jobs: list = field(default_factory=list)
    wake: asyncio.Event | None = None
    pending: dict = field(default_factory=dict)  # job id -> (future, loop)


HUB: dict[int, Device] = {}


def online(person_id: int) -> Device | None:
    d = HUB.get(person_id)
    return d if d and time.time() - d.seen < ONLINE_S else None


def _push(d: Device, job: dict) -> None:
    d.jobs.append(job)
    if d.wake:
        d.wake.set()


def notify(person_id: int, title: str, body: str = "", go: str = "") -> None:
    """Show a desktop notification if the person has Kestrel Desktop open. Never raises."""
    d = online(person_id)
    if d:
        _push(d, {"id": uuid.uuid4().hex, "kind": "notify", "title": title[:120], "body": body[:300], "go": go})


def send(person_id: int, op: str, args: dict) -> None:
    """Ask the desktop to do something without waiting for the answer (for example, remove a run's sandbox)."""
    d = HUB.get(person_id)
    if d:
        _push(d, {"id": uuid.uuid4().hex, "kind": "op", "op": op, "args": args, "noreply": True})


async def call(person_id: int, op: str, args: dict, timeout: int = JOB_TIMEOUT_S) -> dict:
    """Run one operation on the person's desktop and wait for its answer: {"ok": bool, "text": str, "image": dataURL?}."""
    d = online(person_id)
    if not d:
        raise NoDesktop("Kestrel Desktop is not open for you. Open the desktop app (signed in as you) and run this again: "
                        "browser steps run in its test browser.")
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    jid = uuid.uuid4().hex
    d.pending[jid] = (fut, loop)
    _push(d, {"id": jid, "kind": "op", "op": op, "args": args})
    try:
        return await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError:
        raise NoDesktop(f"Kestrel Desktop did not answer within {timeout} s")
    finally:
        d.pending.pop(jid, None)


def save_shot(company_id: int | None, data_url: str) -> str | None:
    """Keep a screenshot the desktop sent; returns the path the UI can show it from."""
    m = re.match(r"data:image/(jpeg|png);base64,(.+)", data_url or "", re.S)
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except ValueError:
        return None
    if len(raw) > 3_000_000:
        return None
    SHOTS.mkdir(parents=True, exist_ok=True)
    name = f"c{company_id or 0}_{uuid.uuid4().hex}.{'jpg' if m.group(1) == 'jpeg' else 'png'}"
    (SHOTS / name).write_bytes(raw)
    return f"/api/desktop/shots/{name}"


# ---------------------------------------------------------------- endpoints the desktop app and the UI use
@api.get("/next")
async def next_jobs(name: str = "Kestrel Desktop", version: str = "", platform: str = "", wait: bool = True,
                    pr: Principal = Depends(current)):
    d = HUB.get(pr.id)
    if d is None:
        d = HUB[pr.id] = Device(person_id=pr.id, company_id=pr.person.company_id)
    d.name, d.version, d.platform, d.seen = name[:80], version[:20], platform[:40], time.time()
    if not d.jobs and wait:
        d.wake = asyncio.Event()
        try:
            await asyncio.wait_for(d.wake.wait(), POLL_S)
        except asyncio.TimeoutError:
            pass
    d.seen = time.time()
    jobs, d.jobs = d.jobs[:10], d.jobs[10:]
    return {"jobs": jobs, "poll_s": POLL_S}


class Result(BaseModel):
    id: str = Field(..., max_length=64)
    ok: bool = True
    text: str = Field("", max_length=200_000)
    image: str = Field("", max_length=4_000_000)
    url: str = Field("", max_length=2000)
    title: str = Field("", max_length=300)


@api.post("/result")
def result(r: Result, pr: Principal = Depends(current)):
    d = HUB.get(pr.id)
    item = d.pending.get(r.id) if d else None
    if not item:
        raise HTTPException(404, "No step is waiting for that answer")
    fut, loop = item
    shot = save_shot(d.company_id, r.image) if r.image else None
    out = {"ok": r.ok, "text": r.text, "url": r.url, "title": r.title, "shot": shot}
    loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(out))
    return {"ok": True}


@api.get("/status")
def status(pr: Principal = Depends(current)):
    d = online(pr.id)
    return {"online": bool(d), "name": d.name if d else None, "version": d.version if d else None, "platform": d.platform if d else None}


@api.get("/shots/{name}")
def shot(name: str, pr: Principal = Depends(current)):
    m = re.fullmatch(r"c(\d+)_[0-9a-f]{32}\.(jpg|png)", name)
    if not m:
        raise HTTPException(404)
    cid = int(m.group(1))
    if cid and not pr.can_see_company(cid):
        raise HTTPException(404)
    path = SHOTS / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------------- downloads of the desktop app (signed-in people only)
DL_NAME = re.compile(r"Kestrel-[\w.-]+\.(dmg|zip)")


@api.get("/downloads")
def downloads(pr: Principal = Depends(current)):
    out = []
    if DOWNLOADS.exists():
        for f in sorted(DOWNLOADS.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not DL_NAME.fullmatch(f.name):
                continue
            sha = DOWNLOADS / (f.name + ".sha256")
            out.append({"name": f.name, "bytes": f.stat().st_size, "built": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                        "sha256": sha.read_text().split()[0] if sha.exists() else None, "url": f"/api/desktop/download/{f.name}"})
    return {"files": out}


@api.get("/download/{name}")
def download(name: str, pr: Principal = Depends(current)):
    if not DL_NAME.fullmatch(name) or not (DOWNLOADS / name).is_file():
        raise HTTPException(404)
    return FileResponse(DOWNLOADS / name, filename=name, media_type="application/octet-stream",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
