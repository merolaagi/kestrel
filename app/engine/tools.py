"""Tools agents can use (the "Hands" and "Memory" blocks). Each tool gets a context and JSON arguments and
returns text for the model. Nothing here ever exposes stored secrets to the model."""
from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import re
import socket
import urllib.parse
from dataclasses import dataclass, field

import httpx
from sqlalchemy import select

from .. import settings_store as S
from ..db import SessionLocal
from ..models import Person, VaultSecret
from . import knowledge, sandbox

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15 Kestrel"
RESULT_LIMIT = 8000


@dataclass
class Ctx:
    person: Person
    company_id: int
    run_depth: int = 0
    kb_ids: list = field(default_factory=list)
    http: dict = field(default_factory=dict)  # {"allowed_domains": [...], "secret": name, "auth_header": "Authorization", "auth_prefix": "Bearer "}
    sub_agents: list = field(default_factory=list)  # build ids this node may call
    trace: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)  # name -> (async fn(args) -> str, description, schema): MCP and agent blocks
    limits: dict = field(default_factory=dict)  # tool name -> calls allowed per run (0: no limit)
    used: dict = field(default_factory=dict)  # tool name -> calls made


def _clip(text: str, n: int = RESULT_LIMIT) -> str:
    return text if len(text) <= n else text[:n] + f"\n…[{len(text) - n} more characters cut]"


def _strip(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


# ------------------------------------------------------------------ network safety
class Refused(Exception):
    pass


def _check_host(url: str) -> None:
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise Refused("Only http and https URLs are allowed")
    if S.get("http_allow_private"):
        return
    from .. import vixmode
    if vixmode.allowed_url(url):
        return
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise Refused(f"Cannot resolve {u.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise Refused(f"{u.hostname} points to a private address; agents may not reach the local network")


async def _get(url: str, headers: dict | None = None, method: str = "GET", body=None, max_redirects: int = 4) -> httpx.Response:
    async with httpx.AsyncClient(timeout=httpx.Timeout(25.0), follow_redirects=False) as c:
        for _ in range(max_redirects + 1):
            await asyncio.to_thread(_check_host, url)
            r = await c.request(method, url, headers={"user-agent": UA, **(headers or {})},
                                content=body if isinstance(body, (str, bytes)) else None,
                                json=body if isinstance(body, (dict, list)) else None)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urllib.parse.urljoin(url, r.headers["location"])
                if r.status_code == 303:
                    method, body = "GET", None
                continue
            return r
    raise Refused("Too many redirects")


# ------------------------------------------------------------------ tools
async def web_search(ctx: Ctx, query: str, count: int = 6) -> str:
    """Brave Search when a key is set, else DuckDuckGo's HTML page (ported from AgentLab)."""
    count = max(1, min(int(count or 6), 10))
    key = S.get("brave_api_key")
    try:
        if key:
            r = await _get("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": count}),
                           {"accept": "application/json", "x-subscription-token": key})
            items = [(x.get("title", ""), x.get("url", ""), _strip(x.get("description", "")))
                     for x in ((r.json().get("web") or {}).get("results") or [])[:count]]
        else:
            r = await _get("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query))
            items = []
            for block in re.split(r'class="[^"]*\bresult__body\b', r.text)[1:]:
                link = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
                if not link:
                    continue
                u = html.unescape(link.group(1))
                target = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("uddg")
                u = target[0] if target else ("https:" + u if u.startswith("//") else u)
                if "duckduckgo.com/y.js" in u:
                    continue
                sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
                items.append((_strip(link.group(2)), u, _strip(sn.group(1)) if sn else ""))
                if len(items) >= count:
                    break
    except (httpx.HTTPError, Refused, ValueError) as e:
        return f"Error: search failed ({e}). Try other words, or answer from what you know and say so."
    if not items:
        return "No results. Try different or fewer words."
    return "\n\n".join(f"{i}. {t}\n{u}\n{s}" for i, (t, u, s) in enumerate(items, 1))


async def web_fetch(ctx: Ctx, url: str) -> str:
    try:
        r = await _get(url)
    except (httpx.HTTPError, Refused) as e:
        return f"Error: could not fetch {url} ({e})"
    ctype = r.headers.get("content-type", "")
    if r.status_code >= 400:
        return f"Error: {url} returned HTTP {r.status_code}"
    if "json" in ctype:
        return _clip(r.text)
    if "html" in ctype or "<html" in r.text[:500].lower():
        title = re.search(r"(?is)<title[^>]*>(.*?)</title>", r.text)
        return _clip((f"Title: {_strip(title.group(1))}\n\n" if title else "") + _strip(r.text))
    if ctype.startswith("text/"):
        return _clip(r.text)
    return f"{url} is {ctype or 'binary'} ({len(r.content)} bytes); only text pages can be read."


async def knowledge_search(ctx: Ctx, query: str) -> str:
    if not ctx.kb_ids:
        return "No knowledge base is attached to this agent."
    with SessionLocal() as db:
        hits = knowledge.search(db, ctx.kb_ids, query, k=5)
    if not hits:
        return "Nothing in the knowledge base matches. Say you could not find it rather than guessing."
    return _clip("\n\n---\n\n".join(f"[{h['source']}] {h['text']}" for h in hits))


async def http_request(ctx: Ctx, url: str, method: str = "GET", body: str | dict | None = None) -> str:
    cfg = ctx.http or {}
    method = (method or "GET").upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        return "Error: method must be GET, POST, PUT, PATCH or DELETE"
    if not cfg.get("allow_writes") and method != "GET":
        return "Error: this agent's HTTP tool is read-only (GET). The builder can allow writes on the block."
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    allowed = [d.strip().lower() for d in (cfg.get("allowed_domains") or []) if d.strip()]
    if not allowed:
        return "Error: no domains are allowed on this HTTP block; the builder must list them."
    if not any(host == d or host.endswith("." + d) for d in allowed):
        return f"Error: {host} is not in this agent's allowed domains ({', '.join(allowed)})"
    headers = {"accept": "application/json, text/plain;q=0.9, */*;q=0.5"}
    if cfg.get("secret"):
        with SessionLocal() as db:
            v = db.scalar(select(VaultSecret).where(VaultSecret.company_id == ctx.company_id, VaultSecret.name == cfg["secret"]))
        if v is None:
            return f"Error: vault secret '{cfg['secret']}' does not exist"
        headers[cfg.get("auth_header") or "Authorization"] = (cfg.get("auth_prefix", "Bearer ") or "") + S.unseal(v.value)
    if isinstance(body, str) and body.strip().startswith(("{", "[")):
        try:
            body = json.loads(body)
        except ValueError:
            pass
    try:
        r = await _get(url, headers, method, body)
    except (httpx.HTTPError, Refused) as e:
        return f"Error: request failed ({e})"
    return _clip(f"HTTP {r.status_code}\n{r.text}")


async def run_python(ctx: Ctx, code: str) -> str:
    return await asyncio.to_thread(sandbox.run_sandboxed, code, int(S.get("sandbox_seconds")))


async def call_agent(ctx: Ctx, agent: str, task: str) -> str:
    from .runner import run_build_inline
    if ctx.run_depth >= 3:
        return "Error: sub-agents may nest at most 3 deep"
    allowed = {str(b) for b in ctx.sub_agents}
    if str(agent) not in allowed:
        return f"Error: this agent may only call: {', '.join(sorted(allowed)) or 'no sub-agents'}"
    return await run_build_inline(int(agent), ctx.person, task, ctx.run_depth + 1, ctx.trace)


# name -> (function, description, JSON schema)
REGISTRY = {
    "web_search": (web_search, "Search the web. Returns titles, URLs and snippets.",
                   {"type": "object", "properties": {"query": {"type": "string"}, "count": {"type": "integer"}}, "required": ["query"]}),
    "web_fetch": (web_fetch, "Read a web page or JSON URL as text.",
                  {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}),
    "knowledge_search": (knowledge_search, "Search the team's knowledge base (uploaded documents). Cite the [source] you use.",
                         {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}),
    "http_request": (http_request, "Call an HTTP API on an allowed domain. Credentials are added automatically.",
                     {"type": "object", "properties": {"url": {"type": "string"}, "method": {"type": "string"},
                                                       "body": {"type": "string", "description": "JSON text for POST/PUT/PATCH"}},
                      "required": ["url"]}),
    "run_python": (run_python, "Run Python 3 in a sandbox (no network, no files outside a temp folder). Print what you need.",
                   {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}),
    "call_agent": (call_agent, "Hand a task to another agent (by its id) and get its answer.",
                   {"type": "object", "properties": {"agent": {"type": "string"}, "task": {"type": "string"}},
                    "required": ["agent", "task"]}),
}


def schemas(names: list[str], ctx: Ctx | None = None) -> list[dict]:
    out = [{"name": k, "description": d, "parameters": p} for k, (_, d, p) in (ctx.extra.items() if ctx else [])]
    for n in names:
        if n in REGISTRY:
            fn, desc, params = REGISTRY[n]
            if n == "call_agent" and ctx and ctx.sub_agents:
                desc += f" Available agent ids: {', '.join(map(str, ctx.sub_agents))}."
            out.append({"name": n, "description": desc, "parameters": params})
    return out


async def invoke(ctx: Ctx, name: str, args: dict) -> str:
    lim = int(ctx.limits.get(name) or 0)
    if lim and ctx.used.get(name, 0) >= lim:
        return f"Refused: {name} may be called at most {lim} time(s) per run. Answer with what you have."
    ctx.used[name] = ctx.used.get(name, 0) + 1
    if name in ctx.extra:
        try:
            return _clip(await ctx.extra[name][0](args or {}))
        except Exception as e:  # noqa: BLE001
            return f"Error: {name} failed: {type(e).__name__}: {e}"
    if name not in REGISTRY:
        return f"Error: unknown tool {name}"
    fn, _, params = REGISTRY[name]
    allowed = set((params.get("properties") or {}).keys())
    clean = {k: v for k, v in (args or {}).items() if k in allowed}
    missing = [r for r in params.get("required", []) if r not in clean]
    if missing:
        return f"Error: missing argument(s): {', '.join(missing)}"
    try:
        return await fn(ctx, **clean)
    except Exception as e:  # noqa: BLE001 - tools report errors to the model instead of crashing the run
        return f"Error: {name} failed: {type(e).__name__}: {e}"
