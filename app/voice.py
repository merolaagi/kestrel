"""Voice input for the AI engine's message box.

Browsers that can dictate on their own (Chrome, Safari) do it in the page and never call this. Kestrel Desktop and other
browsers record the clip and send it here; it goes to the speech-to-text endpoint set under Settings › Voice (any
OpenAI-compatible /audio/transcriptions, such as OpenAI's Whisper or a local Whisper server) and the text comes back.
Clips are not stored. Each transcription is written to the audit log with its length, not its words."""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from . import settings_store as cfg
from .auth import Principal, audit, current
from .db import get_db

api = APIRouter(prefix="/api/voice")
MAX_BYTES = 20 * 1024 * 1024


def _endpoint() -> tuple[str, str]:
    url = (cfg.get("stt_url") or "").rstrip("/")
    key = cfg.get("stt_api_key") or ""
    if not url and cfg.get("openai_api_key"):
        url, key = (cfg.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/"), key or cfg.get("openai_api_key")
    return url, key


@api.get("/status")
def status(pr: Principal = Depends(current)):
    url, _ = _endpoint()
    return {"server": bool(url)}


@api.post("/transcribe")
async def transcribe(audio: UploadFile = File(...), pr: Principal = Depends(current), db=Depends(get_db)):
    url, key = _endpoint()
    if not url:
        raise HTTPException(501, "Voice needs a speech-to-text service. An owner can set one under Settings › Voice "
                                 "(an OpenAI key works, or a local Whisper server).")
    data = await audio.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "That recording is too long")
    if len(data) < 800:
        raise HTTPException(400, "Nothing was recorded")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    name = audio.filename or "voice.webm"
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{url}/audio/transcriptions", headers=headers,
                             files={"file": (name, data, audio.content_type or "audio/webm")},
                             data={"model": cfg.get("stt_model") or "whisper-1", "response_format": "json"})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"The speech-to-text service did not answer ({type(e).__name__})")
    if r.status_code >= 400:
        raise HTTPException(502, f"The speech-to-text service refused the clip ({r.status_code}): {r.text[:200]}")
    text = (r.json().get("text") if "json" in r.headers.get("content-type", "") else r.text) or ""
    audit(db, pr, "voice.transcribe", "person", pr.id, {"bytes": len(data), "chars": len(text)}, company_id=pr.person.company_id)
    db.commit()
    return {"text": text.strip()}
