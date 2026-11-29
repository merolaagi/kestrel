"""Optional LLM calls for the agents' narration. Everything works without a key (rule-based fallback)."""
from __future__ import annotations

import logging

import httpx

from ..config import settings

log = logging.getLogger("kestrel.llm")


def available() -> bool:
    return bool(settings.anthropic_api_key)


async def complete(system: str, user: str, max_tokens: int = 700) -> str | None:
    if not available():
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post("https://api.anthropic.com/v1/messages", headers={
                "x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01",
                "content-type": "application/json"},
                json={"model": settings.helper_model, "max_tokens": max_tokens, "system": system,
                      "messages": [{"role": "user", "content": user}]})
        if r.status_code != 200:
            log.warning("helper LLM returned %s: %s", r.status_code, r.text[:200])
            return None
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip() or None
    except httpx.HTTPError as e:
        log.warning("helper LLM failed: %s", e)
        return None
