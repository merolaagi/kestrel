"""A small Model Context Protocol client over HTTP (the "streamable HTTP" transport): initialize, tools/list,
tools/call. Kestrel is a hosted, multi-company server, so only HTTP servers are supported, never a command run
on this machine, and every request goes through the same private-network guard as the other tools."""
from __future__ import annotations

import itertools
import json

from .. import settings_store as S
from . import tools

PROTOCOL = "2025-06-18"
_ids = itertools.count(1)


def auth_headers(cfg: dict, company_id: int | None) -> dict:
    h = {}
    if cfg.get("secret") and company_id:
        from ..db import SessionLocal
        from ..models import VaultSecret
        from sqlalchemy import select
        with SessionLocal() as db:
            v = db.scalar(select(VaultSecret).where(VaultSecret.company_id == company_id, VaultSecret.name == cfg["secret"]))
            if v is not None:
                h[cfg.get("auth_header") or "Authorization"] = (cfg.get("auth_prefix") or "") + S.unseal(v.value)
    return h


def _parse(r) -> dict:
    ct = r.headers.get("content-type", "")
    if "text/event-stream" in ct:
        last = None
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    last = json.loads(line[5:].strip())
                except ValueError:
                    continue
        if last is None:
            raise ValueError("the server sent no JSON-RPC message")
        return last
    return r.json()


class Client:
    def __init__(self, url: str, headers: dict | None = None):
        self.url, self.headers, self.session, self.ready = url, dict(headers or {}), None, False

    async def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> dict:
        body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        if not notify:
            body["id"] = next(_ids)
        h = {"accept": "application/json, text/event-stream", "content-type": "application/json", **self.headers}
        if self.session:
            h["mcp-session-id"] = self.session
        r = await tools._get(self.url, h, "POST", body)
        self.session = r.headers.get("mcp-session-id") or self.session
        if notify:
            return {}
        if r.status_code >= 400:
            raise ValueError(f"HTTP {r.status_code}: {r.text[:200]}")
        j = _parse(r)
        if "error" in j:
            raise ValueError(j["error"].get("message", "error"))
        return j.get("result") or {}

    async def _init(self):
        if self.ready:
            return
        await self._rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                       "clientInfo": {"name": "kestrel", "version": "2"}})
        await self._rpc("notifications/initialized", notify=True)
        self.ready = True

    async def list_tools(self) -> list[dict]:
        await self._init()
        return (await self._rpc("tools/list", {})).get("tools") or []

    async def call(self, name: str, args: dict) -> str:
        await self._init()
        res = await self._rpc("tools/call", {"name": name, "arguments": args or {}})
        parts = [c.get("text") or json.dumps(c) for c in res.get("content") or []]
        text = "\n".join(parts) or json.dumps(res.get("structuredContent") or {})
        return ("Error: " if res.get("isError") else "") + text
