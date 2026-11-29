"""Optional LLM calls for the agents' narration. Everything works without a key (rule-based fallback)."""
from __future__ import annotations

import logging

import httpx

from .. import settings_store as S

log = logging.getLogger("kestrel.llm")


def available() -> bool:
    return bool(S.get("anthropic_api_key"))


async def complete(system: str, user: str, max_tokens: int = 700) -> str | None:
    if not available():
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(S.get("anthropic_base_url").rstrip("/") + "/v1/messages", headers={
                "x-api-key": S.get("anthropic_api_key"), "anthropic-version": "2023-06-01",
                "content-type": "application/json"},
                json={"model": S.get("helper_model"), "max_tokens": max_tokens, "system": system,
                      "messages": [{"role": "user", "content": user}]})
        if r.status_code != 200:
            log.warning("helper LLM returned %s: %s", r.status_code, r.text[:200])
            return None
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip() or None
    except httpx.HTTPError as e:
        log.warning("helper LLM failed: %s", e)
        return None
